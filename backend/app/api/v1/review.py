from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from psycopg.types.json import Jsonb

from app.db import get_conn
from app.models.schemas import ReviewCardOut, VoteRequest, VoteResponse
from app.services.auth_service import get_current_user
from app.services.consensus import record_vote_and_resolve, select_next_review_card
from app.services.mta_outages import get_mta_outage_service
from app.services.r2 import get_r2_service
from app.services.sweep_nyc import get_sweep_nyc_service

router = APIRouter(prefix="/review", tags=["review"])


@router.get("/next", response_model=ReviewCardOut | None)
def get_next_review_item(
    response: Response,
    module: Literal["transit", "asp"] | None = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
) -> ReviewCardOut | None:
    with get_conn() as conn:
        card = select_next_review_card(conn, voter_id=user["user_id"], module=module)

    if card is None:
        response.status_code = 204
        return None

    r2 = get_r2_service()
    # Short 3-minute TTL reduces post-redaction window for presigned review GETs
    photo_url = r2.presign_review_get(card["r2_object_key"], expires_in=180)
    anchor_url = (
        r2.presign_review_get(card["r2_anchor_key"], expires_in=180)
        if card.get("r2_anchor_key")
        else None
    )
    live_outage = None
    if card["asset_kind"] == "elevator_escalator":
        live_outage = get_mta_outage_service().lookup_equipment(card["external_key"])

    sweep_nyc = None
    if card["asset_kind"] in ("asp_blockface", "asp_sign_pole") and card.get("cscl_physical_id") is not None:
        sweep_nyc = get_sweep_nyc_service().lookup_physical_id(card.get("cscl_physical_id"))

    return ReviewCardOut(
        submission_id=card["submission_id"],
        asset_id=card["asset_id"],
        asset_kind=card["asset_kind"],
        external_key=card["external_key"],
        structure_type=card["structure_type"],
        borough=card["borough"],
        official_meta=card["official_meta"] or {},
        live_outage=live_outage,
        sweep_nyc=sweep_nyc,
        claimed_state=card["claimed_state"] or {},
        captured_at=card["captured_at"],
        photo_url=photo_url,
        anchor_photo_url=anchor_url,
    )


@router.post("/{submission_id}/vote", response_model=VoteResponse)
def post_review_vote(
    submission_id: UUID,
    req: VoteRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> VoteResponse:
    with get_conn() as conn:
        result = record_vote_and_resolve(
            conn=conn,
            submission_id=submission_id,
            voter_id=user["user_id"],
            verdict=req.verdict,
            response_ms=req.response_ms,
        )
    return VoteResponse.model_validate(result)


@router.post("/{submission_id}/redact-pii")
def post_redact_pii(
    submission_id: UUID,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Post-verification PII quarantine backstop (Tier 3 Stewards only): purges S3 objects, scrubs text PII & rolls back asset state."""
    if int(user.get("trust_tier", 1)) < 3:
        raise HTTPException(status_code=403, detail="Steward privileges required for post-verification PII redaction")

    keys_to_purge: list[str] = []
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT submission_id, asset_id, user_id, r2_object_key, r2_anchor_key,
                       claimed_state, status::text AS status, escrow_points
                FROM submissions
                WHERE submission_id = %(sid)s
                FOR UPDATE
                """,
                {"sid": submission_id},
            )
            sub = cur.fetchone()
            if sub is None:
                raise HTTPException(status_code=404, detail="Submission not found")

            sanitized_claim = dict(sub["claimed_state"] or {})
            sanitized_claim.pop("observed_schedule_note", None)
            new_status = "disputed" if sub["status"] == "pending_peer_review" else sub["status"]

            cur.execute(
                """
                UPDATE submissions
                SET pii_redacted = true,
                    claimed_state = %(claim)s,
                    status = %(st)s::submission_status
                WHERE submission_id = %(sid)s
                RETURNING submission_id, status::text AS status
                """,
                {"sid": submission_id, "claim": Jsonb(sanitized_claim), "st": new_status},
            )
            row = cur.fetchone()

            # Release pending escrow if redacted prior to resolution
            if sub["status"] == "pending_peer_review" and int(sub["escrow_points"] or 0) > 0:
                cur.execute(
                    """
                    UPDATE users
                    SET points_pending = GREATEST(0, points_pending - %(escrow)s), updated_at = now()
                    WHERE user_id = %(uid)s
                    """,
                    {"escrow": int(sub["escrow_points"]), "uid": sub["user_id"]},
                )

            # If this submission is the current winning state on canonical_assets, roll back to previous clean history or {}
            cur.execute(
                """
                SELECT winning_submission
                FROM asset_state_history
                WHERE asset_id = %(aid)s
                ORDER BY promoted_at DESC
                LIMIT 1
                """,
                {"aid": sub["asset_id"]},
            )
            latest_hist = cur.fetchone()
            if latest_hist and str(latest_hist["winning_submission"]) == str(submission_id):
                cur.execute(
                    """
                    SELECT h.new_state, h.promoted_at
                    FROM asset_state_history h
                    JOIN submissions s ON s.submission_id = h.winning_submission
                    WHERE h.asset_id = %(aid)s
                      AND s.pii_redacted = false
                      AND s.status = 'verified'
                    ORDER BY h.promoted_at DESC
                    LIMIT 1
                    """,
                    {"aid": sub["asset_id"]},
                )
                prev_clean = cur.fetchone()
                if prev_clean:
                    cur.execute(
                        """
                        UPDATE canonical_assets
                        SET verified_state = %(vs)s,
                            last_verified_at = %(lv)s,
                            updated_at = now()
                        WHERE asset_id = %(aid)s
                        """,
                        {
                            "vs": Jsonb(prev_clean["new_state"] or {}),
                            "lv": prev_clean["promoted_at"],
                            "aid": sub["asset_id"],
                        },
                    )
                else:
                    cur.execute(
                        """
                        UPDATE canonical_assets
                        SET verified_state = '{}'::jsonb,
                            last_verified_at = NULL,
                            updated_at = now()
                        WHERE asset_id = %(aid)s
                        """,
                        {"aid": sub["asset_id"]},
                    )

            if sub.get("r2_object_key"):
                keys_to_purge.append(str(sub["r2_object_key"]))
            if sub.get("r2_anchor_key"):
                keys_to_purge.append(str(sub["r2_anchor_key"]))
        conn.commit()

    # Immediately purge raw scrubbed objects from R2/MinIO so any active presigned URL immediately 404s
    r2 = get_r2_service()
    for key in keys_to_purge:
        r2.delete_object_quietly(key)

    return {"submission_id": str(row["submission_id"]), "pii_redacted": True, "status": row["status"]}

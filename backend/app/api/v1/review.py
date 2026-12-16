from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response

from app.db import get_conn
from app.models.schemas import ReviewCardOut, VoteRequest, VoteResponse
from app.services.auth_service import get_current_user
from app.services.consensus import record_vote_and_resolve, select_next_review_card
from app.services.mta_outages import get_mta_outage_service
from app.services.r2 import get_r2_service

router = APIRouter(prefix="/review", tags=["review"])


@router.get("/next", response_model=ReviewCardOut | None)
def get_next_review_item(
    response: Response,
    user: dict[str, Any] = Depends(get_current_user),
) -> ReviewCardOut | None:
    with get_conn() as conn:
        card = select_next_review_card(conn, voter_id=user["user_id"])

    if card is None:
        response.status_code = 204
        return None

    r2 = get_r2_service()
    photo_url = r2.presign_review_get(card["r2_object_key"], expires_in=900)
    anchor_url = (
        r2.presign_review_get(card["r2_anchor_key"], expires_in=900)
        if card.get("r2_anchor_key")
        else None
    )
    live_outage = None
    if card["asset_kind"] == "elevator_escalator":
        live_outage = get_mta_outage_service().lookup_equipment(card["external_key"])

    return ReviewCardOut(
        submission_id=card["submission_id"],
        asset_id=card["asset_id"],
        asset_kind=card["asset_kind"],
        external_key=card["external_key"],
        structure_type=card["structure_type"],
        borough=card["borough"],
        official_meta=card["official_meta"] or {},
        live_outage=live_outage,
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
    """Post-verification PII quarantine backstop (restricted to Tier 3 Stewards to prevent griefer wipes)."""
    if int(user.get("trust_tier", 1)) < 3:
        raise HTTPException(status_code=403, detail="Steward privileges required for post-verification PII redaction")
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE submissions
                SET pii_redacted = true,
                    status = CASE WHEN status = 'pending_peer_review' THEN 'disputed'::submission_status ELSE status END
                WHERE submission_id = %(sid)s
                RETURNING submission_id, pii_redacted, status::text AS status
                """,
                {"sid": submission_id},
            )
            row = cur.fetchone()
        conn.commit()
    if row is None:
        raise HTTPException(status_code=404, detail="Submission not found")
    return {"submission_id": str(row["submission_id"]), "pii_redacted": True, "status": row["status"]}

from __future__ import annotations

from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb

from app.config import get_settings
from app.db import get_conn
from app.models.schemas import (
    PresignRequest,
    PresignResponse,
    SubmissionCreateRequest,
    SubmissionOut,
    validate_claimed_state,
)
from app.services.antifraud import evaluate_submission
from app.services.auth_service import get_current_user
from app.services.pii_scrubber import scrub_and_transcode_image
from app.services.r2 import get_r2_service

router = APIRouter(prefix="/submissions", tags=["submissions"])


def _safe_key_segment(raw: str) -> str:
    return raw.replace("/", "_").replace("..", "_")


def _staging_primary_key(user_id: Any, submission_id: Any) -> str:
    return f"staging/{user_id}/{submission_id}.raw"


def _staging_anchor_key(user_id: Any, submission_id: Any) -> str:
    return f"staging/{user_id}/{submission_id}_anchor.raw"


@router.post("/presign", response_model=PresignResponse)
def post_presign_submission(
    req: PresignRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> PresignResponse:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT asset_id, kind::text AS kind, socrata_uid, external_key, structure_type FROM canonical_assets WHERE asset_id = %(aid)s",
                {"aid": req.asset_id},
            )
            asset = cur.fetchone()
    if asset is None:
        raise HTTPException(status_code=404, detail="Target canonical asset not found")

    sub_id = uuid4()
    ext_seg = _safe_key_segment(asset["external_key"])
    # Final scrubbed key NEVER receives a client presigned PUT URL
    final_r2_key = f"{asset['socrata_uid']}/{ext_seg}/{sub_id}.webp"
    staging_key = _staging_primary_key(user["user_id"], sub_id)

    r2 = get_r2_service()
    upload_url = r2.presign_staging_put(staging_key, expires_in=600)

    needs_anchor = (
        req.needs_anchor_photo
        or (asset.get("structure_type") == "Subway")
        or (asset.get("kind") == "asp_sign_pole")
    )
    final_r2_anchor_key: str | None = None
    anchor_upload_url: str | None = None
    if needs_anchor:
        final_r2_anchor_key = f"{asset['socrata_uid']}/{ext_seg}/{sub_id}_anchor.webp"
        staging_anchor = _staging_anchor_key(user["user_id"], sub_id)
        anchor_upload_url = r2.presign_staging_put(staging_anchor, expires_in=600)

    return PresignResponse(
        submission_id=sub_id,
        r2_object_key=final_r2_key,
        upload_url=upload_url,
        r2_anchor_key=final_r2_anchor_key,
        anchor_upload_url=anchor_upload_url,
        expires_in_sec=600,
    )


@router.post("", response_model=SubmissionOut)
def post_create_submission(
    req: SubmissionCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> SubmissionOut:
    settings = get_settings()
    r2 = get_r2_service()
    staging_primary = _staging_primary_key(user["user_id"], req.submission_id)
    staging_anchor = _staging_anchor_key(user["user_id"], req.submission_id) if req.r2_anchor_key else None
    written_final_keys: list[str] = []

    try:
        # 1. Read-only asset metadata fetch & schema validation BEFORE holding any DB write lock or pool slot
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT asset_id, kind::text AS kind, socrata_uid, external_key,
                           complex_id, station_id, structure_type, official_meta
                    FROM canonical_assets
                    WHERE asset_id = %(aid)s
                    """,
                    {"aid": req.asset_id},
                )
                asset = cur.fetchone()
        if asset is None:
            raise HTTPException(status_code=404, detail="Target canonical asset not found")

        expected_prefix = f"{asset['socrata_uid']}/{_safe_key_segment(asset['external_key'])}/{req.submission_id}"
        if req.r2_object_key != f"{expected_prefix}.webp":
            raise HTTPException(status_code=422, detail="r2_object_key does not match presigned submission path")
        if req.r2_anchor_key and req.r2_anchor_key != f"{expected_prefix}_anchor.webp":
            raise HTTPException(status_code=422, detail="r2_anchor_key does not match presigned submission path")

        try:
            normalized_claim = validate_claimed_state(asset["kind"], req.claimed_state)
        except Exception as exc:
            raise HTTPException(
                status_code=422, detail=f"Invalid claimed_state for {asset['kind']}: {exc}"
            ) from exc

        # 2. Fetch raw uploads from staging & run ONNX face + license-plate PII scrubbing OUTSIDE any DB transaction
        try:
            raw_primary = r2.get_bounded_bytes(staging_primary)
            scrubbed_primary = scrub_and_transcode_image(raw_primary)
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        scrubbed_anchor = None
        if req.r2_anchor_key and staging_anchor:
            try:
                raw_anchor = r2.get_bounded_bytes(staging_anchor)
                scrubbed_anchor = scrub_and_transcode_image(raw_anchor)
            except (FileNotFoundError, ValueError) as exc:
                raise HTTPException(
                    status_code=422, detail=f"Invalid context anchor photo: {exc}"
                ) from exc

        # 3. Short atomic DB transaction: serialize user + same-asset dHash checks via advisory lock
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT user_id, trust_tier FROM users WHERE user_id = %(uid)s FOR UPDATE",
                    {"uid": user["user_id"]},
                )
                locked_user = cur.fetchone()
                if locked_user is None:
                    raise HTTPException(status_code=401, detail="User account not found")

                # Serialize cross-user same-asset dHash duplicate checks without blocking unrelated assets
                cur.execute(
                    "SELECT pg_advisory_xact_lock(hashtext(%(aid_str)s))",
                    {"aid_str": str(req.asset_id)},
                )

                cur.execute(
                    "SELECT 1 FROM submissions WHERE submission_id = %(sid)s",
                    {"sid": req.submission_id},
                )
                if cur.fetchone() is not None:
                    raise HTTPException(status_code=409, detail="Duplicate submission_id")

                if int(locked_user["trust_tier"]) == 1:
                    cur.execute(
                        """
                        SELECT COUNT(*) AS pending_cnt
                        FROM submissions
                        WHERE user_id = %(uid)s AND status = 'pending_peer_review' AND is_canary = false
                        """,
                        {"uid": user["user_id"]},
                    )
                    if int(cur.fetchone()["pending_cnt"]) >= 30:
                        raise HTTPException(
                            status_code=429,
                            detail="Maximum pending unverified submissions reached for Tier 1 account",
                        )

            verdict = evaluate_submission(
                conn=conn,
                user_id=user["user_id"],
                asset=asset,
                req=req,
                phash_64=scrubbed_primary.phash_64,
                anchor_phash_64=scrubbed_anchor.phash_64 if scrubbed_anchor else None,
                faces_blurred=scrubbed_primary.faces_blurred,
                anchor_faces_blurred=scrubbed_anchor.faces_blurred if scrubbed_anchor else 0,
                plates_blurred=scrubbed_primary.plates_blurred,
                anchor_plates_blurred=scrubbed_anchor.plates_blurred if scrubbed_anchor else 0,
            )

            escrow_pts = settings.base_capture_points if verdict.passed else 0
            has_coords = req.lat is not None and req.lon is not None

            # Only write scrubbed WebP bytes to final S3 keys when anti-fraud passes
            if verdict.passed:
                r2.put_scrubbed_webp(req.r2_object_key, scrubbed_primary.webp_bytes)
                written_final_keys.append(req.r2_object_key)
                if req.r2_anchor_key and scrubbed_anchor is not None:
                    r2.put_scrubbed_webp(req.r2_anchor_key, scrubbed_anchor.webp_bytes)
                    written_final_keys.append(req.r2_anchor_key)

            try:
                with conn.cursor() as cur:
                    cur.execute(
                        f"""
                        INSERT INTO submissions (
                          submission_id, asset_id, user_id, r2_object_key, r2_anchor_key,
                          phash_64, anchor_phash_64, primary_sha256, anchor_sha256,
                          capture_source, captured_at, capture_geom, gps_accuracy_m,
                          entrance_anchor_id, anchor_age_sec, claimed_state, spoof_signals,
                          auto_trust_score, status, escrow_points, resolved_at
                        )
                        VALUES (
                          %(sid)s, %(aid)s, %(uid)s, %(r2k)s, %(r2ak)s,
                          %(phash)s, %(aphash)s, %(psha)s, %(asha)s,
                          'in_app_camera', %(cat)s,
                          {"ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography" if has_coords else "NULL"},
                          %(acc)s, %(eid)s, %(aage)s, %(claim)s, %(signals)s,
                          %(trust)s, %(status)s::submission_status, %(escrow)s,
                          {"NULL" if verdict.passed else "now()"}
                        )
                        """,
                        {
                            "sid": req.submission_id,
                            "aid": req.asset_id,
                            "uid": user["user_id"],
                            "r2k": req.r2_object_key,
                            "r2ak": req.r2_anchor_key,
                            "phash": scrubbed_primary.phash_64,
                            "aphash": scrubbed_anchor.phash_64 if scrubbed_anchor else None,
                            "psha": scrubbed_primary.webp_sha256,
                            "asha": scrubbed_anchor.webp_sha256 if scrubbed_anchor else None,
                            "cat": req.captured_at,
                            "lon": req.lon,
                            "lat": req.lat,
                            "acc": req.gps_accuracy_m,
                            "eid": req.entrance_anchor_id,
                            "aage": verdict.resolved_anchor_age_sec,
                            "claim": Jsonb(normalized_claim),
                            "signals": Jsonb(verdict.spoof_signals),
                            "trust": verdict.auto_trust_score,
                            "status": verdict.status,
                            "escrow": escrow_pts,
                        },
                    )
                    if escrow_pts > 0:
                        cur.execute(
                            """
                            UPDATE users
                            SET points_pending = points_pending + %(pts)s, updated_at = now()
                            WHERE user_id = %(uid)s
                            """,
                            {"pts": escrow_pts, "uid": user["user_id"]},
                        )
                conn.commit()
                written_final_keys.clear()
            except Exception:
                conn.rollback()
                for fk in written_final_keys:
                    r2.delete_object_quietly(fk)
                raise
    finally:
        # Always purge raw staging objects regardless of pass/fail
        r2.delete_object_quietly(staging_primary)
        r2.delete_object_quietly(staging_anchor)

    return SubmissionOut(
        submission_id=req.submission_id,
        asset_id=req.asset_id,
        status=verdict.status,
        auto_trust_score=verdict.auto_trust_score,
        phash_64=scrubbed_primary.phash_64,
        escrow_points=escrow_pts,
        spoof_signals=verdict.spoof_signals,
        claimed_state=normalized_claim,
    )

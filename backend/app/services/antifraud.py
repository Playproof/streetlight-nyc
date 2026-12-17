"""Structure-aware geofencing, underground entrance breadcrumbs, velocity & dHash anti-spoofing."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import psycopg

from app.config import get_settings
from app.models.schemas import SubmissionCreateRequest
from app.services.asp_calendar import NYC_TZ, evaluate_asp_time_fence
from app.services.pii_scrubber import hamming_distance_64

SURFACE_STRUCTURES = {"Elevated", "At Grade", "Open Cut", "Viaduct", "Embankment", "Curb"}
ASP_KINDS = {"asp_sign_pole", "asp_blockface"}


@dataclass
class AntifraudVerdict:
    passed: bool
    status: str  # 'pending_peer_review' | 'auto_rejected'
    auto_trust_score: float
    spoof_signals: dict[str, Any]
    resolved_anchor_age_sec: int | None = None


def mint_capture_token(
    user_id: UUID,
    complex_id: int,
    entrance_anchor_id: UUID,
    now: datetime | None = None,
) -> tuple[str, datetime, datetime]:
    settings = get_settings()
    issued = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    expires = issued + timedelta(seconds=settings.max_anchor_age_sec)
    payload = {
        "uid": str(user_id),
        "cid": int(complex_id),
        "eid": str(entrance_anchor_id),
        "iat": int(issued.timestamp()),
        "exp": int(expires.timestamp()),
    }
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii")
    sig = hmac.new(
        settings.capture_token_secret.encode("utf-8"),
        body.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{body}.{sig}", issued, expires


def verify_capture_token(
    token: str,
    expected_user_id: UUID,
    expected_complex_id: int | None,
    expected_entrance_id: UUID | None,
) -> tuple[bool, dict[str, Any], str | None]:
    settings = get_settings()
    parts = token.split(".")
    if len(parts) != 2:
        return False, {}, "malformed_capture_token"
    body, sig = parts
    expected_sig = hmac.new(
        settings.capture_token_secret.encode("utf-8"),
        body.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return False, {}, "invalid_capture_token_signature"
    try:
        payload = json.loads(base64.urlsafe_b64decode(body.encode("ascii")).decode("utf-8"))
    except Exception:
        return False, {}, "malformed_capture_token_json"

    if payload.get("uid") != str(expected_user_id):
        return False, payload, "capture_token_user_mismatch"
    if expected_complex_id is not None and int(payload.get("cid", -1)) != int(expected_complex_id):
        return False, payload, "capture_token_complex_mismatch"
    if expected_entrance_id is not None and payload.get("eid") != str(expected_entrance_id):
        return False, payload, "capture_token_entrance_mismatch"
    return True, payload, None


def evaluate_submission(
    conn: psycopg.Connection,
    user_id: UUID,
    asset: dict[str, Any],
    req: SubmissionCreateRequest,
    phash_64: int,
    anchor_phash_64: int | None = None,
    faces_blurred: int = 0,
    anchor_faces_blurred: int = 0,
    plates_blurred: int = 0,
    anchor_plates_blurred: int = 0,
    now: datetime | None = None,
) -> AntifraudVerdict:
    settings = get_settings()
    eval_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    captured_at = (
        req.captured_at.replace(tzinfo=timezone.utc)
        if req.captured_at.tzinfo is None
        else req.captured_at.astimezone(timezone.utc)
    )

    signals: dict[str, Any] = {
        "faces_blurred_primary": faces_blurred,
        "faces_blurred_anchor": anchor_faces_blurred,
        "plates_blurred_primary": plates_blurred,
        "plates_blurred_anchor": anchor_plates_blurred,
        "reasons": [],
    }
    trust_score = 0.700

    # 1. Timestamp sanity (forbid future clock spoofing > 60s; strict lag bounds for outdoor ASP captures)
    age_from_upload_sec = (eval_now - captured_at).total_seconds()
    if age_from_upload_sec < -60.0:
        signals["reasons"].append("future_capture_timestamp")
        return AntifraudVerdict(False, "auto_rejected", 0.0, signals)
    if age_from_upload_sec > 86400.0:
        signals["reasons"].append("capture_older_than_24h")
        return AntifraudVerdict(False, "auto_rejected", 0.0, signals)

    if asset["kind"] == "asp_blockface":
        claim_mode = str((req.claimed_state or {}).get("mode") or "")
        if claim_mode == "broom_sighting" and age_from_upload_sec > 600.0:
            signals["reasons"].append("asp_sighting_upload_lag_exceeded")
            return AntifraudVerdict(False, "auto_rejected", 0.0, signals)
        if claim_mode == "curb_audit":
            if age_from_upload_sec > 7200.0:
                signals["reasons"].append("asp_audit_upload_lag_exceeded")
                return AntifraudVerdict(False, "auto_rejected", 0.0, signals)
            if captured_at.astimezone(NYC_TZ).date() != eval_now.astimezone(NYC_TZ).date():
                signals["reasons"].append("asp_audit_date_mismatch")
                return AntifraudVerdict(False, "auto_rejected", 0.0, signals)

    # 2. 64-bit Perceptual dHash Deduplication (primary + anchor self-copy + same-asset + cross-asset per-user)
    if anchor_phash_64 is not None:
        self_hamming = hamming_distance_64(phash_64, anchor_phash_64)
        if self_hamming <= settings.dhash_max_hamming:
            signals["reasons"].append("duplicate_primary_and_anchor_photo")
            signals["hamming_distance"] = int(self_hamming)
            return AntifraudVerdict(False, "auto_rejected", 0.0, signals)

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT submission_id, asset_id, user_id,
                   LEAST(
                     bit_count((phash_64 # %(phash)s)::bit(64)),
                     COALESCE(bit_count((anchor_phash_64 # %(phash)s)::bit(64)), 64)
                   ) AS hamming_dist
            FROM submissions
            WHERE status != 'auto_rejected'
              AND is_canary = false
              AND (asset_id = %(asset_id)s OR user_id = %(user_id)s)
              AND (
                bit_count((phash_64 # %(phash)s)::bit(64)) <= %(max_hamming)s
                OR (
                  anchor_phash_64 IS NOT NULL
                  AND bit_count((anchor_phash_64 # %(phash)s)::bit(64)) <= %(max_hamming)s
                )
              )
            LIMIT 1
            """,
            {
                "phash": phash_64,
                "asset_id": asset["asset_id"],
                "user_id": user_id,
                "max_hamming": settings.dhash_max_hamming,
            },
        )
        dup = cur.fetchone()
        if dup is not None:
            reason = (
                "duplicate_phash_same_asset"
                if str(dup["asset_id"]) == str(asset["asset_id"])
                else "duplicate_phash_cross_asset_farming"
            )
            signals["reasons"].append(reason)
            signals["duplicate_of"] = str(dup["submission_id"])
            signals["hamming_distance"] = int(dup["hamming_dist"])
            return AntifraudVerdict(False, "auto_rejected", 0.0, signals)

        if anchor_phash_64 is not None:
            cur.execute(
                """
                SELECT submission_id, asset_id,
                       LEAST(
                         bit_count((phash_64 # %(aphash)s)::bit(64)),
                         COALESCE(bit_count((anchor_phash_64 # %(aphash)s)::bit(64)), 64)
                       ) AS hamming_dist
                FROM submissions
                WHERE status != 'auto_rejected'
                  AND is_canary = false
                  AND (asset_id = %(asset_id)s OR user_id = %(user_id)s)
                  AND (
                    bit_count((phash_64 # %(aphash)s)::bit(64)) <= %(max_hamming)s
                    OR (
                      anchor_phash_64 IS NOT NULL
                      AND bit_count((anchor_phash_64 # %(aphash)s)::bit(64)) <= %(max_hamming)s
                    )
                  )
                LIMIT 1
                """,
                {
                    "aphash": anchor_phash_64,
                    "asset_id": asset["asset_id"],
                    "user_id": user_id,
                    "max_hamming": settings.dhash_max_hamming,
                },
            )
            adup = cur.fetchone()
            if adup is not None:
                signals["reasons"].append("duplicate_anchor_phash")
                signals["duplicate_of"] = str(adup["submission_id"])
                signals["hamming_distance"] = int(adup["hamming_dist"])
                return AntifraudVerdict(False, "auto_rejected", 0.0, signals)

    # 3. Structure-Aware Geofencing & ASP Curb Guards
    structure_type = asset.get("structure_type") or "Subway"
    kind = asset["kind"]
    official_meta = asset.get("official_meta") or {}
    is_underground = structure_type == "Subway" and kind not in ("subway_entrance", *ASP_KINDS)

    ref_lon: float | None = req.lon
    ref_lat: float | None = req.lat
    resolved_anchor_age: int | None = req.anchor_age_sec

    if kind == "asp_sign_pole":
        if not req.r2_anchor_key:
            signals["reasons"].append("missing_sign_context_photo")
            return AntifraudVerdict(False, "auto_rejected", 0.0, signals)
        signals["verification_mode"] = "asp_sign_two_shot_gps"

    if kind == "asp_blockface":
        claim_mode = str((req.claimed_state or {}).get("mode") or "")
        schedules = official_meta.get("schedules") or []
        time_ok, time_reason, matched_win = evaluate_asp_time_fence(
            schedules=schedules,
            captured_at_utc=captured_at,
            mode=claim_mode,
        )
        if not time_ok:
            signals["reasons"].append(time_reason or "outside_asp_window")
            return AntifraudVerdict(False, "auto_rejected", 0.0, signals)
        signals["verification_mode"] = f"asp_{claim_mode}_time_fenced"
        if matched_win:
            signals["asp_window_matched"] = f"{matched_win.get('start_time')}-{matched_win.get('end_time')}"

    if not is_underground:
        # Surface / Elevated / Open Cut / At Grade / Viaduct / Embankment / subway_entrance / ASP Curb
        if req.lat is None or req.lon is None:
            signals["reasons"].append("missing_surface_gps")
            return AntifraudVerdict(False, "auto_rejected", 0.0, signals)
        if req.gps_accuracy_m is None or req.gps_accuracy_m > settings.max_gps_accuracy_m:
            signals["reasons"].append("gps_accuracy_exceeded")
            signals["gps_accuracy_m"] = req.gps_accuracy_m
            return AntifraudVerdict(False, "auto_rejected", 0.0, signals)

        if kind == "subway_platform_barrier":
            allowed_radius_m = settings.surface_platform_geofence_m
        elif kind == "asp_sign_pole":
            allowed_radius_m = settings.asp_sign_geofence_m
        elif kind == "asp_blockface":
            allowed_radius_m = settings.asp_blockface_geofence_m
        else:
            allowed_radius_m = settings.surface_geofence_m

        target_geom_expr = "COALESCE(segment_geom, geom)" if kind == "asp_blockface" else "geom"
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT ST_Distance(
                  {target_geom_expr},
                  ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography
                ) AS dist_m,
                ST_DWithin(
                  {target_geom_expr},
                  ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography,
                  %(radius)s
                ) AS within_fence
                FROM canonical_assets
                WHERE asset_id = %(asset_id)s
                """,
                {
                    "lon": req.lon,
                    "lat": req.lat,
                    "radius": allowed_radius_m,
                    "asset_id": asset["asset_id"],
                },
            )
            geo_row = cur.fetchone()
        dist_m = float(geo_row["dist_m"])
        signals["distance_to_asset_m"] = round(dist_m, 2)
        signals["allowed_radius_m"] = allowed_radius_m
        if not geo_row["within_fence"]:
            signals["reasons"].append("outside_surface_geofence")
            return AntifraudVerdict(False, "auto_rejected", 0.0, signals)
        trust_score += 0.150
    else:
        # Underground ('Subway'): allow street-access elevator sidewalk GPS OR underground breadcrumb
        used_sidewalk_gps = False
        if (
            kind == "elevator_escalator"
            and bool(official_meta.get("street_access"))
            and req.lat is not None
            and req.lon is not None
            and req.gps_accuracy_m is not None
            and req.gps_accuracy_m <= settings.max_gps_accuracy_m
        ):
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT ST_Distance(
                      geom,
                      ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography
                    ) AS dist_m,
                    ST_DWithin(
                      geom,
                      ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography,
                      %(radius)s
                    ) AS within_fence
                    FROM canonical_assets
                    WHERE asset_id = %(asset_id)s
                    """,
                    {
                        "lon": req.lon,
                        "lat": req.lat,
                        "radius": settings.surface_geofence_m,
                        "asset_id": asset["asset_id"],
                    },
                )
                srow = cur.fetchone()
            if srow and srow["within_fence"]:
                used_sidewalk_gps = True
                signals["verification_mode"] = "street_elevator_gps"
                signals["distance_to_asset_m"] = round(float(srow["dist_m"]), 2)
                trust_score += 0.150

        if not used_sidewalk_gps:
            signals["verification_mode"] = "underground_breadcrumb"
            if req.entrance_anchor_id is None:
                signals["reasons"].append("missing_entrance_anchor")
                return AntifraudVerdict(False, "auto_rejected", 0.0, signals)
            if not req.r2_anchor_key:
                signals["reasons"].append("missing_station_signage_photo")
                return AntifraudVerdict(False, "auto_rejected", 0.0, signals)

            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT asset_id, kind::text AS kind, complex_id, station_id,
                           ST_X(geom::geometry) AS lon, ST_Y(geom::geometry) AS lat
                    FROM canonical_assets
                    WHERE asset_id = %(eid)s
                    """,
                    {"eid": req.entrance_anchor_id},
                )
                entrance = cur.fetchone()

            if entrance is None or entrance["kind"] != "subway_entrance":
                signals["reasons"].append("invalid_entrance_anchor")
                return AntifraudVerdict(False, "auto_rejected", 0.0, signals)

            same_complex = (
                asset.get("complex_id") is not None
                and entrance.get("complex_id") == asset.get("complex_id")
            )
            same_station = (
                asset.get("station_id") is not None
                and entrance.get("station_id") == asset.get("station_id")
            )
            if not (same_complex or same_station):
                signals["reasons"].append("entrance_complex_mismatch")
                return AntifraudVerdict(False, "auto_rejected", 0.0, signals)

            if req.capture_token:
                ok, tok_payload, tok_err = verify_capture_token(
                    req.capture_token,
                    expected_user_id=user_id,
                    expected_complex_id=asset.get("complex_id"),
                    expected_entrance_id=req.entrance_anchor_id,
                )
                if not ok:
                    signals["reasons"].append(tok_err or "invalid_capture_token")
                    return AntifraudVerdict(False, "auto_rejected", 0.0, signals)
                token_age_sec = int(captured_at.timestamp()) - int(tok_payload["iat"])
                resolved_anchor_age = (
                    req.anchor_age_sec if req.anchor_age_sec is not None else token_age_sec
                )
                if token_age_sec < -5 or token_age_sec > settings.max_anchor_age_sec:
                    signals["reasons"].append("anchor_age_exceeded")
                    signals["anchor_age_sec"] = token_age_sec
                    return AntifraudVerdict(False, "auto_rejected", 0.0, signals, token_age_sec)
                signals["server_attested_token"] = True
                trust_score += 0.200

            if resolved_anchor_age is None:
                signals["reasons"].append("missing_anchor_age_sec")
                return AntifraudVerdict(False, "auto_rejected", 0.0, signals)
            if resolved_anchor_age < 0 or resolved_anchor_age > settings.max_anchor_age_sec:
                signals["reasons"].append("anchor_age_exceeded")
                signals["anchor_age_sec"] = resolved_anchor_age
                return AntifraudVerdict(
                    False, "auto_rejected", 0.0, signals, resolved_anchor_age
                )

            if ref_lon is None or ref_lat is None:
                ref_lon = float(entrance["lon"])
                ref_lat = float(entrance["lat"])

    # 4. Bidirectional Impossible-Travel Velocity Check (> 45 m/s against BOTH nearest prior AND nearest next capture)
    if ref_lon is not None and ref_lat is not None:
        neighbors: list[dict[str, Any]] = []
        with conn.cursor() as cur:
            for op, order_dir in (("<=", "DESC"), (">=", "ASC")):
                cur.execute(
                    f"""
                    SELECT s.submission_id,
                           s.captured_at,
                           ST_Distance(
                             COALESCE(s.capture_geom, ea.geom),
                             ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography
                           ) AS dist_m
                    FROM submissions s
                    LEFT JOIN canonical_assets ea ON ea.asset_id = s.entrance_anchor_id
                    WHERE s.user_id = %(user_id)s
                      AND s.status NOT IN ('auto_rejected', 'rejected')
                      AND s.is_canary = false
                      AND COALESCE(s.capture_geom, ea.geom) IS NOT NULL
                      AND s.captured_at {op} %(cat)s
                    ORDER BY s.captured_at {order_dir}
                    LIMIT 1
                    """,
                    {"user_id": user_id, "lon": ref_lon, "lat": ref_lat, "cat": captured_at},
                )
                row = cur.fetchone()
                if row is not None:
                    neighbors.append(row)

        for nb in neighbors:
            if nb["dist_m"] is None:
                continue
            dist_m = float(nb["dist_m"])
            nb_ts = nb["captured_at"].astimezone(timezone.utc)
            dt_sec = abs((captured_at - nb_ts).total_seconds())
            if dist_m > 100.0:
                implied_mps = float("inf") if dt_sec <= 0.0 else (dist_m / dt_sec)
                signals["implied_velocity_mps"] = (
                    9999.0 if implied_mps == float("inf") else round(implied_mps, 2)
                )
                if implied_mps > settings.max_velocity_mps:
                    signals["reasons"].append("impossible_travel_velocity")
                    return AntifraudVerdict(
                        False, "auto_rejected", 0.0, signals, resolved_anchor_age
                    )

    return AntifraudVerdict(
        passed=True,
        status="pending_peer_review",
        auto_trust_score=min(1.0, round(trust_score, 3)),
        spoof_signals=signals,
        resolved_anchor_age_sec=resolved_anchor_age,
    )

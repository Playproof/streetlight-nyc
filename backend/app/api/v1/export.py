from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response

from app.config import get_settings
from app.db import get_conn
from app.services.asp_calendar import NYC_TZ
from app.services.mta_outages import get_mta_outage_service
from app.services.r2 import get_r2_service
from app.services.sweep_nyc import get_sweep_nyc_service

router = APIRouter(tags=["export"])

TRANSIT_KINDS = ("subway_platform_barrier", "subway_entrance", "elevator_escalator")
ASP_KINDS = ("asp_sign_pole", "asp_blockface")


@router.get("/media/verified/{submission_id}")
def get_verified_media(
    submission_id: UUID,
    shot: Literal["primary", "anchor"] = Query(default="primary"),
) -> Response:
    """Serve PII-scrubbed photo ONLY when submission is peer-verified, non-canary, and not PII-redacted."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT r2_object_key, r2_anchor_key, status::text AS status, pii_redacted, is_canary
                FROM submissions
                WHERE submission_id = %(sid)s
                """,
                {"sid": submission_id},
            )
            row = cur.fetchone()
    if row is None or row["status"] != "verified" or bool(row["pii_redacted"]) or bool(row["is_canary"]):
        raise HTTPException(status_code=404, detail="Verified public media not available")

    key = row["r2_anchor_key"] if shot == "anchor" else row["r2_object_key"]
    if not key:
        raise HTTPException(status_code=404, detail="Requested media shot not available")

    try:
        webp_bytes = get_r2_service().get_bounded_bytes(key)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Media object missing") from exc

    return Response(
        content=webp_bytes,
        media_type="image/webp",
        headers={
            "Cache-Control": "public, max-age=30, must-revalidate",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/export/verified.geojson")
def get_verified_geojson(
    module: Literal["transit", "asp"] | None = Query(default=None),
) -> Response:
    """Public read-only CC BY 4.0 GeoJSON feed of peer-verified Streetlight.nyc ground truth."""
    settings = get_settings()
    outage_service = get_mta_outage_service()
    sweep_service = get_sweep_nyc_service()

    where_extra = ""
    params: dict[str, Any] = {}
    if module == "transit":
        where_extra = " AND a.kind::text = ANY(%(kinds)s)"
        params["kinds"] = list(TRANSIT_KINDS)
    elif module == "asp":
        where_extra = " AND a.kind::text = ANY(%(kinds)s)"
        params["kinds"] = list(ASP_KINDS)

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT a.asset_id,
                       a.kind::text AS kind,
                       a.socrata_portal,
                       a.socrata_uid,
                       a.external_key,
                       a.complex_id,
                       a.station_id,
                       a.gtfs_stop_id,
                       a.structure_type,
                       a.borough,
                       a.cscl_physical_id,
                       ST_X(a.geom::geometry) AS lon,
                       ST_Y(a.geom::geometry) AS lat,
                       ST_AsGeoJSON(a.segment_geom::geometry)::jsonb AS segment_geojson,
                       a.official_meta,
                       a.verified_state,
                       a.last_verified_at,
                       h.winning_submission,
                       s.r2_anchor_key,
                       s.pii_redacted,
                       s.captured_at AS winning_captured_at
                FROM canonical_assets a
                LEFT JOIN LATERAL (
                  SELECT winning_submission
                  FROM asset_state_history
                  WHERE asset_id = a.asset_id
                  ORDER BY promoted_at DESC
                  LIMIT 1
                ) h ON true
                LEFT JOIN submissions s ON s.submission_id = h.winning_submission
                WHERE a.last_verified_at IS NOT NULL
                {where_extra}
                ORDER BY a.last_verified_at DESC
                """,
                params,
            )
            rows = cur.fetchall()

    outage_map = (
        outage_service.get_outages_map()
        if any(r["kind"] == "elevator_escalator" for r in rows)
        else {}
    )
    asp_pids = [
        int(r["cscl_physical_id"])
        for r in rows
        if r["kind"] in ASP_KINDS and r.get("cscl_physical_id") is not None
    ]
    sweeps_map = sweep_service.get_sweeps_map(physical_ids=asp_pids) if asp_pids else {}

    features: list[dict[str, Any]] = []
    base_media_url = settings.s3_public_url.rstrip("/")

    for row in rows:
        meta = row["official_meta"] or {}
        is_redacted = bool(row["pii_redacted"])
        equipment_code = meta.get("equipment_code")
        if not equipment_code and row["external_key"].startswith("equip:"):
            equipment_code = row["external_key"].removeprefix("equip:")

        photo_url: str | None = None
        anchor_photo_url: str | None = None
        if row["winning_submission"] and not is_redacted:
            photo_url = f"{base_media_url}/{row['winning_submission']}"
            if row.get("r2_anchor_key"):
                anchor_photo_url = f"{base_media_url}/{row['winning_submission']}?shot=anchor"

        live_outage_dict: dict[str, Any] | None = None
        mta_discrepancy = False
        sweep_nyc_dict: dict[str, Any] | None = None
        dsny_discrepancy = False
        dot_sign_discrepancy = False
        vstate = dict(row["verified_state"] or {})
        if is_redacted:
            vstate.pop("observed_schedule_note", None)

        if row["kind"] == "elevator_escalator":
            lo = outage_service.lookup_equipment(row["external_key"], outage_map=outage_map)
            live_outage_dict = lo.model_dump()
            if vstate.get("operational_status") == "out_of_service" and not lo.is_out:
                mta_discrepancy = True
        elif row["kind"] == "asp_blockface":
            audit_ts = row.get("winning_captured_at") or row["last_verified_at"]
            audit_date_nyc = audit_ts.astimezone(NYC_TZ).date() if audit_ts else None
            sw = sweep_service.lookup_physical_id(
                row.get("cscl_physical_id"),
                target_date_nyc=audit_date_nyc,
                sweeps_map=sweeps_map,
            )
            sweep_nyc_dict = sw.model_dump()
            if (
                not is_redacted
                and audit_date_nyc is not None
                and vstate.get("mode") == "curb_audit"
                and vstate.get("curb_verdict") in ("center_lane_bypass", "ghost_no_show")
                and sweep_service.was_swept_on_nyc_date(
                    row.get("cscl_physical_id"), audit_date_nyc, sweeps_map=sweeps_map
                )
            ):
                dsny_discrepancy = True
        elif row["kind"] == "asp_sign_pole":
            if not is_redacted and vstate.get("discrepancy_type") not in (None, "matches_dot"):
                dot_sign_discrepancy = True

        geometry: dict[str, Any] = (
            row["segment_geojson"]
            if (row["kind"] == "asp_blockface" and isinstance(row.get("segment_geojson"), dict))
            else {
                "type": "Point",
                "coordinates": [round(float(row["lon"]), 6), round(float(row["lat"]), 6)],
            }
        )

        features.append(
            {
                "type": "Feature",
                "id": str(row["asset_id"]),
                "geometry": geometry,
                "properties": {
                    "asset_id": str(row["asset_id"]),
                    "kind": row["kind"],
                    "socrata_portal": row["socrata_portal"],
                    "socrata_uid": row["socrata_uid"],
                    "external_key": row["external_key"],
                    "station_id": row["station_id"],
                    "complex_id": row["complex_id"],
                    "gtfs_stop_id": row["gtfs_stop_id"],
                    "equipment_code": equipment_code,
                    "cscl_physical_id": row.get("cscl_physical_id"),
                    "dot_order_number": meta.get("order_number"),
                    "structure_type": row["structure_type"],
                    "borough": row["borough"],
                    "stop_name": meta.get("stop_name"),
                    "routes": meta.get("routes", []),
                    "verified_state": vstate,
                    "live_outage": live_outage_dict,
                    "mta_discrepancy": mta_discrepancy,
                    "sweep_nyc": sweep_nyc_dict,
                    "dsny_discrepancy": dsny_discrepancy,
                    "dot_sign_discrepancy": dot_sign_discrepancy,
                    "verified_photo_url": photo_url,
                    "verified_anchor_photo_url": anchor_photo_url,
                    "last_verified_at": (
                        row["last_verified_at"].astimezone(timezone.utc).isoformat()
                        if row["last_verified_at"]
                        else None
                    ),
                    "license": "CC-BY-4.0",
                },
            }
        )

    collection = {
        "type": "FeatureCollection",
        "metadata": {
            "project": "Streetlight.nyc",
            "module": module or "all",
            "license": "CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "feature_count": len(features),
        },
        "features": features,
    }

    return Response(
        content=json.dumps(collection, indent=2),
        media_type="application/geo+json",
        headers={
            "Access-Control-Allow-Origin": "*",
            "Cache-Control": "public, max-age=60",
            "X-Data-License": "CC-BY-4.0",
        },
    )


@router.get("/export/ticket-shield/{asset_id}")
def get_ticket_shield_dossier(asset_id: UUID) -> Response:
    """Mint a verifiable CC BY 4.0 NYC DOF Hearing Evidence Packet for a peer-verified ASP sign discrepancy."""
    settings = get_settings()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT a.asset_id,
                       a.kind::text AS kind,
                       a.socrata_portal,
                       a.socrata_uid,
                       a.external_key,
                       a.borough,
                       a.cscl_physical_id,
                       ST_X(a.geom::geometry) AS lon,
                       ST_Y(a.geom::geometry) AS lat,
                       COALESCE(h.official_meta_snapshot, a.official_meta) AS official_meta,
                       a.verified_state,
                       a.last_verified_at,
                       h.history_id,
                       h.winning_submission,
                       h.promoted_at,
                       s.captured_at,
                       s.uploaded_at,
                       s.primary_sha256,
                       s.anchor_sha256,
                       s.status::text AS sub_status,
                       s.pii_redacted,
                       s.is_canary,
                       s.r2_anchor_key,
                       s.spoof_signals
                FROM canonical_assets a
                JOIN LATERAL (
                  SELECT history_id, winning_submission, promoted_at, official_meta_snapshot
                  FROM asset_state_history
                  WHERE asset_id = a.asset_id
                  ORDER BY promoted_at DESC
                  LIMIT 1
                ) h ON true
                JOIN submissions s ON s.submission_id = h.winning_submission
                WHERE a.asset_id = %(aid)s
                """,
                {"aid": asset_id},
            )
            row = cur.fetchone()
            if (
                row is None
                or row["kind"] != "asp_sign_pole"
                or row["sub_status"] != "verified"
                or bool(row["pii_redacted"])
                or bool(row["is_canary"])
            ):
                raise HTTPException(
                    status_code=404,
                    detail="No peer-verified ASP sign discrepancy packet is available for this asset",
                )

            vstate = row["verified_state"] or {}
            discrepancy_type = vstate.get("discrepancy_type")
            if not discrepancy_type or discrepancy_type == "matches_dot":
                raise HTTPException(
                    status_code=404,
                    detail="Verified sign currently matches DOT official record; no discrepancy packet issued",
                )

            cur.execute(
                """
                SELECT COUNT(DISTINCT voter_id) FILTER (WHERE verdict = 'confirm') AS confirm_voters,
                       COALESCE(SUM(weight_applied) FILTER (WHERE verdict = 'confirm'), 0) AS confirm_weight
                FROM verification_votes
                WHERE submission_id = %(sid)s
                """,
                {"sid": row["winning_submission"]},
            )
            vagg = cur.fetchone()

    meta = row["official_meta"] or {}
    signals = row["spoof_signals"] or {}
    base_media_url = settings.s3_public_url.rstrip("/")
    sid_str = str(row["winning_submission"])

    # Immutable canonical core: hashes immutable DOT snapshot + actual scrubbed WebP SHA-256 digests + server timestamps
    immutable_core = {
        "asset": {
            "asset_id": str(row["asset_id"]),
            "external_key": row["external_key"],
            "socrata_portal": row["socrata_portal"],
            "socrata_uid": row["socrata_uid"],
            "borough": row["borough"],
            "on_street": meta.get("on_street"),
            "from_street": meta.get("from_street"),
            "to_street": meta.get("to_street"),
            "side_of_street": meta.get("side_of_street"),
            "cscl_physical_id": row.get("cscl_physical_id"),
            "dot_order_number": meta.get("order_number"),
            "dot_sign_code": meta.get("sign_code"),
            "dot_sign_description": meta.get("sign_description"),
            "dot_arrow_direction": meta.get("arrow_direction"),
            "dot_distance_from_intersection_ft": meta.get("distance_from_intersection"),
            "dot_completed_on_date": meta.get("order_completed_on_date"),
            "lat": round(float(row["lat"]), 6),
            "lon": round(float(row["lon"]), 6),
        },
        "evidence": {
            "history_id": str(row["history_id"]),
            "submission_id": sid_str,
            "discrepancy_type": discrepancy_type,
            "observed_schedule_note": vstate.get("observed_schedule_note"),
            "device_captured_at": row["captured_at"].astimezone(timezone.utc).isoformat(),
            "server_received_at": row["uploaded_at"].astimezone(timezone.utc).isoformat(),
            "verified_at": row["promoted_at"].astimezone(timezone.utc).isoformat(),
            "primary_photo_sha256": row.get("primary_sha256"),
            "anchor_photo_sha256": row.get("anchor_sha256"),
            "gps_distance_to_pole_m": signals.get("distance_to_asset_m"),
            "confirm_voters": int(vagg["confirm_voters"] or 0),
            "confirm_weight": float(vagg["confirm_weight"] or 0.0),
            "faces_blurred": int(signals.get("faces_blurred_primary", 0))
            + int(signals.get("faces_blurred_anchor", 0)),
            "plates_blurred": int(signals.get("plates_blurred_primary", 0))
            + int(signals.get("plates_blurred_anchor", 0)),
        },
    }
    canonical_bytes = json.dumps(immutable_core, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(canonical_bytes).hexdigest()
    attestation_hmac = hmac.new(
        settings.capture_token_secret.encode("utf-8"),
        canonical_bytes,
        hashlib.sha256,
    ).hexdigest()

    evidence_out = {
        **immutable_core["evidence"],
        "captured_at": immutable_core["evidence"]["device_captured_at"],
        "uploaded_at": immutable_core["evidence"]["server_received_at"],
        "primary_photo_url": f"{base_media_url}/{sid_str}",
        "anchor_photo_url": f"{base_media_url}/{sid_str}?shot=anchor" if row.get("r2_anchor_key") else None,
    }

    dossier = {
        "dossier_id": f"SL-TS-{digest[:12].upper()}",
        "project": "Streetlight.nyc — App 02 Curb & ASP (Ticket Shield)",
        "license": "CC-BY-4.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "integrity_sha256": digest,
        "attestation_hmac_sha256": attestation_hmac,
        "asset": immutable_core["asset"],
        "evidence": evidence_out,
        "legal_notice_en": (
            "Community-verified curb evidence published under CC BY 4.0 for reference in NYC Department of Finance "
            "Administrative Law Judge hearings. Not legal advice. Server-attested receipt time is server_received_at "
            "(device_captured_at is self-reported by the contributor's device and may lag offline upload)."
        ),
        "legal_notice_es": (
            "Evidencia comunitaria verificada bajo licencia CC BY 4.0 como referencia para audiencias del "
            "Departamento de Finanzas de NYC (DOF). No constituye asesoría legal. La hora certificada por el servidor "
            "es server_received_at (device_captured_at es reportada por el dispositivo y puede tener retraso offline)."
        ),
    }

    return Response(
        content=json.dumps(dossier, indent=2),
        media_type="application/json",
        headers={
            "Access-Control-Allow-Origin": "*",
            "Cache-Control": "public, max-age=30, must-revalidate",
            "X-Data-License": "CC-BY-4.0",
        },
    )

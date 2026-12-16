from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response

from app.config import get_settings
from app.db import get_conn
from app.services.mta_outages import get_mta_outage_service
from app.services.r2 import get_r2_service

router = APIRouter(tags=["export"])


@router.get("/media/verified/{submission_id}")
def get_verified_media(submission_id: UUID) -> Response:
    """Serve PII-scrubbed photo ONLY when submission is peer-verified, non-canary, and not PII-redacted."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT r2_object_key, status::text AS status, pii_redacted, is_canary
                FROM submissions
                WHERE submission_id = %(sid)s
                """,
                {"sid": submission_id},
            )
            row = cur.fetchone()
    if row is None or row["status"] != "verified" or bool(row["pii_redacted"]) or bool(row["is_canary"]):
        raise HTTPException(status_code=404, detail="Verified public media not available")

    try:
        webp_bytes = get_r2_service().get_bounded_bytes(row["r2_object_key"])
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Media object missing") from exc

    return Response(
        content=webp_bytes,
        media_type="image/webp",
        headers={
            "Cache-Control": "public, max-age=300",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/export/verified.geojson")
def get_verified_geojson() -> Response:
    """Public read-only CC BY 4.0 GeoJSON feed of peer-verified NYC transit ground truth."""
    settings = get_settings()
    outage_service = get_mta_outage_service()
    outage_map = outage_service.get_outages_map()

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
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
                       ST_X(a.geom::geometry) AS lon,
                       ST_Y(a.geom::geometry) AS lat,
                       a.official_meta,
                       a.verified_state,
                       a.last_verified_at,
                       h.winning_submission,
                       s.pii_redacted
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
                ORDER BY a.last_verified_at DESC
                """
            )
            rows = cur.fetchall()

    features: list[dict[str, Any]] = []
    base_media_url = settings.s3_public_url.rstrip("/")

    for row in rows:
        meta = row["official_meta"] or {}
        equipment_code = meta.get("equipment_code")
        if not equipment_code and row["external_key"].startswith("equip:"):
            equipment_code = row["external_key"].removeprefix("equip:")

        photo_url: str | None = None
        if row["winning_submission"] and not bool(row["pii_redacted"]):
            photo_url = f"{base_media_url}/{row['winning_submission']}"

        live_outage_dict: dict[str, Any] | None = None
        mta_discrepancy = False
        vstate = row["verified_state"] or {}
        if row["kind"] == "elevator_escalator":
            lo = outage_service.lookup_equipment(row["external_key"], outage_map=outage_map)
            live_outage_dict = lo.model_dump()
            if vstate.get("operational_status") == "out_of_service" and not lo.is_out:
                mta_discrepancy = True

        features.append(
            {
                "type": "Feature",
                "id": str(row["asset_id"]),
                "geometry": {
                    "type": "Point",
                    "coordinates": [round(float(row["lon"]), 6), round(float(row["lat"]), 6)],
                },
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
                    "structure_type": row["structure_type"],
                    "borough": row["borough"],
                    "stop_name": meta.get("stop_name"),
                    "routes": meta.get("routes", []),
                    "verified_state": vstate,
                    "live_outage": live_outage_dict,
                    "mta_discrepancy": mta_discrepancy,
                    "verified_photo_url": photo_url,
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
            "module": "Milestone 1 — Transit & Accessibility Ground Truth",
            "license": "CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "feature_count": len(features),
        },
        "features": features,
    }
    import json

    return Response(
        content=json.dumps(collection, indent=2),
        media_type="application/geo+json",
        headers={
            "Access-Control-Allow-Origin": "*",
            "Cache-Control": "public, max-age=60",
            "X-Data-License": "CC-BY-4.0",
        },
    )

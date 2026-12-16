from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from app.config import get_settings
from app.db import get_conn
from app.models.schemas import (
    CaptureSessionTokenRequest,
    CaptureSessionTokenResponse,
    NearbyAssetOut,
)
from app.services.antifraud import mint_capture_token
from app.services.auth_service import get_current_user
from app.services.mta_outages import get_mta_outage_service

router = APIRouter(tags=["assets"])


@router.get("/assets/nearby", response_model=list[NearbyAssetOut])
def get_nearby_assets(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
    radius_m: float = Query(default=800.0, ge=10.0, le=25000.0),
    kind: Literal["subway_platform_barrier", "subway_entrance", "elevator_escalator"] | None = Query(
        default=None
    ),
    limit: int = Query(default=250, ge=1, le=1000),
) -> list[NearbyAssetOut]:
    outage_service = get_mta_outage_service()
    outage_map = outage_service.get_outages_map()
    now = datetime.now(timezone.utc)

    sql = """
    SELECT asset_id,
           kind::text AS kind,
           socrata_uid,
           external_key,
           complex_id,
           station_id,
           gtfs_stop_id,
           structure_type,
           borough,
           ST_Y(geom::geometry) AS lat,
           ST_X(geom::geometry) AS lon,
           ST_Distance(
             geom,
             ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography
           ) AS distance_m,
           official_meta,
           verified_state,
           stale_after_days,
           last_verified_at
    FROM canonical_assets
    WHERE ST_DWithin(
      geom,
      ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography,
      %(radius_m)s
    )
    """
    params: dict[str, Any] = {"lat": lat, "lon": lon, "radius_m": radius_m, "limit": limit}
    if kind is not None:
        sql += " AND kind = %(kind)s::asset_kind"
        params["kind"] = kind
    sql += " ORDER BY distance_m ASC LIMIT %(limit)s"

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()

    results: list[NearbyAssetOut] = []
    for row in rows:
        last_ver = row["last_verified_at"]
        stale_days = int(row["stale_after_days"] or 90)
        is_stale = (last_ver is None) or ((now - last_ver.astimezone(timezone.utc)) > timedelta(days=stale_days))
        live_outage = None
        mta_discrepancy = False
        vstate = row["verified_state"] or {}

        if row["kind"] == "elevator_escalator":
            live_outage = outage_service.lookup_equipment(row["external_key"], outage_map=outage_map)
            if vstate.get("operational_status") == "out_of_service" and not live_outage.is_out:
                mta_discrepancy = True

        results.append(
            NearbyAssetOut(
                asset_id=row["asset_id"],
                kind=row["kind"],
                socrata_uid=row["socrata_uid"],
                external_key=row["external_key"],
                complex_id=row["complex_id"],
                station_id=row["station_id"],
                gtfs_stop_id=row["gtfs_stop_id"],
                structure_type=row["structure_type"],
                borough=row["borough"],
                lat=float(row["lat"]),
                lon=float(row["lon"]),
                distance_m=round(float(row["distance_m"]), 2),
                official_meta=row["official_meta"] or {},
                verified_state=vstate,
                last_verified_at=last_ver,
                is_stale=is_stale,
                live_outage=live_outage,
                mta_discrepancy=mta_discrepancy,
            )
        )
    return results


@router.post("/captures/session-token", response_model=CaptureSessionTokenResponse)
def post_capture_session_token(
    req: CaptureSessionTokenRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> CaptureSessionTokenResponse:
    settings = get_settings()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT asset_id, kind::text AS kind, complex_id,
                       ST_DWithin(
                         geom,
                         ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography,
                         %(radius)s
                       ) AS within_entrance
                FROM canonical_assets
                WHERE asset_id = %(eid)s
                """,
                {
                    "lon": req.lon,
                    "lat": req.lat,
                    "radius": settings.entrance_breadcrumb_geofence_m,
                    "eid": req.entrance_anchor_id,
                },
            )
            entrance = cur.fetchone()

    if entrance is None or entrance["kind"] != "subway_entrance":
        raise HTTPException(status_code=404, detail="Subway entrance anchor not found")
    if entrance["complex_id"] != req.complex_id:
        raise HTTPException(status_code=422, detail="Entrance does not belong to specified complex_id")
    if req.gps_accuracy_m > max(settings.max_gps_accuracy_m, 35.0):
        raise HTTPException(status_code=422, detail="Street GPS accuracy insufficient for entrance lock")
    if not entrance["within_entrance"]:
        raise HTTPException(
            status_code=422,
            detail=f"Must be within {int(settings.entrance_breadcrumb_geofence_m)}m of entrance to start underground quest",
        )

    tok, issued, expires = mint_capture_token(
        user_id=user["user_id"],
        complex_id=req.complex_id,
        entrance_anchor_id=req.entrance_anchor_id,
    )
    return CaptureSessionTokenResponse(
        capture_token=tok,
        complex_id=req.complex_id,
        entrance_anchor_id=req.entrance_anchor_id,
        issued_at=issued,
        expires_at=expires,
    )

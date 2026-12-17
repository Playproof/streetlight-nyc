from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from app.config import get_settings
from app.db import get_conn
from app.models.schemas import (
    AspCalendarDayOut,
    AspCalendarResponse,
    AspLiveStatusOut,
    AssetKindLiteral,
    CaptureSessionTokenRequest,
    CaptureSessionTokenResponse,
    NearbyAssetOut,
)
from app.services.antifraud import mint_capture_token
from app.services.asp_calendar import NYC_TZ, compute_blockface_phase, get_asp_calendar_service
from app.services.auth_service import get_current_user
from app.services.mta_outages import get_mta_outage_service
from app.services.sweep_nyc import fetch_corridor_broom_radar, get_sweep_nyc_service

router = APIRouter(tags=["assets"])

TRANSIT_KINDS = ("subway_platform_barrier", "subway_entrance", "elevator_escalator")
ASP_KINDS = ("asp_sign_pole", "asp_blockface")


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


@router.get("/asp/calendar", response_model=AspCalendarResponse)
def get_asp_calendar(
    days: int = Query(default=14, ge=1, le=90),
) -> AspCalendarResponse:
    """Return NYC DOT Alternate Side Parking suspension schedule (offline-cacheable by PWA)."""
    cal = get_asp_calendar_service()
    nyc_now = _now_utc().astimezone(NYC_TZ)
    entries = [AspCalendarDayOut.model_validate(d) for d in cal.get_calendar_range(nyc_now.date(), days=days)]
    return AspCalendarResponse(
        nyc_now_iso=nyc_now.isoformat(),
        today=entries[0],
        days=entries,
    )


@router.get("/assets/nearby", response_model=list[NearbyAssetOut])
def get_nearby_assets(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
    radius_m: float = Query(default=800.0, ge=10.0, le=25000.0),
    kind: AssetKindLiteral | None = Query(default=None),
    module: Literal["transit", "asp"] | None = Query(default=None),
    limit: int = Query(default=250, ge=1, le=1000),
) -> list[NearbyAssetOut]:
    outage_service = get_mta_outage_service()
    now = _now_utc()
    nyc_today = now.astimezone(NYC_TZ).date()

    # Use explicit OR over indexed geom & segment_geom columns so PostGIS uses both GIST indexes
    sql = """
    SELECT a.asset_id,
           a.kind::text AS kind,
           a.socrata_uid,
           a.external_key,
           a.complex_id,
           a.station_id,
           a.gtfs_stop_id,
           a.structure_type,
           a.borough,
           a.cscl_physical_id,
           ST_Y(a.geom::geometry) AS lat,
           ST_X(a.geom::geometry) AS lon,
           ST_AsGeoJSON(a.segment_geom::geometry)::jsonb AS segment_geojson,
           ST_Distance(
             COALESCE(a.segment_geom, a.geom),
             ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography
           ) AS distance_m,
           a.official_meta,
           a.verified_state,
           a.stale_after_days,
           a.last_verified_at,
           s.pii_redacted AS latest_pii_redacted,
           s.captured_at AS latest_captured_at
    FROM canonical_assets a
    LEFT JOIN LATERAL (
      SELECT winning_submission
      FROM asset_state_history
      WHERE asset_id = a.asset_id
      ORDER BY promoted_at DESC
      LIMIT 1
    ) h ON true
    LEFT JOIN submissions s ON s.submission_id = h.winning_submission
    WHERE (
      ST_DWithin(
        a.geom,
        ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography,
        %(radius_m)s
      )
      OR (
        a.segment_geom IS NOT NULL
        AND ST_DWithin(
          a.segment_geom,
          ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography,
          %(radius_m)s
        )
      )
    )
    """
    params: dict[str, Any] = {"lat": lat, "lon": lon, "radius_m": radius_m, "limit": limit}
    if kind is not None:
        sql += " AND a.kind = %(kind)s::asset_kind"
        params["kind"] = kind
    elif module == "transit":
        sql += " AND a.kind::text = ANY(%(kinds)s)"
        params["kinds"] = list(TRANSIT_KINDS)
    elif module == "asp":
        sql += " AND a.kind::text = ANY(%(kinds)s)"
        params["kinds"] = list(ASP_KINDS)
    sql += " ORDER BY distance_m ASC LIMIT %(limit)s"

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()

        asp_blockfaces = [r for r in rows if r["kind"] == "asp_blockface"]
        radar_map = (
            fetch_corridor_broom_radar(conn, asp_blockfaces, now_utc=now)
            if asp_blockfaces
            else {}
        )

    has_elevators = any(r["kind"] == "elevator_escalator" for r in rows)
    outage_map = outage_service.get_outages_map() if has_elevators else {}

    asp_pids = [
        int(r["cscl_physical_id"])
        for r in rows
        if r["kind"] in ASP_KINDS and r.get("cscl_physical_id") is not None
    ]
    sweep_service = get_sweep_nyc_service()
    sweeps_map = sweep_service.get_sweeps_map(physical_ids=asp_pids) if asp_pids else {}
    cal_service = get_asp_calendar_service()

    results: list[NearbyAssetOut] = []
    for row in rows:
        last_ver = row["last_verified_at"]
        stale_days = int(row["stale_after_days"] or 90)
        is_stale = (last_ver is None) or ((now - last_ver.astimezone(timezone.utc)) > timedelta(days=stale_days))
        live_outage = None
        mta_discrepancy = False
        asp_live: AspLiveStatusOut | None = None
        vstate = row["verified_state"] or {}
        meta = row["official_meta"] or {}
        is_redacted = bool(row.get("latest_pii_redacted"))

        if row["kind"] == "elevator_escalator":
            live_outage = outage_service.lookup_equipment(row["external_key"], outage_map=outage_map)
            if vstate.get("operational_status") == "out_of_service" and not live_outage.is_out:
                mta_discrepancy = True

        elif row["kind"] == "asp_blockface":
            radar = radar_map.get(str(row["asset_id"]))
            # Only trusted (verified / Tier 2+ / >=2 proven contributors) sightings flip phase to broom_passed_hold
            trusted_passed = bool(
                radar and radar.broom_passed_here and radar.confidence == "verified"
            )
            phase, day_st, active_win = compute_blockface_phase(
                schedules=meta.get("schedules") or [],
                now_utc=now,
                calendar_service=cal_service,
                broom_passed_here=trusted_passed,
            )
            sweep_st = sweep_service.lookup_physical_id(
                row.get("cscl_physical_id"),
                target_date_nyc=nyc_today,
                sweeps_map=sweeps_map,
            )
            audit_ts = row.get("latest_captured_at") or last_ver
            audit_date_nyc = audit_ts.astimezone(NYC_TZ).date() if audit_ts else None
            dsny_disc = bool(
                not is_redacted
                and audit_date_nyc is not None
                and audit_date_nyc == nyc_today
                and vstate.get("mode") == "curb_audit"
                and vstate.get("curb_verdict") in ("center_lane_bypass", "ghost_no_show")
                and sweep_service.was_swept_on_nyc_date(
                    row.get("cscl_physical_id"), audit_date_nyc, sweeps_map=sweeps_map
                )
            )
            asp_live = AspLiveStatusOut(
                phase=phase,
                day_status=AspCalendarDayOut.model_validate(day_st),
                active_window=active_win,
                sweep_nyc=sweep_st,
                dsny_discrepancy=dsny_disc,
                dot_sign_discrepancy=False,
                corridor_radar=radar,
                ticket_shield_ready=False,
            )

        elif row["kind"] == "asp_sign_pole":
            sched = meta.get("parsed_schedule")
            schedules = [sched] if isinstance(sched, dict) else []
            phase, day_st, active_win = compute_blockface_phase(
                schedules=schedules,
                now_utc=now,
                calendar_service=cal_service,
                broom_passed_here=False,
            )
            dot_disc = bool(
                not is_redacted
                and last_ver is not None
                and vstate.get("discrepancy_type") not in (None, "matches_dot")
            )
            asp_live = AspLiveStatusOut(
                phase=phase,
                day_status=AspCalendarDayOut.model_validate(day_st),
                active_window=active_win,
                sweep_nyc=None,
                dsny_discrepancy=False,
                dot_sign_discrepancy=dot_disc,
                corridor_radar=None,
                ticket_shield_ready=dot_disc,
            )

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
                official_meta=meta,
                verified_state=vstate,
                last_verified_at=last_ver,
                is_stale=is_stale,
                live_outage=live_outage,
                mta_discrepancy=mta_discrepancy,
                cscl_physical_id=row.get("cscl_physical_id"),
                segment_geojson=row.get("segment_geojson"),
                asp_live=asp_live,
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

    token, issued, expires = mint_capture_token(
        user_id=user["user_id"],
        complex_id=req.complex_id,
        entrance_anchor_id=req.entrance_anchor_id,
    )
    return CaptureSessionTokenResponse(
        capture_token=token,
        complex_id=req.complex_id,
        entrance_anchor_id=req.entrance_anchor_id,
        issued_at=issued,
        expires_at=expires,
    )

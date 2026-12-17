"""DSNY SweepNYC (c23c-uwsm) per-segment TTL poller + Hardened Corridor Broom Radar."""

from __future__ import annotations

import json
import logging
import math
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import psycopg

from app.config import REPO_ROOT, get_settings
from app.models.schemas import BroomRadarAlertOut, SweepNycStatusOut
from app.services.asp_calendar import get_asp_calendar_service

logger = logging.getLogger("streetlight.sweep_nyc")

NYC_TZ = ZoneInfo("America/New_York")
FIXTURE_PATH = REPO_ROOT / "backend" / "etl" / "fixtures" / "sweep_nyc_sample.json"
CACHE_TTL_SEC = 300.0
RADAR_LOOKBACK_MINUTES = 60
RADAR_CORROBORATION_MINUTES = 15
RADAR_MAX_UPSTREAM_M = 1200.0


def _parse_socrata_nyc_timestamp(raw: str | None) -> datetime | None:
    if not raw or not str(raw).strip():
        return None
    s = str(raw).strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(s, fmt).replace(tzinfo=NYC_TZ)
            return dt.astimezone(timezone.utc)
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=NYC_TZ)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def parse_sweep_nyc_payload(records: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """Index SweepNYC rows by integer CSCL physical_id, keeping the latest non-null visit."""
    by_pid: dict[int, dict[str, Any]] = {}
    for rec in records:
        raw_pid = rec.get("physical_id") or rec.get("physicalid")
        if raw_pid is None:
            continue
        try:
            pid = int(float(str(raw_pid).strip()))
        except ValueError:
            continue
        visited_dt = _parse_socrata_nyc_timestamp(rec.get("date_visited"))
        if visited_dt is None:
            continue
        existing = by_pid.get(pid)
        if existing is None or visited_dt > existing["visited_dt"]:
            by_pid[pid] = {
                "visited_dt": visited_dt,
                "date_visited": visited_dt.isoformat(),
                "cscl_version": (str(rec.get("cscl_version") or "").strip() or None),
            }
    return by_pid


class SweepNycService:
    """Thread-safe per-physical_id TTL cache preventing cross-neighborhood cache poisoning."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._pid_cache: dict[int, tuple[float, dict[str, Any] | None]] = {}
        self._fixture_loaded: bool = False
        self._fixture_map: dict[int, dict[str, Any]] = {}

    def _get_fixture_map(self) -> dict[int, dict[str, Any]]:
        with self._lock:
            if not self._fixture_loaded:
                if FIXTURE_PATH.exists():
                    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
                    self._fixture_map = parse_sweep_nyc_payload(raw)
                self._fixture_loaded = True
            return dict(self._fixture_map)

    def get_sweeps_map(
        self,
        physical_ids: list[int] | None = None,
        force_refresh: bool = False,
    ) -> dict[int, dict[str, Any]]:
        settings = get_settings()
        feed_url = (settings.sweep_nyc_feed_url or "").strip()

        if feed_url.lower() == "fixture":
            return self._get_fixture_map()

        now = time.monotonic()
        requested = sorted({int(p) for p in (physical_ids or [])})

        if not requested:
            # Return non-expired cached entries without poisoning global state
            with self._lock:
                return {
                    pid: rec
                    for pid, (ts, rec) in self._pid_cache.items()
                    if rec is not None and (now - ts) < CACHE_TTL_SEC
                }

        missing: list[int] = []
        result: dict[int, dict[str, Any]] = {}
        with self._lock:
            for pid in requested:
                cached = self._pid_cache.get(pid)
                if not force_refresh and cached is not None and (now - cached[0]) < CACHE_TTL_SEC:
                    if cached[1] is not None:
                        result[pid] = cached[1]
                else:
                    missing.append(pid)

        if missing and feed_url:
            headers: dict[str, str] = {"Accept": "application/json"}
            token = settings.socrata_app_token
            if token and token != "your_tyler_app_token":
                headers["X-App-Token"] = token

            fetched_all: dict[int, dict[str, Any]] = {}
            fetch_ok = True
            try:
                with httpx.Client(timeout=8.0, headers=headers) as client:
                    for idx in range(0, len(missing), 150):
                        chunk = missing[idx : idx + 150]
                        id_list = ",".join(f"'{int(p)}'" for p in chunk)
                        resp = client.get(
                            feed_url,
                            params={
                                "$where": f"date_visited IS NOT NULL AND physical_id in({id_list})",
                                "$order": "date_visited DESC",
                                "$limit": 2000,
                            },
                        )
                        resp.raise_for_status()
                        payload = resp.json()
                        if isinstance(payload, list):
                            fetched_all.update(parse_sweep_nyc_payload(payload))
            except Exception as exc:
                fetch_ok = False
                logger.warning("Live SweepNYC feed unreachable (%s)", exc)

            if fetch_ok:
                ts_now = time.monotonic()
                with self._lock:
                    for pid in missing:
                        rec = fetched_all.get(pid)
                        self._pid_cache[pid] = (ts_now, rec)
                        if rec is not None:
                            result[pid] = rec
            elif settings.is_dev_or_test:
                # Fixture fallback strictly restricted to dev/test (fail closed in production!)
                fmap = self._get_fixture_map()
                for pid in missing:
                    if pid in fmap:
                        result[pid] = fmap[pid]

        return result

    def lookup_physical_id(
        self,
        physical_id: int | None,
        target_date_nyc: date | None = None,
        sweeps_map: dict[int, dict[str, Any]] | None = None,
    ) -> SweepNycStatusOut:
        if physical_id is None:
            return SweepNycStatusOut(swept_logged=False, visited_today=False)
        pid = int(physical_id)
        smap = sweeps_map if sweeps_map is not None else self.get_sweeps_map(physical_ids=[pid])
        rec = smap.get(pid)
        if not rec:
            return SweepNycStatusOut(swept_logged=False, visited_today=False)
        ref_date = target_date_nyc or datetime.now(NYC_TZ).date()
        visited_nyc_date = rec["visited_dt"].astimezone(NYC_TZ).date()
        return SweepNycStatusOut(
            swept_logged=True,
            date_visited=rec["date_visited"],
            cscl_version=rec["cscl_version"],
            visited_today=(visited_nyc_date == ref_date),
        )

    def was_swept_on_nyc_date(
        self,
        physical_id: int | None,
        target_date_nyc: date,
        sweeps_map: dict[int, dict[str, Any]] | None = None,
    ) -> bool:
        st = self.lookup_physical_id(
            physical_id, target_date_nyc=target_date_nyc, sweeps_map=sweeps_map
        )
        return bool(st.swept_logged and st.visited_today)


def _planar_delta_m(lon1: float, lat1: float, lon2: float, lat2: float) -> tuple[float, float, float]:
    cos_lat = math.cos(math.radians(40.7128))
    dx = (lon2 - lon1) * 111_320.0 * cos_lat
    dy = (lat2 - lat1) * 110_540.0
    return dx, dy, math.hypot(dx, dy)


def _is_upstream_on_corridor(
    sighting_lon: float,
    sighting_lat: float,
    target_meta: dict[str, Any],
    target_lon: float,
    target_lat: float,
) -> tuple[bool, float]:
    """Check whether a broom sighting lies upstream of the target blockface along CSCL traffic flow."""
    dx, dy, dist_m = _planar_delta_m(sighting_lon, sighting_lat, target_lon, target_lat)
    if dist_m > RADAR_MAX_UPSTREAM_M:
        return False, dist_m
    if dist_m < 15.0:
        return True, dist_m

    trafdir = str(target_meta.get("trafdir") or "TW").upper()
    if trafdir == "TW":
        return True, dist_m

    start_coord = target_meta.get("start_coord")
    end_coord = target_meta.get("end_coord")
    if not (
        isinstance(start_coord, list)
        and isinstance(end_coord, list)
        and len(start_coord) >= 2
        and len(end_coord) >= 2
    ):
        return True, dist_m

    vx, vy, vlen = _planar_delta_m(
        float(start_coord[0]),
        float(start_coord[1]),
        float(end_coord[0]),
        float(end_coord[1]),
    )
    if vlen <= 1e-3:
        return True, dist_m
    if trafdir == "TF":
        vx, vy = -vx, -vy

    cos_theta = (dx * vx + dy * vy) / (dist_m * vlen)
    return (cos_theta >= 0.35), dist_m


def _is_radar_window_active(schedules: list[dict[str, Any]], now_utc: datetime) -> bool:
    """Radar only broadcasts during active ASP windows (from 15m pre-start through window end) on IN_EFFECT days."""
    nyc_dt = now_utc.astimezone(NYC_TZ)
    day_st = get_asp_calendar_service().get_day_status(nyc_dt.date())
    if day_st["status"] != "IN_EFFECT":
        return False
    now_min = nyc_dt.hour * 60 + nyc_dt.minute
    weekday = nyc_dt.weekday()
    for win in schedules or []:
        if weekday in (win.get("day_numbers") or []):
            smin = int(win["start_min"])
            emin = int(win["end_min"])
            if (smin - 15) <= now_min <= emin:
                return True
    return False


def fetch_corridor_broom_radar(
    conn: psycopg.Connection,
    blockfaces: list[dict[str, Any]],
    now_utc: datetime | None = None,
) -> dict[str, BroomRadarAlertOut]:
    """Compute hardened telemetry-only Broom Radar alerts (zero unverified photo leak, anti-Sybil corroboration)."""
    if not blockfaces:
        return {}

    eval_now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    active_blockfaces = [
        b
        for b in blockfaces
        if _is_radar_window_active((b.get("official_meta") or {}).get("schedules") or [], eval_now)
    ]
    if not active_blockfaces:
        return {}

    corridors = sorted(
        {
            str((b.get("official_meta") or {}).get("corridor_street") or "").strip()
            for b in active_blockfaces
            if (b.get("official_meta") or {}).get("corridor_street")
        }
    )
    if not corridors:
        return {}

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT s.submission_id,
                   s.asset_id,
                   s.user_id,
                   s.captured_at,
                   s.status::text AS status,
                   u.trust_tier,
                   u.accepted_captures,
                   a.external_key,
                   a.borough,
                   ST_X(a.geom::geometry) AS lon,
                   ST_Y(a.geom::geometry) AS lat,
                   a.official_meta->>'corridor_street' AS corridor_street,
                   a.official_meta->>'on_street' AS on_street,
                   a.official_meta->>'side_of_street' AS side_of_street
            FROM submissions s
            JOIN canonical_assets a ON a.asset_id = s.asset_id
            JOIN users u ON u.user_id = s.user_id
            WHERE a.kind = 'asp_blockface'
              AND s.is_canary = false
              AND s.pii_redacted = false
              AND u.shadowbanned = false
              AND s.status IN ('pending_peer_review', 'verified')
              AND s.claimed_state->>'mode' = 'broom_sighting'
              AND s.captured_at >= %(cutoff)s
              AND a.official_meta->>'corridor_street' = ANY(%(corridors)s)
            ORDER BY s.captured_at DESC
            """,
            {
                "cutoff": eval_now - timedelta(minutes=RADAR_LOOKBACK_MINUTES),
                "corridors": corridors,
            },
        )
        sightings = cur.fetchall()

    if not sightings:
        return {}

    corroboration_cutoff = eval_now - timedelta(minutes=RADAR_CORROBORATION_MINUTES)
    alerts: dict[str, BroomRadarAlertOut] = {}

    for bf in active_blockfaces:
        bf_id = str(bf["asset_id"])
        meta = bf.get("official_meta") or {}
        corridor = str(meta.get("corridor_street") or "").strip()
        if not corridor:
            continue
        bf_boro = str(bf["borough"])
        bf_side = str(meta.get("side_of_street") or "")
        bf_lon = float(bf["lon"])
        bf_lat = float(bf["lat"])

        matched_sightings: list[tuple[bool, float, dict[str, Any]]] = []
        proven_corroborators: set[str] = set()

        for sg in sightings:
            if str(sg["borough"]) != bf_boro or str(sg["corridor_street"]) != corridor:
                continue
            if bf_side and sg.get("side_of_street") and str(sg["side_of_street"]) != bf_side:
                continue

            is_same_block = str(sg["asset_id"]) == bf_id
            if is_same_block:
                dist_m = 0.0
                upstream_ok = True
            else:
                upstream_ok, dist_m = _is_upstream_on_corridor(
                    float(sg["lon"]),
                    float(sg["lat"]),
                    meta,
                    bf_lon,
                    bf_lat,
                )
            if not upstream_ok:
                continue

            matched_sightings.append((is_same_block, dist_m, sg))
            # Only proven contributors (accepted_captures >= 1) or peer-verified items count toward corroboration
            if sg["captured_at"].astimezone(timezone.utc) >= corroboration_cutoff and (
                sg["status"] == "verified" or int(sg["accepted_captures"]) >= 1
            ):
                proven_corroborators.add(str(sg["user_id"]))

        if not matched_sightings:
            continue

        # Rank peer-verified sightings BEFORE unverified pending sightings, then same-block, then closest distance
        matched_sightings.sort(
            key=lambda item: (
                0 if item[2]["status"] == "verified" else 1,
                0 if item[0] else 1,
                item[1],
            )
        )
        is_same_block, dist_m, sg = matched_sightings[0]
        corr_count = len(proven_corroborators)
        is_trusted = (
            sg["status"] == "verified"
            or int(sg["trust_tier"]) >= 2
            or corr_count >= 2
        )
        blocks_up = 0 if is_same_block else max(1, int(round(dist_m / 85.0)))
        eta_min = 0 if is_same_block else max(1, int(round(dist_m / 180.0)))
        age_min = max(
            0,
            int(round((eval_now - sg["captured_at"].astimezone(timezone.utc)).total_seconds() / 60.0)),
        )

        alerts[bf_id] = BroomRadarAlertOut(
            broom_passed_here=is_same_block,
            source_blockface_key=str(sg["external_key"]),
            source_street=str(sg.get("on_street") or corridor),
            blocks_upstream=blocks_up,
            distance_m=round(dist_m, 1),
            eta_minutes=eta_min,
            minutes_ago=age_min,
            spotted_at=sg["captured_at"].astimezone(timezone.utc).isoformat(),
            confidence="verified" if is_trusted else "unconfirmed",
            corroboration_count=max(1, corr_count),
        )

    return alerts


_sweep_nyc_service = SweepNycService()


def get_sweep_nyc_service() -> SweepNycService:
    return _sweep_nyc_service

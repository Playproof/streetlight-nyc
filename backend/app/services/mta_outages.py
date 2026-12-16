"""Live MTA Elevator & Escalator (ENE) outage feed poller with active vs upcoming partitioning."""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.config import REPO_ROOT, get_settings
from app.models.schemas import LiveOutageOut

logger = logging.getLogger("streetlight.mta_outages")

NYC_TZ = ZoneInfo("America/New_York")
FIXTURE_PATH = REPO_ROOT / "backend" / "etl" / "fixtures" / "mta_outages_sample.json"
CACHE_TTL_SEC = 300.0


def _parse_mta_datetime(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return None
    s = raw.strip()
    for fmt in ("%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(s, fmt).replace(tzinfo=NYC_TZ)
            return dt.astimezone(timezone.utc).isoformat()
        except ValueError:
            continue
    return s


def parse_mta_ene_payload(records: list[dict[str, Any]]) -> dict[str, LiveOutageOut]:
    """Index MTA nyct_ene.json records by equipment_code ('EL306'), separating active from upcoming."""
    active_by_equip: dict[str, dict[str, Any]] = {}
    upcoming_by_equip: dict[str, str] = {}

    for rec in records:
        # Live nyct_ene.json uses "equipment"; fallback to "equipmentno" defensively
        code = (rec.get("equipment") or rec.get("equipmentno") or "").strip()
        if not code:
            continue
        is_upcoming = str(rec.get("isupcomingoutage") or "N").strip().upper() == "Y"
        since_iso = _parse_mta_datetime(rec.get("outagedate"))
        est_return_iso = _parse_mta_datetime(rec.get("estimatedreturntoservice"))
        reason = (rec.get("reason") or "").strip() or None
        ada = str(rec.get("ADA") or "").strip().upper() == "Y"

        if is_upcoming:
            if since_iso and (code not in upcoming_by_equip or since_iso < upcoming_by_equip[code]):
                upcoming_by_equip[code] = since_iso
        else:
            existing = active_by_equip.get(code)
            if existing is None or (
                since_iso and existing.get("outage_since") and since_iso < existing["outage_since"]
            ):
                active_by_equip[code] = {
                    "reason": reason,
                    "outage_since": since_iso,
                    "estimated_return": est_return_iso,
                    "ada": ada,
                }

    all_codes = set(active_by_equip.keys()) | set(upcoming_by_equip.keys())
    out: dict[str, LiveOutageOut] = {}
    for code in all_codes:
        act = active_by_equip.get(code)
        if act:
            out[code] = LiveOutageOut(
                is_out=True,
                reason=act["reason"],
                outage_since=act["outage_since"],
                estimated_return=act["estimated_return"],
                upcoming_outage_since=upcoming_by_equip.get(code),
                ada=act["ada"],
            )
        else:
            out[code] = LiveOutageOut(
                is_out=False,
                upcoming_outage_since=upcoming_by_equip.get(code),
            )
    return out


class MtaOutageService:
    def __init__(self) -> None:
        self._cached_at: float = 0.0
        self._cache: dict[str, LiveOutageOut] = {}

    def get_outages_map(self, force_refresh: bool = False) -> dict[str, LiveOutageOut]:
        now = time.monotonic()
        if not force_refresh and self._cache and (now - self._cached_at) < CACHE_TTL_SEC:
            return self._cache

        feed_url = (get_settings().mta_outage_feed_url or "").strip()
        records: list[dict[str, Any]] | None = None

        if feed_url and feed_url.lower() != "fixture":
            try:
                with httpx.Client(timeout=8.0) as client:
                    resp = client.get(feed_url)
                    resp.raise_for_status()
                    payload = resp.json()
                    if isinstance(payload, list):
                        records = payload
            except Exception as exc:
                logger.warning("Live MTA outage feed unreachable (%s); falling back to fixture", exc)

        if records is None:
            if FIXTURE_PATH.exists():
                records = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
            else:
                records = []

        self._cache = parse_mta_ene_payload(records)
        self._cached_at = now
        return self._cache

    def lookup_equipment(self, external_key: str, outage_map: dict[str, LiveOutageOut] | None = None) -> LiveOutageOut:
        omap = outage_map if outage_map is not None else self.get_outages_map()
        code = external_key.removeprefix("equip:")
        return omap.get(code, LiveOutageOut(is_out=False))


_mta_service = MtaOutageService()


def get_mta_outage_service() -> MtaOutageService:
    return _mta_service

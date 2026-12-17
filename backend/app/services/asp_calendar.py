"""NYC DOT Alternate Side Parking Suspension Calendar (.ics + optional 311 live override) & Window Clock."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.config import get_settings

logger = logging.getLogger("streetlight.asp_calendar")

NYC_TZ = ZoneInfo("America/New_York")
DATA_DIR = Path(__file__).resolve().parents[1] / "data"
LIVE_311_TTL_SEC = 600.0

HOLIDAY_ES_MAP: dict[str, str] = {
    "New Year's Day": "Año Nuevo",
    "Martin Luther King Jr.'s Birthday": "Natalicio de Martin Luther King Jr.",
    "Lincoln's Birthday": "Natalicio de Lincoln",
    "Washington's Birthday (Presidents Day)": "Día de los Presidentes",
    "Presidents' Day": "Día de los Presidentes",
    "Lunar New Year": "Año Nuevo Lunar",
    "Lunar New Year's Eve": "Víspera del Año Nuevo Lunar",
    "Ash Wednesday": "Miércoles de Ceniza",
    "Losar": "Losar (Año Nuevo Tibetano)",
    "Purim": "Purim",
    "Eid al-Fitr": "Eid al-Fitr",
    "Eid al-Adha": "Eid al-Adha",
    "Passover": "Pésaj",
    "Holy Thursday": "Jueves Santo",
    "Good Friday": "Viernes Santo",
    "Orthodox Holy Thursday": "Jueves Santo Ortodoxo",
    "Orthodox Good Friday": "Viernes Santo Ortodoxo",
    "Solemnity of the Ascension": "Solemnidad de la Ascensión",
    "Memorial Day": "Día de los Caídos",
    "Shavuot": "Shavuot",
    "Juneteenth": "Juneteenth",
    "Independence Day": "Día de la Independencia",
    "Tisha B'Av": "Tishá BeAv",
    "Feast of the Assumption": "Asunción de María",
    "Labor Day": "Día del Trabajo",
    "Rosh Hashanah": "Rosh Hashaná",
    "Yom Kippur": "Yom Kipur",
    "Sukkot": "Sucot",
    "Succoth": "Sucot",
    "Shemini Atzeret": "Sheminí Atzeret",
    "Simchas Torah": "Simjat Torá",
    "Columbus Day": "Día de la Raza / Pueblos Indígenas",
    "Italian Heritage / Indigenous Peoples' Day": "Día de la Herencia Italiana / Pueblos Indígenas",
    "Diwali": "Diwali",
    "All Saints' Day": "Día de Todos los Santos",
    "Election Day": "Día de las Elecciones",
    "Veterans Day": "Día de los Veteranos",
    "Thanksgiving Day": "Día de Acción de Gracias",
    "Immaculate Conception": "Inmaculada Concepción",
    "Christmas Day": "Navidad",
}

_SUSPENDED_FOR_RE = re.compile(r"suspended\s+for\s+([^.]+)", re.IGNORECASE)


@dataclass(frozen=True)
class AspSuspensionEvent:
    event_date: date
    reason_en: str
    reason_es: str
    meters_in_effect: bool
    is_major_legal_holiday: bool
    source: str  # 'dot_ics' | 'nyc_311_live' | 'sunday_rule'


def _translate_holiday_es(reason_en: str) -> str:
    clean = reason_en.strip().replace("\u2019", "'")
    if clean in HOLIDAY_ES_MAP:
        return HOLIDAY_ES_MAP[clean]
    for en_key, es_val in HOLIDAY_ES_MAP.items():
        if en_key.lower() in clean.lower():
            return es_val
    return clean


def _parse_ics_file(path: Path) -> dict[date, AspSuspensionEvent]:
    """Parse an official NYC DOT ASP .ics file into per-date suspension records."""
    raw_bytes = path.read_bytes()
    # Outlook-generated DOT .ics files may contain CP1252 smart apostrophes (0x92)
    try:
        raw_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        raw_text = raw_bytes.decode("cp1252", errors="replace")

    unfolded = (
        raw_text.replace("\r\n ", "")
        .replace("\r\n\t", "")
        .replace("\n ", "")
        .replace("\n\t", "")
    )
    events: dict[date, AspSuspensionEvent] = {}

    for block in unfolded.split("BEGIN:VEVENT")[1:]:
        body = block.split("END:VEVENT")[0]
        dtstart: date | None = None
        dtend: date | None = None
        description = ""
        summary = ""
        for line in body.splitlines():
            if line.startswith("DTSTART"):
                val = line.split(":", 1)[-1].strip()[:8]
                if len(val) == 8 and val.isdigit():
                    dtstart = date(int(val[0:4]), int(val[4:6]), int(val[6:8]))
            elif line.startswith("DTEND"):
                val = line.split(":", 1)[-1].strip()[:8]
                if len(val) == 8 and val.isdigit():
                    dtend = date(int(val[0:4]), int(val[4:6]), int(val[6:8]))
            elif line.startswith("DESCRIPTION"):
                description = line.split(":", 1)[-1].replace("\\,", ",").replace("\\n", " ").strip()
            elif line.startswith("SUMMARY"):
                summary = line.split(":", 1)[-1].replace("\\,", ",").strip()

        if dtstart is None:
            continue
        if dtend is None or dtend <= dtstart:
            dtend = dtstart + timedelta(days=1)

        m = _SUSPENDED_FOR_RE.search(description)
        reason_en = (
            m.group(1).strip().replace("\u2019", "'")
            if m
            else (summary or "Alternate Side Parking Suspended")
        )
        desc_lower = description.lower()
        meters_suspended = "meters will not be in effect" in desc_lower or "meters are suspended" in desc_lower
        meters_in_effect = not meters_suspended
        is_major = meters_suspended

        cur_day = dtstart
        while cur_day < dtend:
            events[cur_day] = AspSuspensionEvent(
                event_date=cur_day,
                reason_en=reason_en,
                reason_es=_translate_holiday_es(reason_en),
                meters_in_effect=meters_in_effect,
                is_major_legal_holiday=is_major,
                source="dot_ics",
            )
            cur_day += timedelta(days=1)

    return events


class AspCalendarService:
    def __init__(self, data_dir: Path = DATA_DIR) -> None:
        self._data_dir = data_dir
        self._lock = Lock()
        self._static_events: dict[date, AspSuspensionEvent] = {}
        self._loaded = False
        self._live_311_checked_at: float = 0.0
        self._live_311_overrides: dict[date, AspSuspensionEvent] = {}

    def _ensure_loaded(self) -> None:
        with self._lock:
            if self._loaded:
                return
            if self._data_dir.exists():
                for ics_path in sorted(self._data_dir.glob("asp-calendar-*.ics")):
                    try:
                        self._static_events.update(_parse_ics_file(ics_path))
                    except Exception as exc:
                        logger.warning("Failed to parse DOT ASP calendar %s: %s", ics_path.name, exc)
            self._loaded = True

    def _refresh_live_311_if_configured(self) -> None:
        api_key = (get_settings().nyc311_api_key or "").strip()
        if not api_key:
            return
        with self._lock:
            now_m = time.monotonic()
            if (now_m - self._live_311_checked_at) < LIVE_311_TTL_SEC:
                return
            self._live_311_checked_at = now_m
        try:
            today_nyc = datetime.now(NYC_TZ).date()
            from_s = today_nyc.strftime("%Y-%m-%d")
            to_s = (today_nyc + timedelta(days=14)).strftime("%Y-%m-%d")
            with httpx.Client(timeout=6.0) as client:
                resp = client.get(
                    "https://api.nyc.gov/public/api/GetCalendar",
                    params={"fromdate": from_s, "todate": to_s},
                    headers={"Ocp-Apim-Subscription-Key": api_key},
                )
                resp.raise_for_status()
                payload = resp.json()
            days = payload.get("days") if isinstance(payload, dict) else []
            overrides: dict[date, AspSuspensionEvent] = {}
            for day_obj in days or []:
                tid = str(day_obj.get("today_id") or "")
                if len(tid) != 8 or not tid.isdigit():
                    continue
                d = date(int(tid[0:4]), int(tid[4:6]), int(tid[6:8]))
                for item in day_obj.get("items") or []:
                    if item.get("type") == "Alternate Side Parking":
                        st = str(item.get("status") or "").upper()
                        if st == "SUSPENDED":
                            exc_name = str(item.get("exceptionName") or item.get("details") or "Emergency Suspension").strip()
                            details_l = str(item.get("details") or "").lower()
                            meters_off = "meters are suspended" in details_l or "meters are not in effect" in details_l
                            overrides[d] = AspSuspensionEvent(
                                event_date=d,
                                reason_en=exc_name,
                                reason_es=_translate_holiday_es(exc_name),
                                meters_in_effect=not meters_off,
                                is_major_legal_holiday=meters_off,
                                source="nyc_311_live",
                            )
            with self._lock:
                self._live_311_overrides = overrides
        except Exception as exc:
            logger.warning("NYC 311 live ASP calendar unreachable (%s); using bundled DOT .ics", exc)

    def get_day_status(self, target_date: date) -> dict[str, Any]:
        self._ensure_loaded()
        self._refresh_live_311_if_configured()

        override = self._live_311_overrides.get(target_date)
        if override:
            return {
                "date": target_date.isoformat(),
                "status": "SUSPENDED",
                "reason_en": override.reason_en,
                "reason_es": override.reason_es,
                "meters_in_effect": override.meters_in_effect,
                "is_major_legal_holiday": override.is_major_legal_holiday,
                "source": override.source,
            }

        static_ev = self._static_events.get(target_date)
        if static_ev:
            return {
                "date": target_date.isoformat(),
                "status": "SUSPENDED",
                "reason_en": static_ev.reason_en,
                "reason_es": static_ev.reason_es,
                "meters_in_effect": static_ev.meters_in_effect,
                "is_major_legal_holiday": static_ev.is_major_legal_holiday,
                "source": static_ev.source,
            }

        if target_date.weekday() == 6:  # Sunday
            return {
                "date": target_date.isoformat(),
                "status": "NOT_IN_EFFECT",
                "reason_en": "Sunday — Alternate Side Parking & meters not in effect",
                "reason_es": "Domingo — Sin limpieza de calles ni parquímetros",
                "meters_in_effect": False,
                "is_major_legal_holiday": False,
                "source": "sunday_rule",
            }

        return {
            "date": target_date.isoformat(),
            "status": "IN_EFFECT",
            "reason_en": None,
            "reason_es": None,
            "meters_in_effect": True,
            "is_major_legal_holiday": False,
            "source": "dot_ics",
        }

    def get_calendar_range(self, start_date: date, days: int = 14) -> list[dict[str, Any]]:
        clamped = max(1, min(90, int(days)))
        return [self.get_day_status(start_date + timedelta(days=i)) for i in range(clamped)]


def _matching_today_windows(schedules: list[dict[str, Any]], weekday: int) -> list[dict[str, Any]]:
    matched = []
    for s in schedules or []:
        dnums = s.get("day_numbers") or []
        if weekday in dnums:
            matched.append(s)
    return matched


def evaluate_asp_time_fence(
    schedules: list[dict[str, Any]],
    captured_at_utc: datetime,
    mode: str,
    calendar_service: AspCalendarService | None = None,
) -> tuple[bool, str | None, dict[str, Any] | None]:
    """Validate whether an asp_blockface capture falls inside its legal ASP sighting or audit window."""
    cal = calendar_service or get_asp_calendar_service()
    nyc_dt = captured_at_utc.astimezone(NYC_TZ)
    day_status = cal.get_day_status(nyc_dt.date())
    if day_status["status"] != "IN_EFFECT":
        return False, "asp_suspended_holiday", None

    now_min = nyc_dt.hour * 60 + nyc_dt.minute
    todays = _matching_today_windows(schedules, nyc_dt.weekday())
    if not todays:
        return (
            False,
            "outside_asp_sighting_window" if mode == "broom_sighting" else "outside_asp_audit_window",
            None,
        )

    for win in todays:
        smin = int(win["start_min"])
        emin = int(win["end_min"])
        if mode == "broom_sighting":
            if (smin - 15) <= now_min <= (emin + 15):
                return True, None, win
        elif mode == "curb_audit":
            if (emin - 10) <= now_min <= (emin + 120):
                return True, None, win

    return (
        False,
        "outside_asp_sighting_window" if mode == "broom_sighting" else "outside_asp_audit_window",
        None,
    )


def compute_blockface_phase(
    schedules: list[dict[str, Any]],
    now_utc: datetime,
    calendar_service: AspCalendarService | None = None,
    broom_passed_here: bool = False,
) -> tuple[str, dict[str, Any], dict[str, Any] | None]:
    """Compute unified ASP blockface phase: suspended | dormant | window_active | broom_passed_hold | post_window_audit."""
    cal = calendar_service or get_asp_calendar_service()
    nyc_dt = now_utc.astimezone(NYC_TZ)
    day_status = cal.get_day_status(nyc_dt.date())
    if day_status["status"] != "IN_EFFECT":
        return "suspended", day_status, None

    now_min = nyc_dt.hour * 60 + nyc_dt.minute
    todays = _matching_today_windows(schedules, nyc_dt.weekday())
    for win in todays:
        smin = int(win["start_min"])
        emin = int(win["end_min"])
        if smin <= now_min <= emin:
            if broom_passed_here:
                return "broom_passed_hold", day_status, win
            return "window_active", day_status, win
        if emin < now_min <= (emin + 120):
            return "post_window_audit", day_status, win

    return "dormant", day_status, todays[0] if todays else None


_asp_calendar_service = AspCalendarService()


def get_asp_calendar_service() -> AspCalendarService:
    return _asp_calendar_service

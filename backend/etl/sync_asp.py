"""Idempotent NYC Open Data (data.cityofnewyork.us) ETL for Streetlight.nyc App 02 — Curb & ASP.

Reuses sync_socrata's Socrata paginator, AssetRow, borough normalizer & PostGIS upsert helper.

Syncs and joins:
  1. nfid-uabd — DOT Parking Regulation Locations and Signs (Current broom/ASP signs, EPSG:2263 -> 4326)
  2. inkn-q76z — OTI NYC Street Centerline (CSCL physicalid, trafdir, MultiLineString blockface geometry)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

import psycopg

from etl.sync_socrata import (
    AssetRow,
    clean_str,
    fetch_socrata_dataset,
    haversine_m,
    normalize_borough,
    parse_int,
    upsert_assets,
)

logger = logging.getLogger("streetlight.etl.asp")

NYC_SOCRATA_PORTAL = "data.cityofnewyork.us"
UID_PARKING_SIGNS = "nfid-uabd"
UID_CSCL = "inkn-q76z"

FIXTURE_DEFAULT = Path(__file__).resolve().parent / "fixtures" / "asp_sample.json"

BOROUGH_CODE_MAP: dict[str, str] = {
    "1": "M",
    "2": "Bx",
    "3": "Bk",
    "4": "Q",
    "5": "SI",
}

BOROUGH_TO_DOT_NAME: dict[str, str] = {
    "M": "Manhattan",
    "Bx": "Bronx",
    "Bk": "Brooklyn",
    "Q": "Queens",
    "SI": "Staten Island",
}

BOROUGH_TO_CSCL_CODE: dict[str, str] = {
    "M": "1",
    "Bx": "2",
    "Bk": "3",
    "Q": "4",
    "SI": "5",
}

STREET_ABBREV: dict[str, str] = {
    "STREET": "ST",
    "AVENUE": "AVE",
    "BOULEVARD": "BLVD",
    "ROAD": "RD",
    "PLACE": "PL",
    "DRIVE": "DR",
    "COURT": "CT",
    "LANE": "LN",
    "PARKWAY": "PKWY",
    "TERRACE": "TER",
    "SQUARE": "SQ",
    "NORTH": "N",
    "SOUTH": "S",
    "EAST": "E",
    "WEST": "W",
}

DAY_TOKENS: list[tuple[str, int, str]] = [
    ("MONDAY", 0, "MON"),
    ("MON", 0, "MON"),
    ("TUESDAY", 1, "TUE"),
    ("TUES", 1, "TUE"),
    ("TUE", 1, "TUE"),
    ("WEDNESDAY", 2, "WED"),
    ("WEDS", 2, "WED"),
    ("WED", 2, "WED"),
    ("THURSDAY", 3, "THU"),
    ("THURS", 3, "THU"),
    ("THUR", 3, "THU"),
    ("THU", 3, "THU"),
    ("FRIDAY", 4, "FRI"),
    ("FRI", 4, "FRI"),
    ("SATURDAY", 5, "SAT"),
    ("SAT", 5, "SAT"),
    ("SUNDAY", 6, "SUN"),
    ("SUN", 6, "SUN"),
]

DAY_NAMES = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
DAY_SHORT_BADGE = {0: "M", 1: "TU", 2: "W", 3: "TH", 4: "F", 5: "SA", 6: "SU"}

_TIME_RANGE_RE = re.compile(
    r"(\d{1,2})(?::(\d{2}))?\s*(AM|PM)?\s*[-–TO]+\s*(\d{1,2})(?::(\d{2}))?\s*(AM|PM)",
    re.IGNORECASE,
)
_DAY_RANGE_RE = re.compile(
    r"\b(MON(?:DAY)?|TUE(?:S(?:DAY)?)?|WED(?:S|NESDAY)?|THU(?:R(?:S(?:DAY)?)?)?|FRI(?:DAY)?|SAT(?:URDAY)?|SUN(?:DAY)?)"
    r"\s*(?:-|THRU|THROUGH|TO)\s*"
    r"(MON(?:DAY)?|TUE(?:S(?:DAY)?)?|WED(?:S|NESDAY)?|THU(?:R(?:S(?:DAY)?)?)?|FRI(?:DAY)?|SAT(?:URDAY)?|SUN(?:DAY)?)\b",
    re.IGNORECASE,
)
_EXCEPT_SUN_RE = re.compile(r"\bEX(?:C(?:EPT)?)?\.?\s+SUN(?:DAY)?\b", re.IGNORECASE)


def normalize_street_name(raw: Any) -> str:
    s = clean_str(raw)
    if not s:
        return ""
    tokens = re.sub(r"[^A-Z0-9\s]", " ", s.upper()).split()
    out = [STREET_ABBREV.get(t, t) for t in tokens]
    return " ".join(out)


def _collapse_spaces(raw: Any) -> str:
    s = clean_str(raw)
    if not s:
        return ""
    return " ".join(s.split())


def _day_token_to_idx(tok: str) -> int | None:
    u = tok.upper()
    for name, idx, _ in DAY_TOKENS:
        if u == name:
            return idx
    return None


def _to_minutes_24h(hour: int, minute: int, meridiem: str) -> int:
    m = meridiem.upper()
    h = hour % 12
    if m == "PM":
        h += 12
    return h * 60 + minute


def format_day_badge(day_numbers: list[int]) -> str:
    uniq = sorted({d for d in day_numbers if 0 <= d <= 6})
    if not uniq:
        return "ASP"
    if uniq == [0, 1, 2, 3, 4, 5]:
        return "M–SA"
    if uniq == [0, 1, 2, 3, 4]:
        return "M–F"
    if len(uniq) == 1:
        return DAY_NAMES[uniq[0]]
    return "·".join(DAY_SHORT_BADGE[d] for d in uniq)


def parse_asp_sign_description(desc: str | None) -> dict[str, Any] | None:
    """Parse NYC DOT sanitation broom sign text into structured day/time schedules."""
    if not desc:
        return None
    upper = desc.upper()
    if "BROOM" not in upper and "STREET CLEANING" not in upper and "SANITATION" not in upper:
        return None

    # Strip parenthetical notes like "(SANITATION BROOM SYMBOL)" or "(SUPERSEDES ...)" for schedule extraction
    cleaned = re.sub(r"\([^)]*\)", " ", upper)
    cleaned = re.sub(r"\bNOON\b", "12PM", cleaned)
    cleaned = re.sub(r"\bMIDNIGHT\b", "12AM", cleaned)

    arrow_symbol = "<->"
    if "<->" in upper:
        arrow_symbol = "<->"
    elif "-->" in upper:
        arrow_symbol = "-->"
    elif "<--" in upper:
        arrow_symbol = "<--"

    time_match = _TIME_RANGE_RE.search(cleaned)
    if not time_match:
        return None

    h1 = int(time_match.group(1))
    m1 = int(time_match.group(2) or 0)
    mer1 = time_match.group(3)
    h2 = int(time_match.group(4))
    m2 = int(time_match.group(5) or 0)
    mer2 = time_match.group(6).upper()

    if not mer1:
        # Infer start meridiem: e.g. 9-11AM -> AM; 11:30-1PM or 11:30-12:30PM -> AM
        if mer2 == "PM" and h1 < 12 and (h1 > h2 or h2 == 12):
            mer1 = "AM"
        else:
            mer1 = mer2
    else:
        mer1 = mer1.upper()

    start_min = _to_minutes_24h(h1, m1, mer1)
    end_min = _to_minutes_24h(h2, m2, mer2)
    if end_min == start_min:
        return None
    if end_min < start_min:
        # Overnight street cleaning (e.g. 11PM-2AM) wraps past midnight
        end_min += 24 * 60

    day_nums: set[int] = set()
    if _EXCEPT_SUN_RE.search(cleaned):
        day_nums.update([0, 1, 2, 3, 4, 5])
        cleaned_days = _EXCEPT_SUN_RE.sub(" ", cleaned)
    else:
        cleaned_days = cleaned
        range_match = _DAY_RANGE_RE.search(cleaned_days)
        if range_match:
            d1 = _day_token_to_idx(range_match.group(1))
            d2 = _day_token_to_idx(range_match.group(2))
            if d1 is not None and d2 is not None:
                if d1 <= d2:
                    day_nums.update(range(d1, d2 + 1))
                else:
                    day_nums.update(list(range(d1, 7)) + list(range(0, d2 + 1)))

        # Pick up explicit named days (e.g. MONDAY THURSDAY, TUESDAY FRIDAY)
        for tok in re.findall(r"\b[A-Z]+\b", cleaned_days):
            idx = _day_token_to_idx(tok)
            if idx is not None:
                day_nums.add(idx)

    if not day_nums:
        # Default Mon-Sat if no explicit days listed on a broom sign
        day_nums.update([0, 1, 2, 3, 4, 5])

    sorted_days = sorted(day_nums)
    end_disp = end_min % (24 * 60)
    return {
        "days": [DAY_NAMES[d] for d in sorted_days],
        "day_numbers": sorted_days,
        "day_badge": format_day_badge(sorted_days),
        "start_time": f"{start_min // 60:02d}:{start_min % 60:02d}",
        "end_time": f"{end_disp // 60:02d}:{end_disp % 60:02d}",
        "start_min": start_min,
        "end_min": end_min,
        "arrow_symbol": arrow_symbol,
        "is_broom_sign": True,
    }


def _project_epsg2263_batch(
    coords_xy: list[tuple[float, float]],
    database_url: str | None = None,
) -> list[tuple[float, float]]:
    """Transform NY State Plane Long Island feet (EPSG:2263) -> WGS84 (lon, lat) via PostGIS ST_Transform."""
    if not coords_xy:
        return []
    if not database_url:
        raise ValueError("database_url is required for PostGIS EPSG:2263 -> EPSG:4326 coordinate projection")

    xs = [float(x) for x, _ in coords_xy]
    ys = [float(y) for _, y in coords_xy]
    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT ST_X(g) AS lon, ST_Y(g) AS lat
                FROM unnest(%(xs)s::double precision[], %(ys)s::double precision[])
                     WITH ORDINALITY AS t(x, y, ord)
                CROSS JOIN LATERAL (
                  SELECT ST_Transform(ST_SetSRID(ST_MakePoint(t.x, t.y), 2263), 4326) AS g
                ) p
                ORDER BY t.ord ASC
                """,
                {"xs": xs, "ys": ys},
            )
            return [(float(r[0]), float(r[1])) for r in cur.fetchall()]


def _extract_multiline_geometry(
    the_geom: dict[str, Any],
) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float], list[list[tuple[float, float]]]] | None:
    """Return (midpoint, start_point, end_point, polylines) from GeoJSON MultiLineString or LineString."""
    gtype = the_geom.get("type")
    coords = the_geom.get("coordinates")
    if not isinstance(coords, list) or not coords:
        return None

    polylines: list[list[tuple[float, float]]] = []
    pts: list[tuple[float, float]] = []
    if gtype == "MultiLineString":
        for line in coords:
            if isinstance(line, list):
                seg_pts: list[tuple[float, float]] = []
                for pt in line:
                    if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                        xy = (float(pt[0]), float(pt[1]))
                        seg_pts.append(xy)
                        pts.append(xy)
                if len(seg_pts) >= 2:
                    polylines.append(seg_pts)
    elif gtype == "LineString":
        seg_pts = []
        for pt in coords:
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                xy = (float(pt[0]), float(pt[1]))
                seg_pts.append(xy)
                pts.append(xy)
        if len(seg_pts) >= 2:
            polylines.append(seg_pts)
    if len(pts) < 2 or not polylines:
        return None

    start_pt = pts[0]
    end_pt = pts[-1]
    mid_lon = sum(p[0] for p in pts) / len(pts)
    mid_lat = sum(p[1] for p in pts) / len(pts)
    return (mid_lon, mid_lat), start_pt, end_pt, polylines


def _point_to_segment_m(lon: float, lat: float, a: tuple[float, float], b: tuple[float, float]) -> float:
    """Approximate planar distance in meters from point (lon, lat) to segment a->b at NYC latitude."""
    cos_lat = math.cos(math.radians(40.7128))
    mx = (lon - a[0]) * 111_320.0 * cos_lat
    my = (lat - a[1]) * 110_540.0
    vx = (b[0] - a[0]) * 111_320.0 * cos_lat
    vy = (b[1] - a[1]) * 110_540.0
    vlen2 = vx * vx + vy * vy
    if vlen2 <= 1e-6:
        return math.hypot(mx, my)
    t = max(0.0, min(1.0, (mx * vx + my * vy) / vlen2))
    px = t * vx
    py = t * vy
    return math.hypot(mx - px, my - py)


def _point_to_polylines_m(lon: float, lat: float, polylines: list[list[tuple[float, float]]]) -> float:
    """Minimum distance in meters from point (lon, lat) to all vertex segments in a MultiLineString."""
    best = float("inf")
    for line in polylines:
        for i in range(len(line) - 1):
            d = _point_to_segment_m(lon, lat, line[i], line[i + 1])
            if d < best:
                best = d
    return best


def normalize_asp_datasets(
    raw_datasets: dict[str, list[dict[str, Any]]],
    database_url: str,
) -> list[AssetRow]:
    """Normalize DOT Parking Signs (nfid-uabd) + CSCL (inkn-q76z) into asp_sign_pole & asp_blockface rows."""
    signs_raw = raw_datasets.get(UID_PARKING_SIGNS, [])
    cscl_raw = raw_datasets.get(UID_CSCL, [])

    # 1. Index CSCL segments by (borough, normalized_street) and borough grid
    cscl_by_pid: dict[int, dict[str, Any]] = {}
    cscl_by_street: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    cscl_by_boro: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for row in cscl_raw:
        pid = parse_int(row.get("physicalid") or row.get("physical_id"))
        the_geom = row.get("the_geom")
        if pid is None or not isinstance(the_geom, dict):
            continue
        extracted = _extract_multiline_geometry(the_geom)
        if extracted is None:
            continue
        mid_pt, start_pt, end_pt, polylines = extracted

        bcode = clean_str(row.get("boroughcode"))
        if bcode and bcode in BOROUGH_CODE_MAP:
            boro = BOROUGH_CODE_MAP[bcode]
        elif clean_str(row.get("borough")):
            try:
                boro = normalize_borough(row.get("borough"))
            except ValueError:
                logger.warning("Skipping CSCL row %s with unrecognized borough %r", pid, row.get("borough"))
                continue
        else:
            continue

        norm_st = normalize_street_name(row.get("full_street_name") or row.get("stname_label"))
        trafdir = (clean_str(row.get("trafdir")) or "TW").upper()
        geom_norm = (
            the_geom
            if the_geom.get("type") == "MultiLineString"
            else {"type": "MultiLineString", "coordinates": [the_geom.get("coordinates", [])]}
        )
        seg = {
            "physical_id": pid,
            "borough": boro,
            "street_norm": norm_st,
            "street_label": _collapse_spaces(row.get("stname_label") or row.get("full_street_name") or norm_st),
            "trafdir": trafdir,
            "mid_pt": mid_pt,
            "start_pt": start_pt,
            "end_pt": end_pt,
            "polylines": polylines,
            "segment_geojson": geom_norm,
        }
        cscl_by_pid[pid] = seg
        if norm_st:
            cscl_by_street[(boro, norm_st)].append(seg)
        cscl_by_boro[boro].append(seg)

    # 2. Filter Current ASP broom signs with valid EPSG:2263 coordinates and project in one PostGIS batch
    valid_signs: list[tuple[dict[str, Any], dict[str, Any], float, float]] = []
    for row in signs_raw:
        rec_type = (clean_str(row.get("record_type")) or "Current").lower()
        if rec_type != "current":
            continue
        parsed = parse_asp_sign_description(clean_str(row.get("sign_description")))
        if parsed is None:
            continue
        sx_s = clean_str(row.get("sign_x_coord"))
        sy_s = clean_str(row.get("sign_y_coord"))
        if sx_s is None or sy_s is None:
            continue
        try:
            sx, sy = float(sx_s), float(sy_s)
        except ValueError:
            continue
        # Basic NYC State Plane feet bounding check (EPSG:2263)
        if not (900_000.0 <= sx <= 1_080_000.0 and 115_000.0 <= sy <= 280_000.0):
            continue
        valid_signs.append((row, parsed, sx, sy))

    projected = _project_epsg2263_batch(
        [(sx, sy) for _, _, sx, sy in valid_signs],
        database_url=database_url,
    )

    deduped_assets: dict[tuple[str, str], AssetRow] = {}
    blockface_groups: dict[str, dict[str, Any]] = {}

    for (row, parsed, _sx, _sy), (lon, lat) in zip(valid_signs, projected, strict=True):
        if not (-74.35 <= lon <= -73.65 and 40.45 <= lat <= 40.95):
            continue

        try:
            boro = normalize_borough(row.get("borough"))
        except ValueError:
            logger.warning("Skipping ASP sign row %r with unrecognized borough %r", row.get("order_number"), row.get("borough"))
            continue

        on_street = _collapse_spaces(row.get("on_street"))
        from_street = _collapse_spaces(row.get("from_street"))
        to_street = _collapse_spaces(row.get("to_street"))
        side = (clean_str(row.get("side_of_street")) or "U").upper()[:1]
        order_num = _collapse_spaces(row.get("order_number")) or "UNKNOWN"
        sign_code = _collapse_spaces(row.get("sign_code")) or "ASP"
        dist_int = _collapse_spaces(row.get("distance_from_intersection")) or "0"
        arrow_dir = _collapse_spaces(row.get("arrow_direction")) or None
        sign_desc = _collapse_spaces(row.get("sign_description"))
        completed_date = clean_str(row.get("order_completed_on_date"))

        # Match sign to nearest CSCL polyline segment on the same street (or spatial fallback within 60m)
        norm_on = normalize_street_name(on_street)
        matched_seg: dict[str, Any] | None = None
        best_dist = 140.0
        for cand in cscl_by_street.get((boro, norm_on), []):
            d = _point_to_polylines_m(lon, lat, cand["polylines"])
            if d < best_dist:
                best_dist = d
                matched_seg = cand
        if matched_seg is None:
            best_fallback = 60.0
            for cand in cscl_by_boro.get(boro, []):
                if abs(cand["mid_pt"][0] - lon) > 0.003 or abs(cand["mid_pt"][1] - lat) > 0.003:
                    continue
                d = _point_to_polylines_m(lon, lat, cand["polylines"])
                if d < best_fallback:
                    best_fallback = d
                    matched_seg = cand

        cscl_pid = matched_seg["physical_id"] if matched_seg else None
        if cscl_pid is not None:
            blockface_key = f"blockface:{cscl_pid}:{side}"
        else:
            bf_hash = hashlib.sha256(
                f"{boro}|{norm_on}|{from_street}|{to_street}|{side}".encode("utf-8")
            ).hexdigest()[:12]
            blockface_key = f"blockface:u:{bf_hash}:{side}"

        sign_sig = hashlib.sha256(
            f"{order_num}|{sign_code}|{dist_int}|{side}|{lon:.5f}|{lat:.5f}".encode("utf-8")
        ).hexdigest()[:10]
        pole_key = f"sign:{order_num}:{sign_code}:{dist_int}:{side}:{sign_sig}"

        display_title = f"{on_street} ({side}) · {from_street}–{to_street}" if (from_street and to_street) else f"{on_street} ({side})"

        pole_meta = {
            "stop_name": display_title,
            "on_street": on_street,
            "from_street": from_street,
            "to_street": to_street,
            "corridor_street": norm_on,
            "side_of_street": side,
            "order_number": order_num,
            "sign_code": sign_code,
            "sign_description": sign_desc,
            "distance_from_intersection": dist_int,
            "arrow_direction": arrow_dir,
            "order_completed_on_date": completed_date,
            "parsed_schedule": parsed,
            "day_badge": parsed["day_badge"],
            "blockface_external_key": blockface_key,
            "cscl_physical_id": cscl_pid,
            "trafdir": matched_seg["trafdir"] if matched_seg else "TW",
        }
        deduped_assets[(UID_PARKING_SIGNS, pole_key)] = AssetRow(
            kind="asp_sign_pole",
            socrata_portal=NYC_SOCRATA_PORTAL,
            socrata_uid=UID_PARKING_SIGNS,
            external_key=pole_key,
            complex_id=None,
            station_id=None,
            gtfs_stop_id=None,
            structure_type="Curb",
            borough=boro,
            lon=lon,
            lat=lat,
            cscl_physical_id=cscl_pid,
            segment_geojson=None,
            official_meta=pole_meta,
        )

        # Accumulate into parent asp_blockface
        grp = blockface_groups.get(blockface_key)
        if grp is None:
            bf_lon, bf_lat = matched_seg["mid_pt"] if matched_seg else (lon, lat)
            grp = {
                "external_key": blockface_key,
                "borough": boro,
                "on_street": on_street,
                "from_street": from_street,
                "to_street": to_street,
                "corridor_street": norm_on,
                "side_of_street": side,
                "cscl_physical_id": cscl_pid,
                "trafdir": matched_seg["trafdir"] if matched_seg else "TW",
                "lon": bf_lon,
                "lat": bf_lat,
                "start_coord": list(matched_seg["start_pt"]) if matched_seg else [lon, lat],
                "end_coord": list(matched_seg["end_pt"]) if matched_seg else [lon, lat],
                "segment_geojson": matched_seg["segment_geojson"] if matched_seg else None,
                "schedules": [],
                "schedule_keys": set(),
                "pole_external_keys": set(),
                "order_numbers": set(),
                "sign_descriptions": [],
            }
            blockface_groups[blockface_key] = grp

        sched_sig = (tuple(parsed["day_numbers"]), parsed["start_min"], parsed["end_min"])
        if sched_sig not in grp["schedule_keys"]:
            grp["schedule_keys"].add(sched_sig)
            grp["schedules"].append(parsed)
        grp["pole_external_keys"].add(pole_key)
        grp["order_numbers"].add(order_num)
        if sign_desc not in grp["sign_descriptions"]:
            grp["sign_descriptions"].append(sign_desc)

    for bf_key, grp in blockface_groups.items():
        all_days = sorted({d for s in grp["schedules"] for d in s["day_numbers"]})
        day_badge = format_day_badge(all_days)
        on_s = grp["on_street"]
        from_s = grp["from_street"]
        to_s = grp["to_street"]
        side = grp["side_of_street"]
        title = f"{on_s} ({side} Curb) · {from_s}–{to_s}" if (from_s and to_s) else f"{on_s} ({side} Curb)"

        bf_meta = {
            "stop_name": title,
            "on_street": on_s,
            "from_street": from_s,
            "to_street": to_s,
            "corridor_street": grp["corridor_street"],
            "side_of_street": side,
            "trafdir": grp["trafdir"],
            "cscl_physical_id": grp["cscl_physical_id"],
            "start_coord": grp["start_coord"],
            "end_coord": grp["end_coord"],
            "schedules": grp["schedules"],
            "day_badge": day_badge,
            "pole_count": len(grp["pole_external_keys"]),
            "pole_external_keys": sorted(grp["pole_external_keys"]),
            "order_numbers": sorted(grp["order_numbers"]),
            "sign_descriptions": grp["sign_descriptions"][:6],
        }
        deduped_assets[(UID_CSCL, bf_key)] = AssetRow(
            kind="asp_blockface",
            socrata_portal=NYC_SOCRATA_PORTAL,
            socrata_uid=UID_CSCL,
            external_key=bf_key,
            complex_id=None,
            station_id=None,
            gtfs_stop_id=None,
            structure_type="Curb",
            borough=grp["borough"],
            lon=grp["lon"],
            lat=grp["lat"],
            cscl_physical_id=grp["cscl_physical_id"],
            segment_geojson=grp["segment_geojson"],
            official_meta=bf_meta,
        )

    return list(deduped_assets.values())


def run_asp_sync(
    database_url: str,
    use_fixture: bool = False,
    fixture_path: Path = FIXTURE_DEFAULT,
    borough: str | None = None,
    app_token: str | None = None,
) -> dict[str, int]:
    if use_fixture:
        raw_datasets = json.loads(fixture_path.read_text(encoding="utf-8"))
    else:
        sign_where = (
            "record_type='Current' AND sign_x_coord IS NOT NULL AND sign_y_coord IS NOT NULL "
            "AND (upper(sign_description) like '%BROOM%' OR upper(sign_description) like '%SANITATION%' "
            "OR upper(sign_description) like '%STREET CLEANING%')"
        )
        cscl_where: str | None = None
        if borough:
            norm_b = normalize_borough(borough)
            dot_name = BOROUGH_TO_DOT_NAME[norm_b]
            cscl_code = BOROUGH_TO_CSCL_CODE[norm_b]
            sign_where += f" AND borough='{dot_name}'"
            cscl_where = f"boroughcode='{cscl_code}'"

        raw_datasets = {
            UID_PARKING_SIGNS: fetch_socrata_dataset(
                UID_PARKING_SIGNS,
                app_token=app_token,
                portal=NYC_SOCRATA_PORTAL,
                where=sign_where,
            ),
            UID_CSCL: fetch_socrata_dataset(
                UID_CSCL,
                app_token=app_token,
                portal=NYC_SOCRATA_PORTAL,
                where=cscl_where,
                select="physicalid,boroughcode,trafdir,full_street_name,stname_label,the_geom",
            ),
        }

    assets = normalize_asp_datasets(raw_datasets, database_url=database_url)
    return upsert_assets(
        database_url,
        assets,
        kinds_filter=("asp_blockface", "asp_sign_pole"),
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(
        description="Sync NYC DOT ASP signs (nfid-uabd) and Street Centerline (inkn-q76z) into PostGIS."
    )
    parser.add_argument("--fixture", action="store_true", help="Load deterministic local ASP fixture JSON.")
    parser.add_argument("--fixture-path", type=Path, default=FIXTURE_DEFAULT)
    parser.add_argument(
        "--borough",
        default=None,
        help="Optional borough filter for fast local sync (Bk|M|Q|Bx|SI). Defaults to all 5 boroughs.",
    )
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL", "postgresql://streetlight:streetlight@localhost:5432/streetlight"),
    )
    args = parser.parse_args()

    counts = run_asp_sync(
        database_url=args.database_url,
        use_fixture=args.fixture,
        fixture_path=args.fixture_path,
        borough=args.borough,
        app_token=os.environ.get("SOCRATA_APP_TOKEN"),
    )
    print(json.dumps({"status": "ok", "asp_assets": counts}, indent=2))


if __name__ == "__main__":
    main()

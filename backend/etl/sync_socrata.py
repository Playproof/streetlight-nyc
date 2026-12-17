"""Idempotent NY State Open Data (Socrata / Tyler) ETL for Streetlight.nyc Milestone 1.

Syncs and normalizes:
  1. 5f5g-n3cz — MTA Subway Station Complexes (semicolon-delimited ID arrays)
  2. 39hk-dx4f — MTA Subway Stations -> per-platform edge barrier targets (:northbound, :southbound)
  3. i9wp-a4ja — MTA Subway Entrances & Exits -> deterministic street-level GPS breadcrumb anchors
  4. 94fv-bak7 — MTA Subway Elevators & Escalators -> equipment targets joined to complexes & stations
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import psycopg
from psycopg.types.json import Jsonb

logger = logging.getLogger("streetlight.etl")

SOCRATA_PORTAL = "data.ny.gov"
SOCRATA_PAGE_SIZE = 50000
UID_COMPLEXES = "5f5g-n3cz"
UID_STATIONS = "39hk-dx4f"
UID_ENTRANCES = "i9wp-a4ja"
UID_EQUIPMENT = "94fv-bak7"

FIXTURE_DEFAULT = Path(__file__).resolve().parent / "fixtures" / "socrata_sample.json"

BOROUGH_MAP: dict[str, str] = {
    "M": "M",
    "MN": "M",
    "MANHATTAN": "M",
    "BK": "Bk",
    "B": "Bk",
    "K": "Bk",
    "BROOKLYN": "Bk",
    "Q": "Q",
    "QN": "Q",
    "QUEENS": "Q",
    "BX": "Bx",
    "BRONX": "Bx",
    "THE BRONX": "Bx",
    "SI": "SI",
    "STATEN ISLAND": "SI",
}


def clean_str(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.lower() == "nan" or s.lower() == "null":
        return None
    return s


def parse_int(val: Any) -> int | None:
    s = clean_str(val)
    if s is None:
        return None
    try:
        return int(float(s))
    except ValueError:
        return None


def normalize_borough(raw: Any) -> str:
    s = clean_str(raw)
    if not s:
        raise ValueError("Missing borough value in Socrata record")
    mapped = BOROUGH_MAP.get(s.upper())
    if not mapped:
        raise ValueError(f"Unrecognized NYC borough token: {raw!r}")
    return mapped


def split_semicolon_list(raw: Any, as_int: bool = False) -> list[Any]:
    s = clean_str(raw)
    if not s:
        return []
    items: list[Any] = []
    for part in s.split(";"):
        tok = part.strip()
        if not tok:
            continue
        items.append(int(tok) if as_int else tok)
    return items


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def extract_lon_lat(
    row: dict[str, Any],
    georef_key: str = "georeference",
    lat_key: str = "gtfs_latitude",
    lon_key: str = "gtfs_longitude",
) -> tuple[float, float] | None:
    georef = row.get(georef_key)
    if isinstance(georef, dict):
        coords = georef.get("coordinates")
        if isinstance(coords, (list, tuple)) and len(coords) >= 2:
            try:
                lon, lat = float(coords[0]), float(coords[1])
                if -75.0 <= lon <= -73.0 and 40.0 <= lat <= 41.5:
                    return (lon, lat)
            except (TypeError, ValueError):
                pass
    lat_raw = clean_str(row.get(lat_key))
    lon_raw = clean_str(row.get(lon_key))
    if lat_raw is not None and lon_raw is not None:
        try:
            lat, lon = float(lat_raw), float(lon_raw)
            if -75.0 <= lon <= -73.0 and 40.0 <= lat <= 41.5:
                return (lon, lat)
        except ValueError:
            pass
    return None


@dataclass
class AssetRow:
    kind: str
    socrata_portal: str
    socrata_uid: str
    external_key: str
    complex_id: int | None
    station_id: int | None
    gtfs_stop_id: str | None
    structure_type: str | None
    borough: str
    lon: float
    lat: float
    official_meta: dict[str, Any]
    cscl_physical_id: int | None = None
    segment_geojson: dict[str, Any] | None = None


def fetch_socrata_dataset(
    uid: str,
    app_token: str | None = None,
    portal: str = SOCRATA_PORTAL,
    where: str | None = None,
    select: str | None = None,
    max_rows: int | None = None,
) -> list[dict[str, Any]]:
    """Fetch rows from any Socrata dataset with mandatory 50,000-row pagination."""
    headers: dict[str, str] = {"Accept": "application/json"}
    if app_token and app_token != "your_tyler_app_token":
        headers["X-App-Token"] = app_token

    rows: list[dict[str, Any]] = []
    offset = 0
    url = f"https://{portal}/resource/{uid}.json"

    with httpx.Client(timeout=60.0, headers=headers) as client:
        while True:
            page_limit = SOCRATA_PAGE_SIZE
            if max_rows is not None:
                remaining = max_rows - len(rows)
                if remaining <= 0:
                    break
                page_limit = min(page_limit, remaining)
            params: dict[str, Any] = {
                "$limit": page_limit,
                "$offset": offset,
                "$order": ":id ASC",
            }
            if where:
                params["$where"] = where
            if select:
                params["$select"] = select
            resp = client.get(url, params=params)
            resp.raise_for_status()
            batch = resp.json()
            if not isinstance(batch, list):
                raise RuntimeError(f"Unexpected non-list Socrata payload from {portal}/{uid}")
            rows.extend(batch)
            if len(batch) < page_limit:
                break
            offset += len(batch)
    logger.info("Fetched %d rows from %s (%s)", len(rows), portal, uid)
    return rows


def normalize_datasets(raw_datasets: dict[str, list[dict[str, Any]]]) -> list[AssetRow]:
    """Normalize the 4 Socrata transit layers into canonical_assets rows."""
    complexes_raw = raw_datasets.get(UID_COMPLEXES, [])
    stations_raw = raw_datasets.get(UID_STATIONS, [])
    entrances_raw = raw_datasets.get(UID_ENTRANCES, [])
    equipment_raw = raw_datasets.get(UID_EQUIPMENT, [])

    # 1. Index station complexes (5f5g-n3cz)
    complex_index: dict[int, dict[str, Any]] = {}
    for row in complexes_raw:
        cid = parse_int(row.get("complex_id"))
        if cid is None:
            continue
        lon_lat = extract_lon_lat(row, georef_key="georeference", lat_key="latitude", lon_key="longitude")
        complex_index[cid] = {
            "complex_id": cid,
            "display_name": clean_str(row.get("display_name")) or clean_str(row.get("stop_name")),
            "stop_name": clean_str(row.get("stop_name")),
            "station_ids": split_semicolon_list(row.get("station_ids"), as_int=True),
            "gtfs_stop_ids": split_semicolon_list(row.get("gtfs_stop_ids"), as_int=False),
            "structure_type": clean_str(row.get("structure_type")),
            "borough": normalize_borough(row.get("borough")) if clean_str(row.get("borough")) else None,
            "ada": parse_int(row.get("ada")),
            "ada_notes": clean_str(row.get("ada_notes")),
            "lon_lat": lon_lat,
        }

    deduped_assets: dict[tuple[str, str], AssetRow] = {}

    # 2. Subway Stations -> per-platform edge barrier targets (39hk-dx4f)
    station_index: dict[int, dict[str, Any]] = {}
    for row in stations_raw:
        sid = parse_int(row.get("station_id"))
        if sid is None:
            continue
        cid = parse_int(row.get("complex_id"))
        lon_lat = extract_lon_lat(row, georef_key="georeference", lat_key="gtfs_latitude", lon_key="gtfs_longitude")
        if lon_lat is None and cid in complex_index and complex_index[cid]["lon_lat"] is not None:
            lon_lat = complex_index[cid]["lon_lat"]
        if lon_lat is None:
            raise ValueError(f"Station {sid} missing valid coordinates")

        lon, lat = lon_lat
        structure = clean_str(row.get("structure")) or "Subway"
        borough = normalize_borough(row.get("borough"))
        gtfs_stop_id = clean_str(row.get("gtfs_stop_id"))
        stop_name = clean_str(row.get("stop_name")) or f"Station {sid}"
        routes_str = clean_str(row.get("daytime_routes")) or ""
        routes = [r for r in routes_str.split() if r]

        station_index[sid] = {
            "station_id": sid,
            "complex_id": cid,
            "gtfs_stop_id": gtfs_stop_id,
            "structure_type": structure,
            "borough": borough,
            "stop_name": stop_name,
            "routes": routes,
            "lon": lon,
            "lat": lat,
        }

        cmeta = complex_index.get(cid or -1, {})
        for direction, label_field, ada_field, fallback_label in (
            ("northbound", "north_direction_label", "ada_northbound", "Northbound / Terminal Platform"),
            ("southbound", "south_direction_label", "ada_southbound", "Southbound / Terminal Platform"),
        ):
            raw_dir_label = clean_str(row.get(label_field))
            dir_label = (
                f"Terminal ({direction.title()})"
                if raw_dir_label and raw_dir_label.lower() == "last stop"
                else (raw_dir_label or fallback_label)
            )
            ext_key = f"station:{sid}:{direction}"
            meta = {
                "stop_name": stop_name,
                "display_name": cmeta.get("display_name") or stop_name,
                "line": clean_str(row.get("line")),
                "division": clean_str(row.get("division")),
                "routes": routes,
                "platform_direction": direction,
                "direction_label": dir_label,
                "ada": parse_int(row.get("ada")),
                "ada_platform": parse_int(row.get(ada_field)),
                "ada_notes": clean_str(row.get("ada_notes")) or cmeta.get("ada_notes"),
                "complex_station_ids": cmeta.get("station_ids", [sid]),
                "complex_gtfs_stop_ids": cmeta.get("gtfs_stop_ids", [gtfs_stop_id] if gtfs_stop_id else []),
            }
            deduped_assets[(UID_STATIONS, ext_key)] = AssetRow(
                kind="subway_platform_barrier",
                socrata_portal=SOCRATA_PORTAL,
                socrata_uid=UID_STATIONS,
                external_key=ext_key,
                complex_id=cid,
                station_id=sid,
                gtfs_stop_id=gtfs_stop_id,
                structure_type=structure,
                borough=borough,
                lon=lon,
                lat=lat,
                official_meta=meta,
            )

    # 3. Station Entrances -> street-level GPS breadcrumb anchors (i9wp-a4ja)
    for row in entrances_raw:
        sid = parse_int(row.get("station_id"))
        cid = parse_int(row.get("complex_id"))
        if sid is None:
            continue
        lon_lat = extract_lon_lat(
            row,
            georef_key="entrance_georeference",
            lat_key="entrance_latitude",
            lon_key="entrance_longitude",
        )
        if lon_lat is None:
            continue
        lon, lat = lon_lat
        entrance_type = clean_str(row.get("entrance_type")) or "Stair"
        borough = normalize_borough(row.get("borough"))
        gtfs_stop_id = clean_str(row.get("gtfs_stop_id"))
        routes_str = clean_str(row.get("daytime_routes")) or ""
        routes = [r for r in routes_str.split() if r]

        digest = hashlib.sha256(f"{sid}|{entrance_type}|{lat:.5f}|{lon:.5f}".encode("utf-8")).hexdigest()[:16]
        ext_key = f"entrance:{digest}"
        parent_structure = (
            station_index.get(sid, {}).get("structure_type")
            or complex_index.get(cid or -1, {}).get("structure_type")
            or "Subway"
        )
        meta = {
            "stop_name": clean_str(row.get("stop_name")) or station_index.get(sid, {}).get("stop_name"),
            "constituent_station_name": clean_str(row.get("constituent_station_name")),
            "entrance_type": entrance_type,
            "entry_allowed": clean_str(row.get("entry_allowed")) == "YES",
            "exit_allowed": clean_str(row.get("exit_allowed")) == "YES",
            "routes": routes,
            "line": clean_str(row.get("line")),
        }
        deduped_assets[(UID_ENTRANCES, ext_key)] = AssetRow(
            kind="subway_entrance",
            socrata_portal=SOCRATA_PORTAL,
            socrata_uid=UID_ENTRANCES,
            external_key=ext_key,
            complex_id=cid,
            station_id=sid,
            gtfs_stop_id=gtfs_stop_id,
            structure_type=parent_structure,
            borough=borough,
            lon=lon,
            lat=lat,
            official_meta=meta,
        )

    # 4. Elevators & Escalators (94fv-bak7)
    # Note: NYCT swapped x_coordinate (latitude) and y_coordinate (longitude) on 94fv-bak7.
    for row in equipment_raw:
        equip_code = clean_str(row.get("equipment_code"))
        if not equip_code:
            continue
        sid = parse_int(row.get("station_mrn"))
        cid = parse_int(row.get("station_complex_mrn"))

        lon_lat = extract_lon_lat(
            row,
            georef_key="georeference",
            lat_key="x_coordinate",
            lon_key="y_coordinate",
        )
        # Fallback for missing coordinates (e.g., Grand Central ES610X)
        if lon_lat is None:
            if sid is not None and sid in station_index:
                lon_lat = (station_index[sid]["lon"], station_index[sid]["lat"])
            elif cid is not None and cid in complex_index and complex_index[cid]["lon_lat"] is not None:
                lon_lat = complex_index[cid]["lon_lat"]
        if lon_lat is None:
            logger.warning("Skipping equipment %s due to missing coordinates and station fallback", equip_code)
            continue
        lon, lat = lon_lat

        # Spatial fallback when station_complex_mrn is NULL (23 rows in live 94fv-bak7)
        if cid is None:
            if sid is not None and sid in station_index and station_index[sid]["complex_id"] is not None:
                cid = station_index[sid]["complex_id"]
            else:
                best_cid: int | None = None
                best_dist = 250.0
                for cand_cid, cinfo in complex_index.items():
                    clon_lat = cinfo.get("lon_lat")
                    if clon_lat is None:
                        continue
                    dist = haversine_m(lat, lon, clon_lat[1], clon_lat[0])
                    if dist <= best_dist:
                        best_dist = dist
                        best_cid = cand_cid
                cid = best_cid

        if sid is None and cid is not None and cid in complex_index:
            c_sids = complex_index[cid].get("station_ids") or []
            if c_sids:
                sid = c_sids[0]

        gtfs_stop_id = station_index.get(sid or -1, {}).get("gtfs_stop_id")
        if not gtfs_stop_id and cid is not None and cid in complex_index:
            c_gtfs = complex_index[cid].get("gtfs_stop_ids") or []
            if c_gtfs:
                gtfs_stop_id = c_gtfs[0]

        structure = (
            station_index.get(sid or -1, {}).get("structure_type")
            or complex_index.get(cid or -1, {}).get("structure_type")
            or "Subway"
        )
        borough = normalize_borough(row.get("borough"))
        routes = station_index.get(sid or -1, {}).get("routes") or []
        stop_name = (
            station_index.get(sid or -1, {}).get("stop_name")
            or complex_index.get(cid or -1, {}).get("stop_name")
            or clean_str(row.get("station_description"))
            or clean_str(row.get("station_name"))
            or equip_code
        )
        ext_key = f"equip:{equip_code}"
        meta = {
            "equipment_code": equip_code,
            "stop_name": stop_name,
            "elevator_or_escalator": clean_str(row.get("elevator_or_escalator")) or "Elevator",
            "asset_class": clean_str(row.get("asset_class")),
            "service_status_code": clean_str(row.get("service_status_code")),
            "service_status": clean_str(row.get("service_status")),
            "ada_compliant": clean_str(row.get("ada_compliant")) == "YES",
            "street_access": clean_str(row.get("street_access")) == "YES",
            "nyct_owned": clean_str(row.get("nyct_owned")) != "NO",
            "serving_notes": clean_str(row.get("notes")),
            "subway_line": clean_str(row.get("subway_line")),
            "routes": routes,
        }
        deduped_assets[(UID_EQUIPMENT, ext_key)] = AssetRow(
            kind="elevator_escalator",
            socrata_portal=SOCRATA_PORTAL,
            socrata_uid=UID_EQUIPMENT,
            external_key=ext_key,
            complex_id=cid,
            station_id=sid,
            gtfs_stop_id=gtfs_stop_id,
            structure_type=structure,
            borough=borough,
            lon=lon,
            lat=lat,
            official_meta=meta,
        )

    return list(deduped_assets.values())


UPSERT_SQL = """
INSERT INTO canonical_assets (
  kind,
  socrata_portal,
  socrata_uid,
  external_key,
  complex_id,
  station_id,
  gtfs_stop_id,
  structure_type,
  borough,
  geom,
  cscl_physical_id,
  segment_geom,
  official_meta,
  updated_at
)
VALUES (
  %(kind)s::asset_kind,
  %(socrata_portal)s,
  %(socrata_uid)s,
  %(external_key)s,
  %(complex_id)s,
  %(station_id)s,
  %(gtfs_stop_id)s,
  %(structure_type)s,
  %(borough)s,
  ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography,
  %(cscl_physical_id)s,
  CASE
    WHEN %(segment_geojson)s::text IS NOT NULL
    THEN ST_SetSRID(ST_Multi(ST_GeomFromGeoJSON(%(segment_geojson)s::text)), 4326)::geography
    ELSE NULL
  END,
  %(official_meta)s,
  now()
)
ON CONFLICT (socrata_uid, external_key) DO UPDATE SET
  kind             = EXCLUDED.kind,
  socrata_portal   = EXCLUDED.socrata_portal,
  complex_id       = EXCLUDED.complex_id,
  station_id       = EXCLUDED.station_id,
  gtfs_stop_id     = EXCLUDED.gtfs_stop_id,
  structure_type   = EXCLUDED.structure_type,
  borough          = EXCLUDED.borough,
  geom             = EXCLUDED.geom,
  cscl_physical_id = EXCLUDED.cscl_physical_id,
  segment_geom     = EXCLUDED.segment_geom,
  official_meta    = EXCLUDED.official_meta,
  updated_at       = now();
"""


def upsert_assets(
    database_url: str,
    assets: list[AssetRow],
    kinds_filter: tuple[str, ...] | None = None,
) -> dict[str, int]:
    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            params = [
                {
                    "kind": a.kind,
                    "socrata_portal": a.socrata_portal,
                    "socrata_uid": a.socrata_uid,
                    "external_key": a.external_key,
                    "complex_id": a.complex_id,
                    "station_id": a.station_id,
                    "gtfs_stop_id": a.gtfs_stop_id,
                    "structure_type": a.structure_type,
                    "borough": a.borough,
                    "lon": a.lon,
                    "lat": a.lat,
                    "cscl_physical_id": a.cscl_physical_id,
                    "segment_geojson": (
                        json.dumps(a.segment_geojson) if a.segment_geojson is not None else None
                    ),
                    "official_meta": Jsonb(a.official_meta),
                }
                for a in assets
            ]
            if params:
                cur.executemany(UPSERT_SQL, params)
            if kinds_filter:
                cur.execute(
                    """
                    SELECT kind::text, COUNT(*)
                    FROM canonical_assets
                    WHERE kind::text = ANY(%(kinds)s)
                    GROUP BY kind
                    ORDER BY kind
                    """,
                    {"kinds": list(kinds_filter)},
                )
            else:
                cur.execute(
                    "SELECT kind::text, COUNT(*) FROM canonical_assets GROUP BY kind ORDER BY kind"
                )
            counts = {row[0]: int(row[1]) for row in cur.fetchall()}
        conn.commit()
    return counts


def run_sync(
    database_url: str,
    use_fixture: bool = False,
    fixture_path: Path = FIXTURE_DEFAULT,
    app_token: str | None = None,
) -> dict[str, int]:
    if use_fixture:
        raw_datasets = json.loads(fixture_path.read_text(encoding="utf-8"))
    else:
        raw_datasets = {
            uid: fetch_socrata_dataset(uid, app_token=app_token)
            for uid in (UID_COMPLEXES, UID_STATIONS, UID_ENTRANCES, UID_EQUIPMENT)
        }
    assets = normalize_datasets(raw_datasets)
    return upsert_assets(database_url, assets)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(description="Sync NY State Open Data transit registries into PostGIS.")
    parser.add_argument("--fixture", action="store_true", help="Load deterministic local fixture JSON.")
    parser.add_argument("--fixture-path", type=Path, default=FIXTURE_DEFAULT)
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL", "postgresql://streetlight:streetlight@localhost:5432/streetlight"),
    )
    args = parser.parse_args()

    counts = run_sync(
        database_url=args.database_url,
        use_fixture=args.fixture,
        fixture_path=args.fixture_path,
        app_token=os.environ.get("SOCRATA_APP_TOKEN"),
    )
    print(json.dumps({"status": "ok", "canonical_assets": counts}, indent=2))


if __name__ == "__main__":
    main()

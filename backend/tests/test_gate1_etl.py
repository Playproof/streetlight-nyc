from __future__ import annotations

import psycopg

from app.config import get_settings
from etl.sync_socrata import run_sync


def test_socrata_etl_fixture_idempotency_and_normalization() -> None:
    dsn = get_settings().database_url
    with psycopg.connect(dsn) as conn:
        conn.execute("TRUNCATE TABLE canonical_assets RESTART IDENTITY CASCADE;")
        conn.commit()

    counts_first = run_sync(dsn, use_fixture=True)
    counts_second = run_sync(dsn, use_fixture=True)

    assert counts_first == counts_second
    assert counts_first == {
        "elevator_escalator": 4,
        "subway_entrance": 5,
        "subway_platform_barrier": 10,
    }

    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            # 1. Zero NULL geometries across all records (including ES610X which lacked georeference)
            cur.execute("SELECT COUNT(*) FROM canonical_assets WHERE geom IS NULL")
            assert cur.fetchone()[0] == 0

            cur.execute(
                """
                SELECT complex_id, station_id, structure_type, borough
                FROM canonical_assets
                WHERE external_key = 'equip:ES610X'
                """
            )
            es610 = cur.fetchone()
            assert es610 == (610, 402, "Subway", "M")

            # 2. Spatial complex_id fallback on EL218 (missing station_complex_mrn in raw Socrata)
            cur.execute(
                "SELECT complex_id, borough, structure_type FROM canonical_assets WHERE external_key = 'equip:EL218'"
            )
            el218 = cur.fetchone()
            assert el218 == (602, "M", "Subway")

            # 3. Borough normalization ('B', 'Bk', 'Brooklyn' -> 'Bk')
            cur.execute("SELECT DISTINCT borough FROM canonical_assets WHERE complex_id = 617")
            assert [r[0] for r in cur.fetchall()] == ["Bk"]

            # 4. Semicolon-delimited complex station_ids & NaN scrub
            cur.execute(
                "SELECT official_meta FROM canonical_assets WHERE external_key = 'station:27:northbound'"
            )
            meta_27 = cur.fetchone()[0]
            assert meta_27["complex_station_ids"] == [27, 239, 337]
            assert meta_27["complex_gtfs_stop_ids"] == ["R31", "D24", "235"]
            assert meta_27["ada_notes"] is None

            # 5. Embankment structure & Terminal direction label normalization
            cur.execute(
                "SELECT structure_type FROM canonical_assets WHERE external_key = 'station:501:northbound'"
            )
            assert cur.fetchone()[0] == "Embankment"

            cur.execute(
                "SELECT official_meta->>'direction_label' FROM canonical_assets WHERE external_key = 'station:1:northbound'"
            )
            assert cur.fetchone()[0] == "Terminal (Northbound)"

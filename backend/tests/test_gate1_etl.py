from __future__ import annotations

import psycopg

from app.config import get_settings
from etl.sync_asp import parse_asp_sign_description, run_asp_sync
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


def test_asp_etl_fixture_idempotency_and_projection() -> None:
    dsn = get_settings().database_url
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "DELETE FROM canonical_assets WHERE kind IN ('asp_sign_pole', 'asp_blockface');"
        )
        conn.commit()

    # Verify sign description schedule parser handles major NYC DOT broom patterns
    p1 = parse_asp_sign_description(
        "NO PARKING (SANITATION BROOM SYMBOL) TUESDAY FRIDAY 8:30AM-10AM <-> (SUPERSEDES SP-846C)"
    )
    assert p1 is not None
    assert p1["days"] == ["TUE", "FRI"]
    assert p1["day_badge"] == "TU·F"
    assert p1["start_time"] == "08:30" and p1["end_time"] == "10:00"

    p2 = parse_asp_sign_description(
        "NO PARKING (SANITATION BROOM SYMBOL) 7:30AM-8AM EXCEPT SUNDAY <->"
    )
    assert p2 is not None
    assert p2["day_badge"] == "M–SA"
    assert p2["start_min"] == 450 and p2["end_min"] == 480

    # Regression M3: "EXCEPT SUN", "11:30-12:30PM", "NOON", "MON-THUR", and overnight "11PM-2AM"
    p_ex_sun = parse_asp_sign_description(
        "NO PARKING (SANITATION BROOM SYMBOL) 8AM-8:30AM EXCEPT SUN <->"
    )
    assert p_ex_sun is not None
    assert p_ex_sun["day_badge"] == "M–SA" and 6 not in p_ex_sun["day_numbers"]

    p_noon = parse_asp_sign_description(
        "NO PARKING (SANITATION BROOM SYMBOL) MON-THUR 11:30-12:30PM <->"
    )
    assert p_noon is not None
    assert p_noon["days"] == ["MON", "TUE", "WED", "THU"]
    assert p_noon["start_time"] == "11:30" and p_noon["end_time"] == "12:30"

    p_midnight = parse_asp_sign_description(
        "NO PARKING (SANITATION BROOM SYMBOL) TUESDAY 11PM-2AM <->"
    )
    assert p_midnight is not None
    assert p_midnight["start_time"] == "23:00" and p_midnight["end_time"] == "02:00"
    assert p_midnight["end_min"] > p_midnight["start_min"]

    assert parse_asp_sign_description("NO STANDING ANYTIME -->") is None

    counts_1 = run_asp_sync(dsn, use_fixture=True)
    counts_2 = run_asp_sync(dsn, use_fixture=True)
    assert counts_1 == counts_2
    assert counts_1 == {
        "asp_blockface": 6,
        "asp_sign_pole": 6,
    }

    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            # Verify EPSG:2263 -> EPSG:4326 projection landed accurately in Brooklyn Heights on Clinton St
            cur.execute(
                """
                SELECT borough, cscl_physical_id, ST_X(geom::geometry), ST_Y(geom::geometry),
                       official_meta->>'order_number', official_meta->>'day_badge'
                FROM canonical_assets
                WHERE kind = 'asp_sign_pole' AND official_meta->>'order_number' = 'S-406941'
                """
            )
            pole = cur.fetchone()
            assert pole is not None
            boro, pid, lon, lat, order_num, badge = pole
            assert boro == "Bk"
            assert pid == 41021
            assert abs(lon - (-73.993910)) < 0.0005
            assert abs(lat - 40.691054) < 0.0005
            assert order_num == "S-406941"
            assert badge == "TUE"

            # Verify asp_blockface carries non-null MultiLineString segment_geom and FT trafdir
            cur.execute(
                """
                SELECT cscl_physical_id, official_meta->>'trafdir',
                       ST_GeometryType(segment_geom::geometry)
                FROM canonical_assets
                WHERE external_key = 'blockface:41021:E'
                """
            )
            bf = cur.fetchone()
            assert bf == (41021, "FT", "ST_MultiLineString")

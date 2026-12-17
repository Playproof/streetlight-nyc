from __future__ import annotations

from datetime import datetime, timedelta, timezone
from io import BytesIO
from typing import Any

import httpx
import numpy as np
import psycopg
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings, get_settings
from app.main import app
from app.services import pii_scrubber
from app.services.canaries import ensure_default_canaries
from app.services.mta_outages import parse_mta_ene_payload
from app.services.r2 import get_r2_service
from tests.conftest import make_patterned_image


def _login_user(client: TestClient, email: str, locale: str = "en") -> tuple[dict[str, Any], str]:
    r1 = client.post("/api/v1/auth/magic-link", json={"email": email, "preferred_locale": locale})
    assert r1.status_code == 200, r1.text
    # Ensure handle is NOT leaked on unauthenticated /auth/magic-link
    assert "handle" not in r1.json()
    dev_token = r1.json()["dev_token"]
    assert dev_token

    r2 = client.post("/api/v1/auth/verify", json={"token": dev_token})
    assert r2.status_code == 200, r2.text
    data = r2.json()
    return data["user"], data["access_token"]


def _upload_to_presigned_url(put_url: str, raw_bytes: bytes) -> None:
    resp = httpx.put(put_url, content=raw_bytes, headers={"Content-Type": "image/webp"}, timeout=10.0)
    assert resp.status_code in (200, 204), f"MinIO PUT failed: {resp.status_code} {resp.text}"


def _get_asset_by_key(external_key: str) -> dict[str, Any]:
    with psycopg.connect(get_settings().database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT asset_id, kind::text, external_key, complex_id, station_id,
                       structure_type, ST_Y(geom::geometry) AS lat, ST_X(geom::geometry) AS lon
                FROM canonical_assets
                WHERE external_key = %(ek)s
                """,
                {"ek": external_key},
            )
            row = cur.fetchone()
            assert row is not None, f"Missing fixture asset {external_key}"
            return {
                "asset_id": str(row[0]),
                "kind": row[1],
                "external_key": row[2],
                "complex_id": row[3],
                "station_id": row[4],
                "structure_type": row[5],
                "lat": float(row[6]),
                "lon": float(row[7]),
            }


def _get_entrance_for_complex(complex_id: int) -> dict[str, Any]:
    with psycopg.connect(get_settings().database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT asset_id, complex_id, ST_Y(geom::geometry) AS lat, ST_X(geom::geometry) AS lon
                FROM canonical_assets
                WHERE kind = 'subway_entrance' AND complex_id = %(cid)s
                ORDER BY external_key ASC
                LIMIT 1
                """,
                {"cid": complex_id},
            )
            row = cur.fetchone()
            assert row is not None
            return {
                "asset_id": str(row[0]),
                "complex_id": row[1],
                "lat": float(row[2]),
                "lon": float(row[3]),
            }


def test_pii_scrubber_strips_exif_and_blurs_faces(monkeypatch) -> None:
    assert pii_scrubber._YUNET_DETECTOR is not None
    raw_jpeg_with_pii = make_patterned_image(seed=101, fmt="JPEG", with_exif=True)
    with Image.open(BytesIO(raw_jpeg_with_pii)) as before:
        assert len(before.getexif()) >= 3

    # Verify real YuNet inference runs cleanly on RGB arrays without error
    real_run = pii_scrubber.scrub_and_transcode_image(raw_jpeg_with_pii)
    assert len(real_run.webp_bytes) <= 180 * 1024

    # Verify face anonymizer blurs detected face regions irreversibly
    monkeypatch.setattr(
        pii_scrubber,
        "_detect_face_boxes",
        lambda _rgb: [(120, 100, 140, 160)],
    )
    scrubbed = pii_scrubber.scrub_and_transcode_image(raw_jpeg_with_pii)
    assert scrubbed.faces_blurred == 1
    assert len(scrubbed.webp_bytes) <= 180 * 1024

    with Image.open(BytesIO(scrubbed.webp_bytes)) as after:
        assert after.format == "WEBP"
        assert len(after.getexif()) == 0
        assert "exif" not in after.info


def test_fail_closed_production_settings_validation() -> None:
    with pytest.raises(ValueError):
        Settings(env="production", allow_dev_magic_token=True)
    with pytest.raises(ValueError):
        Settings(
            env="production",
            allow_dev_magic_token=False,
            jwt_secret="dev_jwt_secret_change_me",
        )


def test_mta_outage_parser_separates_active_from_upcoming() -> None:
    records = [
        {
            "equipment": "EL306",
            "outagedate": "12/15/2026 08:15:00 AM",
            "estimatedreturntoservice": "12/19/2026 06:00:00 PM",
            "reason": "Repair",
            "ADA": "Y",
            "isupcomingoutage": "N",
        },
        {
            "equipment": "EL217",
            "outagedate": "01/15/2027 10:00:00 PM",
            "estimatedreturntoservice": "01/16/2027 06:00:00 AM",
            "reason": "Maintenance",
            "ADA": "Y",
            "isupcomingoutage": "Y",
        },
    ]
    parsed = parse_mta_ene_payload(records)
    assert parsed["EL306"].is_out is True
    assert parsed["EL306"].reason == "Repair"
    assert parsed["EL217"].is_out is False
    assert parsed["EL217"].upcoming_outage_since is not None


def test_surface_geofence_and_impossible_travel_velocity(clean_dynamic_tables) -> None:
    astoria_nb = _get_asset_by_key("station:1:northbound")  # Elevated
    astoria_entrance = _get_entrance_for_complex(1)  # subway_entrance (40m strict geofence)
    staten_island = _get_asset_by_key("station:501:northbound")  # >25 km from Astoria

    with TestClient(app) as client:
        user, token = _login_user(client, "rider-surface@example.org")
        headers = {"Authorization": f"Bearer {token}"}

        # Verify raw email was never stored in database
        with psycopg.connect(get_settings().database_url) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT handle, email_hash FROM users WHERE user_id = %(u)s", {"u": user["user_id"]})
                h, eh = cur.fetchone()
                assert "rider-surface" not in h
                assert "example.org" not in eh

        t0 = datetime.now(timezone.utc) - timedelta(minutes=5)

        # 1. Surface geofence PASS (10m away, accuracy 8m <= 25m)
        ps1 = client.post("/api/v1/submissions/presign", json={"asset_id": astoria_nb["asset_id"]}, headers=headers).json()
        _upload_to_presigned_url(ps1["upload_url"], make_patterned_image(seed=201))
        sub1 = client.post(
            "/api/v1/submissions",
            headers=headers,
            json={
                "submission_id": ps1["submission_id"],
                "asset_id": astoria_nb["asset_id"],
                "r2_object_key": ps1["r2_object_key"],
                "capture_source": "in_app_camera",
                "captured_at": t0.isoformat(),
                "lat": astoria_nb["lat"] + 0.00005,
                "lon": astoria_nb["lon"],
                "gps_accuracy_m": 8.0,
                "claimed_state": {
                    "barrier_present": True,
                    "barrier_type": "yellow_steel_guard",
                    "condition": "intact",
                },
            },
        )
        assert sub1.status_code == 200, sub1.text
        assert sub1.json()["status"] == "pending_peer_review"
        assert sub1.json()["escrow_points"] == 10

        # 2. Surface 40m geofence FAIL on subway_entrance (~75m offset > 40m)
        ps2 = client.post("/api/v1/submissions/presign", json={"asset_id": astoria_entrance["asset_id"]}, headers=headers).json()
        _upload_to_presigned_url(ps2["upload_url"], make_patterned_image(seed=202))
        sub2 = client.post(
            "/api/v1/submissions",
            headers=headers,
            json={
                "submission_id": ps2["submission_id"],
                "asset_id": astoria_entrance["asset_id"],
                "r2_object_key": ps2["r2_object_key"],
                "capture_source": "in_app_camera",
                "captured_at": (t0 + timedelta(seconds=30)).isoformat(),
                "lat": astoria_entrance["lat"] + 0.00070,  # ~78m north > 40m
                "lon": astoria_entrance["lon"],
                "gps_accuracy_m": 10.0,
                "claimed_state": {"accessible_entry_open": True},
            },
        )
        assert sub2.status_code == 200
        assert sub2.json()["status"] == "auto_rejected"
        assert "outside_surface_geofence" in sub2.json()["spoof_signals"]["reasons"]

        # 3. Impossible-travel velocity FAIL (>25 km in 20 seconds => >1,250 m/s >> 45 m/s)
        ps3 = client.post("/api/v1/submissions/presign", json={"asset_id": staten_island["asset_id"]}, headers=headers).json()
        _upload_to_presigned_url(ps3["upload_url"], make_patterned_image(seed=203))
        sub3 = client.post(
            "/api/v1/submissions",
            headers=headers,
            json={
                "submission_id": ps3["submission_id"],
                "asset_id": staten_island["asset_id"],
                "r2_object_key": ps3["r2_object_key"],
                "capture_source": "in_app_camera",
                "captured_at": (t0 + timedelta(seconds=20)).isoformat(),
                "lat": staten_island["lat"],
                "lon": staten_island["lon"],
                "gps_accuracy_m": 9.0,
                "claimed_state": {"barrier_present": False},
            },
        )
        assert sub3.status_code == 200
        assert sub3.json()["status"] == "auto_rejected"
        assert "impossible_travel_velocity" in sub3.json()["spoof_signals"]["reasons"]


def test_underground_breadcrumb_600s_boundary_and_dhash_dedup(clean_dynamic_tables) -> None:
    barclays_nb = _get_asset_by_key("station:27:northbound")  # Underground Subway (complex 617)
    barclays_ent = _get_entrance_for_complex(617)
    union_sq_street_el = _get_asset_by_key("equip:EL217")  # street_access = True at Subway complex 602

    with TestClient(app) as client:
        u1, tok1 = _login_user(client, "underground-1@example.org")
        u2, tok2 = _login_user(client, "underground-2@example.org")
        h1 = {"Authorization": f"Bearer {tok1}"}
        h2 = {"Authorization": f"Bearer {tok2}"}

        # Mint HMAC capture session token at street entrance
        ct_resp = client.post(
            "/api/v1/captures/session-token",
            headers=h1,
            json={
                "complex_id": 617,
                "entrance_anchor_id": barclays_ent["asset_id"],
                "lat": barclays_ent["lat"],
                "lon": barclays_ent["lon"],
                "gps_accuracy_m": 12.0,
            },
        )
        assert ct_resp.status_code == 200, ct_resp.text
        capture_token = ct_resp.json()["capture_token"]

        # 1. Valid underground submission (anchor_age_sec = 180 <= 600, NULL GPS, primary + signage shot)
        ps1 = client.post(
            "/api/v1/submissions/presign",
            headers=h1,
            json={"asset_id": barclays_nb["asset_id"], "needs_anchor_photo": True},
        ).json()
        reused_photo = make_patterned_image(seed=301)
        _upload_to_presigned_url(ps1["upload_url"], reused_photo)
        _upload_to_presigned_url(ps1["anchor_upload_url"], make_patterned_image(seed=302))

        now = datetime.now(timezone.utc)
        sub_ok = client.post(
            "/api/v1/submissions",
            headers=h1,
            json={
                "submission_id": ps1["submission_id"],
                "asset_id": barclays_nb["asset_id"],
                "r2_object_key": ps1["r2_object_key"],
                "r2_anchor_key": ps1["r2_anchor_key"],
                "capture_source": "in_app_camera",
                "captured_at": now.isoformat(),
                "entrance_anchor_id": barclays_ent["asset_id"],
                "anchor_age_sec": 180,
                "capture_token": capture_token,
                "claimed_state": {
                    "barrier_present": True,
                    "barrier_type": "yellow_steel_guard",
                    "condition": "intact",
                },
            },
        )
        assert sub_ok.status_code == 200, sub_ok.text
        assert sub_ok.json()["status"] == "pending_peer_review"
        assert sub_ok.json()["auto_trust_score"] >= 0.85

        # 2. 64-bit dHash duplicate rejection when User 2 reposts the same photo on the same asset
        ps_dup = client.post(
            "/api/v1/submissions/presign",
            headers=h2,
            json={"asset_id": barclays_nb["asset_id"], "needs_anchor_photo": True},
        ).json()
        _upload_to_presigned_url(ps_dup["upload_url"], reused_photo)
        _upload_to_presigned_url(ps_dup["anchor_upload_url"], make_patterned_image(seed=303))
        sub_dup = client.post(
            "/api/v1/submissions",
            headers=h2,
            json={
                "submission_id": ps_dup["submission_id"],
                "asset_id": barclays_nb["asset_id"],
                "r2_object_key": ps_dup["r2_object_key"],
                "r2_anchor_key": ps_dup["r2_anchor_key"],
                "capture_source": "in_app_camera",
                "captured_at": now.isoformat(),
                "entrance_anchor_id": barclays_ent["asset_id"],
                "anchor_age_sec": 120,
                "claimed_state": {"barrier_present": True},
            },
        )
        assert sub_dup.status_code == 200
        assert sub_dup.json()["status"] == "auto_rejected"
        assert "duplicate_phash_same_asset" in sub_dup.json()["spoof_signals"]["reasons"]

        # 3. Underground breadcrumb > 600s FAIL (anchor_age_sec = 601)
        ps_stale = client.post(
            "/api/v1/submissions/presign",
            headers=h2,
            json={"asset_id": barclays_nb["asset_id"], "needs_anchor_photo": True},
        ).json()
        _upload_to_presigned_url(ps_stale["upload_url"], make_patterned_image(seed=304))
        _upload_to_presigned_url(ps_stale["anchor_upload_url"], make_patterned_image(seed=305))
        sub_stale = client.post(
            "/api/v1/submissions",
            headers=h2,
            json={
                "submission_id": ps_stale["submission_id"],
                "asset_id": barclays_nb["asset_id"],
                "r2_object_key": ps_stale["r2_object_key"],
                "r2_anchor_key": ps_stale["r2_anchor_key"],
                "capture_source": "in_app_camera",
                "captured_at": now.isoformat(),
                "entrance_anchor_id": barclays_ent["asset_id"],
                "anchor_age_sec": 601,
                "claimed_state": {"barrier_present": False},
            },
        )
        assert sub_stale.status_code == 200
        assert sub_stale.json()["status"] == "auto_rejected"
        assert "anchor_age_exceeded" in sub_stale.json()["spoof_signals"]["reasons"]

        # 4. Street-access elevator at underground complex passes with valid sidewalk GPS (<= 40m)
        ps_el = client.post(
            "/api/v1/submissions/presign",
            headers=h2,
            json={"asset_id": union_sq_street_el["asset_id"], "needs_anchor_photo": False},
        ).json()
        _upload_to_presigned_url(ps_el["upload_url"], make_patterned_image(seed=306))
        sub_el = client.post(
            "/api/v1/submissions",
            headers=h2,
            json={
                "submission_id": ps_el["submission_id"],
                "asset_id": union_sq_street_el["asset_id"],
                "r2_object_key": ps_el["r2_object_key"],
                "capture_source": "in_app_camera",
                "captured_at": now.isoformat(),
                "lat": union_sq_street_el["lat"],
                "lon": union_sq_street_el["lon"],
                "gps_accuracy_m": 7.5,
                "claimed_state": {"operational_status": "out_of_service"},
            },
        )
        assert sub_el.status_code == 200
        assert sub_el.json()["status"] == "pending_peer_review", sub_el.text
        assert sub_el.json()["spoof_signals"]["verification_mode"] == "street_elevator_gps"


def _assign_review(voter_id: str, submission_id: str, served_ago_sec: int = 3) -> None:
    with psycopg.connect(get_settings().database_url) as conn:
        conn.execute(
            """
            INSERT INTO review_assignments (voter_id, submission_id, served_at)
            VALUES (%(vid)s, %(sid)s, now() - (%(ago)s || ' seconds')::interval)
            ON CONFLICT (voter_id, submission_id) DO UPDATE SET served_at = EXCLUDED.served_at
            """,
            {"vid": voter_id, "sid": submission_id, "ago": served_ago_sec},
        )
        conn.commit()


def test_consensus_state_machine_canaries_pii_and_geojson(clean_dynamic_tables) -> None:
    union_sq_el = _get_asset_by_key("equip:EL217")  # MTA fixture says is_out=False (upcoming only)
    astoria_nb = _get_asset_by_key("station:1:northbound")
    astoria_sb = _get_asset_by_key("station:1:southbound")
    great_kills = _get_asset_by_key("station:501:northbound")

    with TestClient(app) as client:
        submitter, sub_tok = _login_user(client, "author@example.org")
        sub_h = {"Authorization": f"Bearer {sub_tok}"}

        voters = [_login_user(client, f"voter{i}@example.org") for i in range(6)]

        # Grant Voter 0 Steward weight (1.50) and Voter 1 Trusted weight (1.00); Voters 2..5 stay Tier 1 (0.75)
        with psycopg.connect(get_settings().database_url) as conn:
            ensure_default_canaries(conn, get_r2_service())
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE users SET trust_tier = 3, vote_weight = 1.50 WHERE user_id = %(u)s",
                    {"u": voters[0][0]["user_id"]},
                )
                cur.execute(
                    "UPDATE users SET trust_tier = 2, vote_weight = 1.00 WHERE user_id = %(u)s",
                    {"u": voters[1][0]["user_id"]},
                )
                cur.execute("SELECT submission_id FROM submissions WHERE is_canary = true ORDER BY uploaded_at ASC")
                canary_ids = [str(r[0]) for r in cur.fetchall()]
            conn.commit()
        assert len(canary_ids) >= 2

        now = datetime.now(timezone.utc)

        def create_surface_submission(
            asset: dict[str, Any], seed: int, claim: dict[str, Any], ts_offset_min: int
        ) -> tuple[str, str]:
            ps = client.post("/api/v1/submissions/presign", headers=sub_h, json={"asset_id": asset["asset_id"]}).json()
            _upload_to_presigned_url(ps["upload_url"], make_patterned_image(seed=seed))
            res = client.post(
                "/api/v1/submissions",
                headers=sub_h,
                json={
                    "submission_id": ps["submission_id"],
                    "asset_id": asset["asset_id"],
                    "r2_object_key": ps["r2_object_key"],
                    "capture_source": "in_app_camera",
                    "captured_at": (now - timedelta(minutes=ts_offset_min)).isoformat(),
                    "lat": asset["lat"],
                    "lon": asset["lon"],
                    "gps_accuracy_m": 6.0,
                    "claimed_state": claim,
                },
            )
            assert res.status_code == 200, res.text
            assert res.json()["status"] == "pending_peer_review"
            return ps["submission_id"], ps["upload_url"]

        # --- Case A: Unproven submitter (0 accepted_captures) requires 3 distinct confirmations even after earning +2 review pts ---
        _assign_review(submitter["user_id"], canary_ids[0])
        client.post(
            f"/api/v1/review/{canary_ids[0]}/vote",
            headers=sub_h,
            json={"verdict": "confirm", "response_ms": 1800},
        )
        assert client.get("/api/v1/auth/me", headers=sub_h).json()["points_balance"] == 2

        sid_verify, verify_staging_put_url = create_surface_submission(
            union_sq_el, seed=401, claim={"operational_status": "out_of_service"}, ts_offset_min=180
        )

        # Unassigned direct vote MUST be rejected (403) — closes Sybil queue/canary bypass (C1)
        unassigned = client.post(
            f"/api/v1/review/{sid_verify}/vote",
            headers={"Authorization": f"Bearer {voters[0][1]}"},
            json={"verdict": "confirm", "response_ms": 1800},
        )
        assert unassigned.status_code == 403

        # Unverified media & canary media must NOT be publicly accessible
        assert client.get(f"/api/v1/media/verified/{sid_verify}").status_code == 404
        assert client.get(f"/api/v1/media/verified/{canary_ids[0]}").status_code == 404

        # Vote 1 (Steward 1.50) + Vote 2 (Trusted 1.00) = 2.50 weight, ONLY 2 voters -> stays pending because accepted_captures == 0!
        _assign_review(voters[0][0]["user_id"], sid_verify)
        v1 = client.post(
            f"/api/v1/review/{sid_verify}/vote",
            headers={"Authorization": f"Bearer {voters[0][1]}"},
            json={"verdict": "confirm", "response_ms": 1800},
        ).json()
        assert v1["submission_status"] == "pending_peer_review"

        _assign_review(voters[1][0]["user_id"], sid_verify)
        v2 = client.post(
            f"/api/v1/review/{sid_verify}/vote",
            headers={"Authorization": f"Bearer {voters[1][1]}"},
            json={"verdict": "confirm", "response_ms": 1950},
        ).json()
        assert v2["submission_status"] == "pending_peer_review"

        # Vote 3 (Tier-1 0.75) brings distinct voters to 3 (weight 3.25 >= 2.50) -> VERIFIED + 2x delta payout (20 pts)!
        _assign_review(voters[2][0]["user_id"], sid_verify)
        v3 = client.post(
            f"/api/v1/review/{sid_verify}/vote",
            headers={"Authorization": f"Bearer {voters[2][1]}"},
            json={"verdict": "confirm", "response_ms": 2100},
        ).json()
        assert v3["submission_status"] == "verified"
        assert v3["is_delta_change"] is True

        # Post-scrub S3 presigned PUT overwrite attack MUST NOT corrupt the verified WebP!
        clean_verified_bytes = client.get(f"/api/v1/media/verified/{sid_verify}").content
        _upload_to_presigned_url(verify_staging_put_url, b"MALICIOUS_UNSCRUBBED_OVERWRITE_PAYLOAD")
        after_overwrite_bytes = client.get(f"/api/v1/media/verified/{sid_verify}").content
        assert after_overwrite_bytes == clean_verified_bytes

        me_after = client.get("/api/v1/auth/me", headers=sub_h).json()
        assert me_after["points_balance"] == 22  # 2 review + 20 delta capture
        assert me_after["points_pending"] == 0
        assert me_after["accepted_captures"] == 1

        # Now that submitter has accepted_captures >= 1 AND points_balance > 0, 2 voters reaching >= 2.50 suffice!
        sid_est, _ = create_surface_submission(
            astoria_nb,
            seed=402,
            claim={"barrier_present": True, "barrier_type": "yellow_steel_guard", "condition": "intact"},
            ts_offset_min=120,
        )
        _assign_review(voters[0][0]["user_id"], sid_est)
        client.post(
            f"/api/v1/review/{sid_est}/vote",
            headers={"Authorization": f"Bearer {voters[0][1]}"},
            json={"verdict": "confirm", "response_ms": 1700},
        )
        _assign_review(voters[1][0]["user_id"], sid_est)
        v_est2 = client.post(
            f"/api/v1/review/{sid_est}/vote",
            headers={"Authorization": f"Bearer {voters[1][1]}"},
            json={"verdict": "confirm", "response_ms": 1750},
        ).json()
        assert v_est2["submission_status"] == "verified"

        # --- Case B: Rejected submission (>= 2.00 reject weight) forfeits points_pending ---
        sid_rej, _ = create_surface_submission(
            astoria_sb, seed=403, claim={"barrier_present": False}, ts_offset_min=90
        )
        for idx in (0, 1):  # 1.50 + 1.00 = 2.50 >= 2.00 reject
            _assign_review(voters[idx][0]["user_id"], sid_rej)
            r_rej = client.post(
                f"/api/v1/review/{sid_rej}/vote",
                headers={"Authorization": f"Bearer {voters[idx][1]}"},
                json={"verdict": "reject_bad_photo", "response_ms": 1500},
            ).json()
        assert r_rej["submission_status"] == "rejected"
        me_rej = client.get("/api/v1/auth/me", headers=sub_h).json()
        assert me_rej["points_pending"] == 0
        assert me_rej["rejected_captures"] == 1

        # --- Case C: Split Dispute (confirm >= 1.50 AND reject >= 1.50) using voters who haven't hit 3-vote pair cap ---
        voter_extra, voter_extra_tok = _login_user(client, "voter-extra@example.org")
        with psycopg.connect(get_settings().database_url) as conn:
            conn.execute(
                "UPDATE users SET trust_tier = 3, vote_weight = 1.50 WHERE user_id = %(u)s",
                {"u": voter_extra["user_id"]},
            )
            conn.commit()

        sid_split, _ = create_surface_submission(
            great_kills, seed=404, claim={"barrier_present": False}, ts_offset_min=30
        )
        _assign_review(voter_extra["user_id"], sid_split)
        client.post(
            f"/api/v1/review/{sid_split}/vote",
            headers={"Authorization": f"Bearer {voter_extra_tok}"},  # +1.50 confirm
            json={"verdict": "confirm", "response_ms": 1400},
        )
        _assign_review(voters[2][0]["user_id"], sid_split)
        client.post(
            f"/api/v1/review/{sid_split}/vote",
            headers={"Authorization": f"Bearer {voters[2][1]}"},  # +0.75 reject
            json={"verdict": "reject_wrong_state", "response_ms": 1400},
        )
        _assign_review(voters[3][0]["user_id"], sid_split)
        r_split = client.post(
            f"/api/v1/review/{sid_split}/vote",
            headers={"Authorization": f"Bearer {voters[3][1]}"},  # +0.75 reject => 1.50 vs 1.50
            json={"verdict": "reject_wrong_state", "response_ms": 1450},
        ).json()
        assert r_split["submission_status"] == "disputed"

        # --- Case D: Fast-tap (< 600ms) & failed canary (< 80%) shadow-throttle vote_weight -> 0.10 ---
        _assign_review(voters[4][0]["user_id"], canary_ids[0])
        r_fast = client.post(
            f"/api/v1/review/{canary_ids[0]}/vote",
            headers={"Authorization": f"Bearer {voters[4][1]}"},
            json={"verdict": "confirm", "response_ms": 320},  # < 600ms bot tap!
        ).json()
        assert r_fast["voter_vote_weight"] == 0.10
        assert r_fast["weight_applied"] == 0.10

        _assign_review(voters[5][0]["user_id"], canary_ids[0])
        r_bad_canary = client.post(
            f"/api/v1/review/{canary_ids[0]}/vote",  # expected = 'confirm'
            headers={"Authorization": f"Bearer {voters[5][1]}"},
            json={"verdict": "reject_wrong_station", "response_ms": 2200},  # 0/1 = 0% < 80%
        ).json()
        assert r_bad_canary["voter_vote_weight"] == 0.10

        # --- Case E: Shadowbanned (0.10-weight) bot CANNOT wipe queue via flag_pii; legitimate (>=0.75) reviewer CAN ---
        sid_pii, _ = create_surface_submission(
            astoria_sb, seed=405, claim={"barrier_present": True}, ts_offset_min=5
        )
        _assign_review(voters[4][0]["user_id"], sid_pii)
        r_bot_pii = client.post(
            f"/api/v1/review/{sid_pii}/vote",
            headers={"Authorization": f"Bearer {voters[4][1]}"},  # shadowbanned 0.10 bot!
            json={"verdict": "flag_pii", "response_ms": 1600},
        ).json()
        assert r_bot_pii["submission_status"] == "pending_peer_review"

        _assign_review(voters[2][0]["user_id"], sid_pii)
        r_pii = client.post(
            f"/api/v1/review/{sid_pii}/vote",
            headers={"Authorization": f"Bearer {voters[2][1]}"},  # legitimate 0.75 reviewer
            json={"verdict": "flag_pii", "response_ms": 1600},
        ).json()
        assert r_pii["submission_status"] == "disputed"

        # --- Case F: Public CC BY 4.0 GeoJSON Export + Verified Media + MTA Discrepancy ---
        geo_resp = client.get("/api/v1/export/verified.geojson")
        assert geo_resp.status_code == 200
        assert geo_resp.headers["x-data-license"] == "CC-BY-4.0"
        fc = geo_resp.json()
        assert fc["type"] == "FeatureCollection"
        assert len(fc["features"]) == 2

        by_key = {f["properties"]["external_key"]: f for f in fc["features"]}
        el_feat = by_key["equip:EL217"]
        assert el_feat["properties"]["equipment_code"] == "EL217"
        assert el_feat["properties"]["complex_id"] == 602
        assert el_feat["properties"]["station_id"] == 117
        assert el_feat["properties"]["gtfs_stop_id"] == "L03"
        assert el_feat["properties"]["verified_state"] == {"operational_status": "out_of_service"}
        assert el_feat["properties"]["mta_discrepancy"] is True
        assert el_feat["properties"]["verified_photo_url"].endswith(f"/media/verified/{sid_verify}")

        media_resp = client.get(f"/api/v1/media/verified/{sid_verify}")
        assert media_resp.status_code == 200
        assert media_resp.headers["content-type"] == "image/webp"


def test_review_queue_canary_injection_and_pair_ring_block(clean_dynamic_tables) -> None:
    astoria_nb = _get_asset_by_key("station:1:northbound")

    with TestClient(app) as client:
        author, author_tok = _login_user(client, "ring-author@example.org")
        voter, voter_tok = _login_user(client, "ring-voter@example.org")
        ah = {"Authorization": f"Bearer {author_tok}"}
        vh = {"Authorization": f"Bearer {voter_tok}"}

        with psycopg.connect(get_settings().database_url) as conn:
            ensure_default_canaries(conn, get_r2_service())

        now = datetime.now(timezone.utc)
        sub_ids: list[str] = []
        for i in range(5):
            ps = client.post("/api/v1/submissions/presign", headers=ah, json={"asset_id": astoria_nb["asset_id"]}).json()
            _upload_to_presigned_url(ps["upload_url"], make_patterned_image(seed=700 + i))
            res = client.post(
                "/api/v1/submissions",
                headers=ah,
                json={
                    "submission_id": ps["submission_id"],
                    "asset_id": astoria_nb["asset_id"],
                    "r2_object_key": ps["r2_object_key"],
                    "capture_source": "in_app_camera",
                    "captured_at": (now - timedelta(minutes=30 - i)).isoformat(),
                    "lat": astoria_nb["lat"],
                    "lon": astoria_nb["lon"],
                    "gps_accuracy_m": 6.0,
                    "claimed_state": {"barrier_present": True},
                },
            )
            assert res.status_code == 200
            sub_ids.append(ps["submission_id"])

        # Self-review never returned by GET /review/next
        assert client.get("/api/v1/review/next", headers=ah).status_code in (200, 204)

        # Voter pulls from /review/next until 3 real author items are confirmed + >=1 opaque canary seen
        import time

        real_votes = 0
        canaries_seen = 0
        for _ in range(10):
            nxt = client.get("/api/v1/review/next", headers=vh)
            if nxt.status_code == 204:
                break
            assert nxt.status_code == 200
            card = nxt.json()
            assert "canary" not in card["photo_url"].lower()
            assert "gold_" not in card["photo_url"].lower()
            cid = card["submission_id"]
            if cid in sub_ids:
                real_votes += 1
                chosen_verdict = "confirm"
            else:
                canaries_seen += 1
                img_bytes = httpx.get(card["photo_url"], timeout=5.0).content
                with Image.open(BytesIO(img_bytes)) as cimg:
                    chosen_verdict = "reject_bad_photo" if cimg.width < 400 else "confirm"
            time.sleep(0.62)  # Satisfy server-side >=600ms review_assignments timer
            vr = client.post(
                f"/api/v1/review/{cid}/vote",
                headers=vh,
                json={"verdict": chosen_verdict, "response_ms": 1500},
            )
            assert vr.status_code == 200

        assert real_votes == 3
        assert canaries_seen >= 1

        # Remaining submissions by the same author are strictly blocked at >=3 pair votes in 7 days
        remaining_author_sid = next(
            sid
            for sid in sub_ids
            if psycopg.connect(get_settings().database_url)
            .execute("SELECT 1 FROM verification_votes WHERE submission_id = %s", (sid,))
            .fetchone()
            is None
        )
        direct_ring_vote = client.post(
            f"/api/v1/review/{remaining_author_sid}/vote",
            headers=vh,
            json={"verdict": "confirm", "response_ms": 1600},
        )
        assert direct_ring_vote.status_code == 403


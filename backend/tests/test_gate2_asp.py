from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from typing import Any
from zoneinfo import ZoneInfo

import cv2
import httpx
import numpy as np
import psycopg
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.api.v1 import assets as assets_api
from app.config import get_settings
from app.main import app
from app.services import antifraud, pii_scrubber
from app.services.asp_calendar import get_asp_calendar_service
from app.services.canaries import ensure_default_canaries
from app.services.r2 import get_r2_service
from app.services.sweep_nyc import SweepNycService
from etl.sync_asp import run_asp_sync
from tests.conftest import make_patterned_image

NYC_TZ = ZoneInfo("America/New_York")


def _ensure_asp_fixture() -> None:
    run_asp_sync(get_settings().database_url, use_fixture=True)


def _login_user(client: TestClient, email: str) -> tuple[dict[str, Any], str]:
    r1 = client.post("/api/v1/auth/magic-link", json={"email": email, "preferred_locale": "en"})
    assert r1.status_code == 200, r1.text
    r2 = client.post("/api/v1/auth/verify", json={"token": r1.json()["dev_token"]})
    assert r2.status_code == 200, r2.text
    data = r2.json()
    return data["user"], data["access_token"]


def _upload_raw(put_url: str, raw_bytes: bytes) -> None:
    resp = httpx.put(put_url, content=raw_bytes, headers={"Content-Type": "image/webp"}, timeout=10.0)
    assert resp.status_code in (200, 204), f"S3 PUT failed: {resp.status_code} {resp.text}"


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


def _make_ny_car_plate_jpeg(
    img_w: int = 640,
    img_h: int = 480,
    plate_w: int = 140,
    plate_h: int = 65,
    cx: int | None = None,
    cy: int | None = None,
) -> bytes:
    """Create a synthetic rear-bumper image containing a NY gold license plate + EXIF metadata."""
    img = np.full((img_h, img_w, 3), (45, 48, 52), dtype=np.uint8)
    pcx = cx if cx is not None else img_w // 2
    pcy = cy if cy is not None else int(img_h * 0.6)
    cv2.rectangle(
        img,
        (max(0, pcx - plate_w * 2), max(0, pcy - plate_h * 2)),
        (min(img_w - 1, pcx + plate_w * 2), min(img_h - 1, pcy + plate_h * 2)),
        (65, 70, 80),
        -1,
    )
    x0, y0 = pcx - plate_w // 2, pcy - plate_h // 2
    x1, y1 = pcx + plate_w // 2, pcy + plate_h // 2
    cv2.rectangle(img, (x0, y0), (x1, y1), (245, 200, 45), -1)
    cv2.rectangle(img, (x0, y0), (x1, y1), (15, 25, 65), 2)
    cv2.rectangle(img, (x0 + 2, y0 + 2), (x1 - 2, y0 + max(5, plate_h // 5)), (20, 40, 110), -1)
    scale = max(0.35, plate_w / 160.0)
    cv2.putText(img, "ABC-1234", (x0 + 4, y1 - max(4, plate_h // 5)), cv2.FONT_HERSHEY_SIMPLEX, scale, (15, 25, 65), 2)
    pil = Image.fromarray(img, mode="RGB")
    exif = Image.Exif()
    exif[0x010F] = "Apple"
    exif[0x013B] = "Driver Plate PII"
    buf = BytesIO()
    pil.save(buf, format="JPEG", quality=92, exif=exif.tobytes())
    return buf.getvalue()


def _get_asp_asset_by_order_or_key(order_number: str | None = None, external_key: str | None = None) -> dict[str, Any]:
    with psycopg.connect(get_settings().database_url) as conn:
        with conn.cursor() as cur:
            if external_key:
                cur.execute(
                    """
                    SELECT asset_id, kind::text, external_key, cscl_physical_id,
                           ST_Y(geom::geometry) AS lat, ST_X(geom::geometry) AS lon, official_meta
                    FROM canonical_assets
                    WHERE external_key = %(ek)s
                    """,
                    {"ek": external_key},
                )
            else:
                cur.execute(
                    """
                    SELECT asset_id, kind::text, external_key, cscl_physical_id,
                           ST_Y(geom::geometry) AS lat, ST_X(geom::geometry) AS lon, official_meta
                    FROM canonical_assets
                    WHERE kind = 'asp_sign_pole' AND official_meta->>'order_number' = %(ord)s
                    LIMIT 1
                    """,
                    {"ord": order_number},
                )
            row = cur.fetchone()
            assert row is not None
            return {
                "asset_id": str(row[0]),
                "kind": row[1],
                "external_key": row[2],
                "cscl_physical_id": row[3],
                "lat": float(row[4]),
                "lon": float(row[5]),
                "official_meta": row[6],
            }


def test_real_onnx_license_plate_detector_blurs_closeup_and_wide_1600x1200_plates() -> None:
    assert pii_scrubber._PLATE_NET is not None

    # 1. Standard 640x480 close-up plate
    raw_car = _make_ny_car_plate_jpeg(640, 480, 140, 65, 320, 290)
    before_arr = np.asarray(Image.open(BytesIO(raw_car)).convert("RGB"))
    before_plate_roi = before_arr[262:318, 255:385]

    scrubbed = pii_scrubber.scrub_and_transcode_image(raw_car)
    assert scrubbed.plates_blurred >= 1
    assert len(scrubbed.webp_sha256) == 64
    assert len(scrubbed.webp_bytes) <= 180 * 1024

    with Image.open(BytesIO(scrubbed.webp_bytes)) as after:
        assert after.format == "WEBP"
        assert len(after.getexif()) == 0
        after_arr = np.asarray(after.convert("RGB"))
        after_plate_roi = after_arr[262:318, 255:385]
        before_edges = float(np.std(cv2.Laplacian(before_plate_roi, cv2.CV_64F)))
        after_edges = float(np.std(cv2.Laplacian(after_plate_roi, cv2.CV_64F)))
        assert after_edges < before_edges * 0.45

    # 2. Regression C3: Wide-angle 1600x1200 curb shot with small distant 90x45 & 64x32 plates
    for pw, ph in ((90, 45), (64, 32)):
        wide_car = _make_ny_car_plate_jpeg(1600, 1200, pw, ph, 340, 740)
        wide_scrubbed = pii_scrubber.scrub_and_transcode_image(wide_car)
        assert wide_scrubbed.plates_blurred >= 1, f"Failed to detect {pw}x{ph} plate in 1600x1200 shot"


def test_dot_ics_asp_calendar_suspensions_and_api() -> None:
    cal = get_asp_calendar_service()
    xmas = cal.get_day_status(date(2026, 12, 25))
    assert xmas["status"] == "SUSPENDED"
    assert xmas["meters_in_effect"] is False
    assert xmas["is_major_legal_holiday"] is True
    assert "Christmas" in xmas["reason_en"]
    assert xmas["reason_es"] == "Navidad"

    vet = cal.get_day_status(date(2026, 11, 11))
    assert vet["status"] == "SUSPENDED"
    assert vet["meters_in_effect"] is True
    assert vet["is_major_legal_holiday"] is False

    sunday = cal.get_day_status(date(2026, 12, 20))
    assert sunday["status"] == "NOT_IN_EFFECT"
    assert sunday["meters_in_effect"] is False

    tue_regular = cal.get_day_status(date(2026, 12, 15))
    assert tue_regular["status"] == "IN_EFFECT"
    assert tue_regular["meters_in_effect"] is True

    with TestClient(app) as client:
        r = client.get("/api/v1/asp/calendar?days=7")
        assert r.status_code == 200
        body = r.json()
        assert len(body["days"]) == 7
        assert body["today"]["date"] == body["days"][0]["date"]


def test_balanced_canaries_module_isolation_and_sweep_cache_no_poisoning(clean_dynamic_tables, monkeypatch) -> None:
    _ensure_asp_fixture()
    with TestClient(app) as client:
        with psycopg.connect(get_settings().database_url) as conn:
            ensure_default_canaries(conn, get_r2_service())
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT a.kind::text, COUNT(*)
                    FROM submissions s
                    JOIN canonical_assets a ON a.asset_id = s.asset_id
                    WHERE s.is_canary = true
                    GROUP BY a.kind
                    """
                )
                counts = {r[0]: int(r[1]) for r in cur.fetchall()}

        # Regression H2: both Transit and ASP modules have dedicated schema-valid canaries
        transit_c = sum(counts.get(k, 0) for k in ("subway_platform_barrier", "elevator_escalator", "subway_entrance"))
        asp_c = sum(counts.get(k, 0) for k in ("asp_sign_pole", "asp_blockface"))
        assert transit_c == 6
        assert asp_c == 4

        # Module-filtered /review/next MUST NEVER serve a cross-module canary
        _v, vtok = _login_user(client, "canary-iso-voter@nyc.example")
        hdr = {"Authorization": f"Bearer {vtok}"}
        for _ in range(4):
            r_asp = client.get("/api/v1/review/next?module=asp", headers=hdr)
            if r_asp.status_code == 200:
                assert r_asp.json()["asset_kind"] in ("asp_sign_pole", "asp_blockface")
            r_tr = client.get("/api/v1/review/next?module=transit", headers=hdr)
            if r_tr.status_code == 200:
                assert r_tr.json()["asset_kind"] in ("subway_platform_barrier", "elevator_escalator", "subway_entrance")

    # Regression H3: SweepNycService per-physical_id cache does NOT poison neighborhood B with neighborhood A
    svc = SweepNycService()
    monkeypatch.setattr(get_settings(), "sweep_nyc_feed_url", "https://example.invalid/sweep.json")
    calls: list[str] = []

    class _FakeResp:
        def __init__(self, payload: list[dict[str, Any]]):
            self._payload = payload

        def raise_for_status(self) -> None:
            pass

        def json(self) -> list[dict[str, Any]]:
            return self._payload

    class _FakeClient:
        def __init__(self, **_kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, _url: str, params: dict[str, Any]):
            where = params.get("$where", "")
            calls.append(where)
            if "'41021'" in where:
                return _FakeResp([{"physical_id": "41021", "date_visited": "2026-12-15T12:14:22.000", "cscl_version": "26C"}])
            if "'52814'" in where:
                return _FakeResp([{"physical_id": "52814", "date_visited": "2026-12-15T09:12:41.000", "cscl_version": "26C"}])
            return _FakeResp([])

    monkeypatch.setattr("app.services.sweep_nyc.httpx.Client", _FakeClient)
    m1 = svc.get_sweeps_map(physical_ids=[41021])
    m2 = svc.get_sweeps_map(physical_ids=[52814])
    m3 = svc.get_sweeps_map(physical_ids=[41021, 52814])
    assert 41021 in m1 and 52814 in m2
    assert 41021 in m3 and 52814 in m3
    assert len(calls) == 2  # Both served from merged per-ID cache on m3!


def test_ticket_shield_two_shot_quorum_hardening_and_pii_revocation(clean_dynamic_tables) -> None:
    _ensure_asp_fixture()
    pole = _get_asp_asset_by_order_or_key(order_number="S-406941")

    with TestClient(app) as client:
        with psycopg.connect(get_settings().database_url) as conn:
            ensure_default_canaries(conn, get_r2_service())

        _user, tok = _login_user(client, "shield-driver@nyc.example")
        hdr = {"Authorization": f"Bearer {tok}"}

        # 1. Missing 2nd wide-context anchor photo -> auto_rejected
        p_miss = client.post(
            "/api/v1/submissions/presign",
            json={"asset_id": pole["asset_id"], "needs_anchor_photo": False},
            headers=hdr,
        ).json()
        assert p_miss["anchor_upload_url"] is not None
        _upload_raw(p_miss["upload_url"], make_patterned_image(seed=701))
        r_miss = client.post(
            "/api/v1/submissions",
            json={
                "submission_id": p_miss["submission_id"],
                "asset_id": pole["asset_id"],
                "r2_object_key": p_miss["r2_object_key"],
                "r2_anchor_key": None,
                "capture_source": "in_app_camera",
                "captured_at": datetime.now(timezone.utc).isoformat(),
                "lat": pole["lat"],
                "lon": pole["lon"],
                "gps_accuracy_m": 6.0,
                "claimed_state": {"discrepancy_type": "missing_sign"},
            },
            headers=hdr,
        )
        assert r_miss.json()["status"] == "auto_rejected"
        assert "missing_sign_context_photo" in r_miss.json()["spoof_signals"]["reasons"]

        # 2. Regression M1: Identical photo uploaded as both Shot 1 & Shot 2 -> auto_rejected
        same_img = make_patterned_image(seed=702)
        p_same = client.post(
            "/api/v1/submissions/presign",
            json={"asset_id": pole["asset_id"], "needs_anchor_photo": True},
            headers=hdr,
        ).json()
        _upload_raw(p_same["upload_url"], same_img)
        _upload_raw(p_same["anchor_upload_url"], same_img)
        r_same = client.post(
            "/api/v1/submissions",
            json={
                "submission_id": p_same["submission_id"],
                "asset_id": pole["asset_id"],
                "r2_object_key": p_same["r2_object_key"],
                "r2_anchor_key": p_same["r2_anchor_key"],
                "capture_source": "in_app_camera",
                "captured_at": datetime.now(timezone.utc).isoformat(),
                "lat": pole["lat"],
                "lon": pole["lon"],
                "gps_accuracy_m": 6.0,
                "claimed_state": {"discrepancy_type": "missing_sign"},
            },
            headers=hdr,
        )
        assert r_same.json()["status"] == "auto_rejected"
        assert "duplicate_primary_and_anchor_photo" in r_same.json()["spoof_signals"]["reasons"]

        # 3. Outside 25m tight sign geofence (~60m away) -> auto_rejected
        p_far = client.post(
            "/api/v1/submissions/presign",
            json={"asset_id": pole["asset_id"], "needs_anchor_photo": True},
            headers=hdr,
        ).json()
        _upload_raw(p_far["upload_url"], make_patterned_image(seed=703))
        _upload_raw(p_far["anchor_upload_url"], make_patterned_image(seed=704))
        r_far = client.post(
            "/api/v1/submissions",
            json={
                "submission_id": p_far["submission_id"],
                "asset_id": pole["asset_id"],
                "r2_object_key": p_far["r2_object_key"],
                "r2_anchor_key": p_far["r2_anchor_key"],
                "capture_source": "in_app_camera",
                "captured_at": datetime.now(timezone.utc).isoformat(),
                "lat": pole["lat"] + 0.0006,
                "lon": pole["lon"],
                "gps_accuracy_m": 6.0,
                "claimed_state": {"discrepancy_type": "missing_sign"},
            },
            headers=hdr,
        )
        assert r_far.json()["status"] == "auto_rejected"
        assert "outside_surface_geofence" in r_far.json()["spoof_signals"]["reasons"]

        # 4. Valid 2-shot submission (synthetic NY car plate in wide anchor)
        p_ok = client.post(
            "/api/v1/submissions/presign",
            json={"asset_id": pole["asset_id"], "needs_anchor_photo": True},
            headers=hdr,
        ).json()
        _upload_raw(p_ok["upload_url"], make_patterned_image(seed=705))
        _upload_raw(p_ok["anchor_upload_url"], _make_ny_car_plate_jpeg())
        r_ok = client.post(
            "/api/v1/submissions",
            json={
                "submission_id": p_ok["submission_id"],
                "asset_id": pole["asset_id"],
                "r2_object_key": p_ok["r2_object_key"],
                "r2_anchor_key": p_ok["r2_anchor_key"],
                "capture_source": "in_app_camera",
                "captured_at": datetime.now(timezone.utc).isoformat(),
                "lat": pole["lat"],
                "lon": pole["lon"],
                "gps_accuracy_m": 5.0,
                "claimed_state": {
                    "discrepancy_type": "missing_sign",
                    "observed_schedule_note": "Pole bent; broom plaque missing",
                },
            },
            headers=hdr,
        )
        assert r_ok.status_code == 200, r_ok.text
        sub_out = r_ok.json()
        assert sub_out["status"] == "pending_peer_review"
        assert sub_out["spoof_signals"]["plates_blurred_anchor"] >= 1

        # Ticket Shield MUST return 404 before peer-review quorum completes!
        assert client.get(f"/api/v1/export/ticket-shield/{pole['asset_id']}").status_code == 404

        # Regression C1: Unassigned direct vote MUST return 403!
        sub_id = sub_out["submission_id"]
        rev0, rtok0 = _login_user(client, "shield-rev-0@nyc.example")
        r_unassigned = client.post(
            f"/api/v1/review/{sub_id}/vote",
            json={"verdict": "confirm", "response_ms": 1400},
            headers={"Authorization": f"Bearer {rtok0}"},
        )
        assert r_unassigned.status_code == 403

        # 5. Complete 4 assigned Tier-1 peer confirmations
        reviewers = [(rev0, rtok0)] + [_login_user(client, f"shield-rev-{i}@nyc.example") for i in range(1, 4)]
        last_status = "pending_peer_review"
        for rev_user, rtok in reviewers:
            _assign_review(rev_user["user_id"], sub_id)
            rv = client.post(
                f"/api/v1/review/{sub_id}/vote",
                json={"verdict": "confirm", "response_ms": 1400},
                headers={"Authorization": f"Bearer {rtok}"},
            )
            assert rv.status_code == 200, rv.text
            last_status = rv.json()["submission_status"]
        assert last_status == "verified"

        # 6. Ticket Shield dossier includes server_received_at, WebP SHA-256 digests & HMAC attestation!
        ts_resp = client.get(f"/api/v1/export/ticket-shield/{pole['asset_id']}")
        assert ts_resp.status_code == 200, ts_resp.text
        dossier = ts_resp.json()
        assert dossier["license"] == "CC-BY-4.0"
        assert len(dossier["integrity_sha256"]) == 64
        assert len(dossier["attestation_hmac_sha256"]) == 64
        assert len(dossier["evidence"]["primary_photo_sha256"]) == 64
        assert len(dossier["evidence"]["anchor_photo_sha256"]) == 64
        assert dossier["evidence"]["server_received_at"]
        assert "server_received_at" in dossier["legal_notice_en"]
        assert dossier["asset"]["dot_order_number"] == "S-406941"
        assert dossier["evidence"]["confirm_voters"] == 4

        # Both primary & anchor verified media return 200 image/webp with tight cache header
        m1 = client.get(f"/api/v1/media/verified/{sub_id}")
        m2 = client.get(f"/api/v1/media/verified/{sub_id}?shot=anchor")
        assert m1.status_code == 200 and "max-age=30" in m1.headers["cache-control"]
        assert m2.status_code == 200 and m2.headers["content-type"] == "image/webp"

        # 7. Regression C3: Steward PII revocation purges R2 objects, scrubs note & rolls back canonical_assets!
        steward, stok = _login_user(client, "steward-asp@nyc.example")
        with psycopg.connect(get_settings().database_url) as conn:
            conn.execute("UPDATE users SET trust_tier = 3 WHERE user_id = %s", (steward["user_id"],))
            conn.commit()
        red = client.post(
            f"/api/v1/review/{sub_id}/redact-pii",
            headers={"Authorization": f"Bearer {stok}"},
        )
        assert red.status_code == 200
        assert client.get(f"/api/v1/export/ticket-shield/{pole['asset_id']}").status_code == 404
        assert client.get(f"/api/v1/media/verified/{sub_id}").status_code == 404
        # Confirm R2 objects were actually deleted from storage (not just HTTP-hidden)
        with pytest.raises(FileNotFoundError):
            get_r2_service().get_bounded_bytes(p_ok["r2_object_key"])
        with pytest.raises(FileNotFoundError):
            get_r2_service().get_bounded_bytes(p_ok["r2_anchor_key"])
        # Confirm observed_schedule_note & dot_sign_discrepancy no longer appear on public GeoJSON
        geo_after = client.get("/api/v1/export/verified.geojson?module=asp").json()
        assert all(f["properties"]["asset_id"] != pole["asset_id"] for f in geo_after["features"])


def test_corridor_broom_radar_anti_sybil_and_ghost_broom_audit(clean_dynamic_tables, monkeypatch) -> None:
    _ensure_asp_fixture()
    bf1 = _get_asp_asset_by_order_or_key(external_key="blockface:41021:E")  # Clinton St South (FT northbound)
    bf2 = _get_asp_asset_by_order_or_key(external_key="blockface:41022:E")  # Clinton St Mid (downstream north)
    bf3 = _get_asp_asset_by_order_or_key(external_key="blockface:41023:E")  # Clinton St North (further downstream)

    # Tuesday Dec 15 2026: Clinton St window is TUE 11:30–13:00 (IN EFFECT)
    tue_window_utc = datetime(2026, 12, 15, 11, 48, 0, tzinfo=NYC_TZ).astimezone(timezone.utc)
    tue_offhours_utc = datetime(2026, 12, 15, 8, 0, 0, tzinfo=NYC_TZ).astimezone(timezone.utc)
    xmas_holiday_utc = datetime(2026, 12, 25, 11, 48, 0, tzinfo=NYC_TZ).astimezone(timezone.utc)
    tue_audit_utc = datetime(2026, 12, 15, 13, 25, 0, tzinfo=NYC_TZ).astimezone(timezone.utc)

    with TestClient(app) as client:
        _u, tok = _login_user(client, "radar-driver@nyc.example")
        hdr = {"Authorization": f"Bearer {tok}"}
        orig_eval = antifraud.evaluate_submission

        # 1. Regression C2: Backdated broom_sighting (>10m lag) -> auto_rejected
        p_lag = client.post("/api/v1/submissions/presign", json={"asset_id": bf1["asset_id"]}, headers=hdr).json()
        _upload_raw(p_lag["upload_url"], make_patterned_image(seed=800))
        monkeypatch.setattr(
            "app.api.v1.submissions.evaluate_submission",
            lambda **kw: orig_eval(**{**kw, "now": tue_window_utc + timedelta(minutes=20)}),
        )
        r_lag = client.post(
            "/api/v1/submissions",
            json={
                "submission_id": p_lag["submission_id"],
                "asset_id": bf1["asset_id"],
                "r2_object_key": p_lag["r2_object_key"],
                "capture_source": "in_app_camera",
                "captured_at": tue_window_utc.isoformat(),
                "lat": bf1["lat"],
                "lon": bf1["lon"],
                "gps_accuracy_m": 6.0,
                "claimed_state": {"mode": "broom_sighting", "curb_verdict": "broom_spotted"},
            },
            headers=hdr,
        )
        assert r_lag.json()["status"] == "auto_rejected"
        assert "asp_sighting_upload_lag_exceeded" in r_lag.json()["spoof_signals"]["reasons"]

        # 2. Off-hours & Holiday -> auto_rejected
        p_off = client.post("/api/v1/submissions/presign", json={"asset_id": bf1["asset_id"]}, headers=hdr).json()
        _upload_raw(p_off["upload_url"], make_patterned_image(seed=801))
        monkeypatch.setattr(
            "app.api.v1.submissions.evaluate_submission",
            lambda **kw: orig_eval(**{**kw, "now": tue_offhours_utc}),
        )
        r_off = client.post(
            "/api/v1/submissions",
            json={
                "submission_id": p_off["submission_id"],
                "asset_id": bf1["asset_id"],
                "r2_object_key": p_off["r2_object_key"],
                "capture_source": "in_app_camera",
                "captured_at": tue_offhours_utc.isoformat(),
                "lat": bf1["lat"],
                "lon": bf1["lon"],
                "gps_accuracy_m": 6.0,
                "claimed_state": {"mode": "broom_sighting", "curb_verdict": "broom_spotted"},
            },
            headers=hdr,
        )
        assert "outside_asp_sighting_window" in r_off.json()["spoof_signals"]["reasons"]

        p_hol = client.post("/api/v1/submissions/presign", json={"asset_id": bf1["asset_id"]}, headers=hdr).json()
        _upload_raw(p_hol["upload_url"], make_patterned_image(seed=802))
        monkeypatch.setattr(
            "app.api.v1.submissions.evaluate_submission",
            lambda **kw: orig_eval(**{**kw, "now": xmas_holiday_utc}),
        )
        r_hol = client.post(
            "/api/v1/submissions",
            json={
                "submission_id": p_hol["submission_id"],
                "asset_id": bf1["asset_id"],
                "r2_object_key": p_hol["r2_object_key"],
                "capture_source": "in_app_camera",
                "captured_at": xmas_holiday_utc.isoformat(),
                "lat": bf1["lat"],
                "lon": bf1["lon"],
                "gps_accuracy_m": 6.0,
                "claimed_state": {"mode": "broom_sighting", "curb_verdict": "broom_spotted"},
            },
            headers=hdr,
        )
        assert "asp_suspended_holiday" in r_hol.json()["spoof_signals"]["reasons"]

        # 3. Regression H1: TWO unreviewed 0-point Tier-1 Sybils on Block 2 MUST stay 'unconfirmed'
        #    and MUST NOT flip Block 2 to 'broom_passed_hold'!
        monkeypatch.setattr(
            "app.api.v1.submissions.evaluate_submission",
            lambda **kw: orig_eval(**{**kw, "now": tue_window_utc}),
        )
        _syb2, syb2_tok = _login_user(client, "sybil-radar-2@nyc.example")
        sids_radar: list[str] = []
        for idx, thdr in enumerate((hdr, {"Authorization": f"Bearer {syb2_tok}"})):
            pw = client.post("/api/v1/submissions/presign", json={"asset_id": bf2["asset_id"]}, headers=thdr).json()
            _upload_raw(pw["upload_url"], make_patterned_image(seed=803 + idx))
            rw = client.post(
                "/api/v1/submissions",
                json={
                    "submission_id": pw["submission_id"],
                    "asset_id": bf2["asset_id"],
                    "r2_object_key": pw["r2_object_key"],
                    "capture_source": "in_app_camera",
                    "captured_at": tue_window_utc.isoformat(),
                    "lat": bf2["lat"],
                    "lon": bf2["lon"],
                    "gps_accuracy_m": 6.0,
                    "claimed_state": {"mode": "broom_sighting", "curb_verdict": "broom_spotted"},
                },
                headers=thdr,
            )
            assert rw.json()["status"] == "pending_peer_review"
            sids_radar.append(pw["submission_id"])

        # Photo MUST remain private while pending
        assert client.get(f"/api/v1/media/verified/{sids_radar[0]}").status_code == 404

        monkeypatch.setattr(assets_api, "_now_utc", lambda: tue_window_utc)
        nearby = client.get(
            f"/api/v1/assets/nearby?lat={bf2['lat']}&lon={bf2['lon']}&radius_m=600&module=asp"
        ).json()
        by_key = {a["external_key"]: a for a in nearby}

        # Still 'unconfirmed' and phase remains 'window_active' (not hijacked by 0-pt Sybils!)
        assert by_key["blockface:41022:E"]["asp_live"]["corridor_radar"]["confidence"] == "unconfirmed"
        assert by_key["blockface:41022:E"]["asp_live"]["phase"] == "window_active"
        # Downstream Block 3 receives upstream radar; Upstream Block 1 (against FT) does NOT!
        assert by_key["blockface:41023:E"]["asp_live"]["corridor_radar"]["source_blockface_key"] == "blockface:41022:E"
        assert by_key["blockface:41021:E"]["asp_live"]["corridor_radar"] is None

        # Once peer-verified (4 assigned reviewers), Block 2 upgrades to 'verified' + 'broom_passed_hold'
        # AND regression H4: broom_sighting does NOT trigger is_delta_change (won't steal 6h audit cooldown!)
        last_rv = None
        for i in range(4):
            rv_u, rtok = _login_user(client, f"radar-ver-{i}@nyc.example")
            _assign_review(rv_u["user_id"], sids_radar[0])
            last_rv = client.post(
                f"/api/v1/review/{sids_radar[0]}/vote",
                json={"verdict": "confirm", "response_ms": 1300},
                headers={"Authorization": f"Bearer {rtok}"},
            ).json()
        assert last_rv["submission_status"] == "verified"
        assert last_rv["is_delta_change"] is False

        nearby_ver = client.get(
            f"/api/v1/assets/nearby?lat={bf2['lat']}&lon={bf2['lon']}&radius_m=600&module=asp"
        ).json()
        bf2_ver = next(a for a in nearby_ver if a["external_key"] == "blockface:41022:E")
        assert bf2_ver["asp_live"]["corridor_radar"]["confidence"] == "verified"
        assert bf2_ver["asp_live"]["phase"] == "broom_passed_hold"

        # 4. Post-window Ghost Broom Audit (13:25 Tue on 41021, matching sweep_nyc_sample.json 2026-12-15 visit)
        p_aud = client.post("/api/v1/submissions/presign", json={"asset_id": bf1["asset_id"]}, headers=hdr).json()
        _upload_raw(p_aud["upload_url"], make_patterned_image(seed=810))
        monkeypatch.setattr(
            "app.api.v1.submissions.evaluate_submission",
            lambda **kw: orig_eval(**{**kw, "now": tue_audit_utc}),
        )
        r_aud = client.post(
            "/api/v1/submissions",
            json={
                "submission_id": p_aud["submission_id"],
                "asset_id": bf1["asset_id"],
                "r2_object_key": p_aud["r2_object_key"],
                "capture_source": "in_app_camera",
                "captured_at": tue_audit_utc.isoformat(),
                "lat": bf1["lat"],
                "lon": bf1["lon"],
                "gps_accuracy_m": 6.0,
                "claimed_state": {"mode": "curb_audit", "curb_verdict": "center_lane_bypass"},
            },
            headers=hdr,
        )
        assert r_aud.json()["status"] == "pending_peer_review"

        aud_sid = p_aud["submission_id"]
        for i in range(4):
            rv_u, rtok = _login_user(client, f"audit-rev-{i}@nyc.example")
            _assign_review(rv_u["user_id"], aud_sid)
            rv = client.post(
                f"/api/v1/review/{aud_sid}/vote",
                json={"verdict": "confirm", "response_ms": 1300},
                headers={"Authorization": f"Bearer {rtok}"},
            )
            assert rv.status_code == 200, rv.text

        # Confirm post_window_audit suppresses stale Broom Radar AND sets date-matched dsny_discrepancy = True!
        monkeypatch.setattr(assets_api, "_now_utc", lambda: tue_audit_utc)
        nearby_post = client.get(
            f"/api/v1/assets/nearby?lat={bf1['lat']}&lon={bf1['lon']}&radius_m=400&module=asp"
        ).json()
        bf1_live = next(a for a in nearby_post if a["external_key"] == "blockface:41021:E")
        assert bf1_live["asp_live"]["phase"] == "post_window_audit"
        assert bf1_live["asp_live"]["corridor_radar"] is None
        assert bf1_live["asp_live"]["sweep_nyc"]["visited_today"] is True
        assert bf1_live["asp_live"]["dsny_discrepancy"] is True

        # Next day (Dec 16): stale Dec 15 audit MUST NOT keep live dsny_discrepancy = True!
        wed_utc = datetime(2026, 12, 16, 10, 0, 0, tzinfo=NYC_TZ).astimezone(timezone.utc)
        monkeypatch.setattr(assets_api, "_now_utc", lambda: wed_utc)
        nearby_next_day = client.get(
            f"/api/v1/assets/nearby?lat={bf1['lat']}&lon={bf1['lon']}&radius_m=400&module=asp"
        ).json()
        bf1_wed = next(a for a in nearby_next_day if a["external_key"] == "blockface:41021:E")
        assert bf1_wed["asp_live"]["dsny_discrepancy"] is False

        # Public GeoJSON export records the date-matched Dec 15 discrepancy on the MultiLineString feature
        geo = client.get("/api/v1/export/verified.geojson?module=asp").json()
        bf1_feat = next(f for f in geo["features"] if f["properties"]["external_key"] == "blockface:41021:E")
        assert bf1_feat["geometry"]["type"] == "MultiLineString"
        assert bf1_feat["properties"]["cscl_physical_id"] == 41021
        assert bf1_feat["properties"]["dsny_discrepancy"] is True


def test_bidirectional_velocity_blocks_decreasing_timestamp_spoof(clean_dynamic_tables) -> None:
    """Regression C2: Decreasing backdated timestamps across NYC boroughs must NOT bypass 45 m/s velocity check."""
    _ensure_asp_fixture()
    clinton_pole = _get_asp_asset_by_order_or_key(order_number="S-406941")  # Brooklyn
    astoria_pole = _get_asp_asset_by_order_or_key(order_number="S-01881204")  # Queens (~11 km away)

    with TestClient(app) as client:
        _u, tok = _login_user(client, "vel-backdate@nyc.example")
        hdr = {"Authorization": f"Bearer {tok}"}
        now = datetime.now(timezone.utc)

        # 1. Legitimate capture at T in Brooklyn
        p1 = client.post("/api/v1/submissions/presign", json={"asset_id": clinton_pole["asset_id"], "needs_anchor_photo": True}, headers=hdr).json()
        _upload_raw(p1["upload_url"], make_patterned_image(seed=901))
        _upload_raw(p1["anchor_upload_url"], make_patterned_image(seed=902))
        r1 = client.post(
            "/api/v1/submissions",
            json={
                "submission_id": p1["submission_id"],
                "asset_id": clinton_pole["asset_id"],
                "r2_object_key": p1["r2_object_key"],
                "r2_anchor_key": p1["r2_anchor_key"],
                "capture_source": "in_app_camera",
                "captured_at": now.isoformat(),
                "lat": clinton_pole["lat"],
                "lon": clinton_pole["lon"],
                "gps_accuracy_m": 6.0,
                "claimed_state": {"discrepancy_type": "matches_dot"},
            },
            headers=hdr,
        )
        assert r1.json()["status"] == "pending_peer_review"

        # 2. Capture at T - 30min in Queens (plausible: ~11 km in 1800s = 6 m/s)
        p2 = client.post("/api/v1/submissions/presign", json={"asset_id": astoria_pole["asset_id"], "needs_anchor_photo": True}, headers=hdr).json()
        _upload_raw(p2["upload_url"], make_patterned_image(seed=903))
        _upload_raw(p2["anchor_upload_url"], make_patterned_image(seed=904))
        r2 = client.post(
            "/api/v1/submissions",
            json={
                "submission_id": p2["submission_id"],
                "asset_id": astoria_pole["asset_id"],
                "r2_object_key": p2["r2_object_key"],
                "r2_anchor_key": p2["r2_anchor_key"],
                "capture_source": "in_app_camera",
                "captured_at": (now - timedelta(minutes=30)).isoformat(),
                "lat": astoria_pole["lat"],
                "lon": astoria_pole["lon"],
                "gps_accuracy_m": 6.0,
                "claimed_state": {"discrepancy_type": "matches_dot"},
            },
            headers=hdr,
        )
        assert r2.json()["status"] == "pending_peer_review"

        # 3. Spoofed capture at T - 30min - 2sec back in Brooklyn (11 km in 2s vs T-30m neighbor!) -> MUST auto_reject!
        p3 = client.post("/api/v1/submissions/presign", json={"asset_id": clinton_pole["asset_id"], "needs_anchor_photo": True}, headers=hdr).json()
        _upload_raw(p3["upload_url"], make_patterned_image(seed=905))
        _upload_raw(p3["anchor_upload_url"], make_patterned_image(seed=906))
        r3 = client.post(
            "/api/v1/submissions",
            json={
                "submission_id": p3["submission_id"],
                "asset_id": clinton_pole["asset_id"],
                "r2_object_key": p3["r2_object_key"],
                "r2_anchor_key": p3["r2_anchor_key"],
                "capture_source": "in_app_camera",
                "captured_at": (now - timedelta(minutes=30, seconds=2)).isoformat(),
                "lat": clinton_pole["lat"],
                "lon": clinton_pole["lon"],
                "gps_accuracy_m": 6.0,
                "claimed_state": {"discrepancy_type": "missing_sign"},
            },
            headers=hdr,
        )
        assert r3.json()["status"] == "auto_rejected"
        assert "impossible_travel_velocity" in r3.json()["spoof_signals"]["reasons"]

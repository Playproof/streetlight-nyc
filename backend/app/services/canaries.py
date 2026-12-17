"""Seed balanced opaque gold-standard canary items across Transit & ASP modules."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from io import BytesIO
from uuid import uuid4

import numpy as np
import psycopg
from PIL import Image, ImageDraw
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.models.schemas import validate_claimed_state
from app.services.pii_scrubber import scrub_and_transcode_image
from app.services.r2 import R2StorageService

logger = logging.getLogger("streetlight.canaries")

TRANSIT_KINDS = ("subway_platform_barrier", "elevator_escalator", "subway_entrance")
ASP_KINDS = ("asp_sign_pole", "asp_blockface")


def _safe_seg(raw: str) -> str:
    return raw.replace("/", "_").replace("..", "_")


def _make_opaque_canary_image(seed: int, clear_scene: bool) -> bytes:
    rng = np.random.default_rng(seed)
    base = rng.integers(50, 180, size=(12, 16, 3), dtype=np.uint8)
    if clear_scene:
        img = Image.fromarray(base, mode="RGB").resize((640, 480), Image.Resampling.BILINEAR)
        draw = ImageDraw.Draw(img)
        draw.rectangle([40, 310, 600, 355], fill=(250, 204, 21), outline=(10, 10, 11), width=4)
    else:
        # Low-resolution obscured frame representing a blurry/unusable photo
        img = Image.fromarray(base, mode="RGB").resize((320, 240), Image.Resampling.BILINEAR)
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 0, 320, 240], fill=(14, 14, 16))
    buf = BytesIO()
    img.save(buf, format="WEBP", quality=80)
    return buf.getvalue()


def _schema_valid_canary_claim(kind: str) -> dict:
    if kind == "subway_platform_barrier":
        raw = {"barrier_present": True, "barrier_type": "yellow_steel_guard", "condition": "intact"}
    elif kind == "elevator_escalator":
        raw = {"operational_status": "working"}
    elif kind == "subway_entrance":
        raw = {"accessible_entry_open": True}
    elif kind == "asp_sign_pole":
        raw = {"discrepancy_type": "matches_dot"}
    elif kind == "asp_blockface":
        raw = {"mode": "curb_audit", "curb_verdict": "swept_clean"}
    else:
        raise ValueError(f"Unsupported canary asset_kind: {kind!r}")
    return validate_claimed_state(kind, raw)


def _seed_module_canaries(
    cur: psycopg.Cursor,
    r2: R2StorageService,
    steward_id,
    kinds: tuple[str, ...],
    target_count: int,
    seed_offset: int,
) -> int:
    cur.execute(
        """
        SELECT COUNT(*) AS cnt
        FROM submissions s
        JOIN canonical_assets a ON a.asset_id = s.asset_id
        WHERE s.is_canary = true AND a.kind::text = ANY(%(kinds)s)
        """,
        {"kinds": list(kinds)},
    )
    existing = int(cur.fetchone()["cnt"])
    needed = max(0, target_count - existing)
    if needed == 0:
        return 0

    cur.execute(
        """
        SELECT asset_id, socrata_uid, external_key, kind::text AS kind
        FROM canonical_assets
        WHERE kind::text = ANY(%(kinds)s)
        ORDER BY external_key ASC
        LIMIT %(lim)s
        """,
        {"kinds": list(kinds), "lim": needed},
    )
    assets = cur.fetchall()
    seeded = 0
    for idx, asset in enumerate(assets):
        sub_id = uuid4()
        is_confirm = (idx % 2) == 0
        expected_verdict = "confirm" if is_confirm else "reject_bad_photo"
        raw = _make_opaque_canary_image(seed=seed_offset + idx, clear_scene=is_confirm)
        scrubbed = scrub_and_transcode_image(raw)

        # Indistinguishable key format: '{socrata_uid}/{external_key}/{submission_id}.webp'
        key = f"{asset['socrata_uid']}/{_safe_seg(asset['external_key'])}/{sub_id}.webp"
        r2.put_scrubbed_webp(key, scrubbed.webp_bytes)

        claim = _schema_valid_canary_claim(asset["kind"])
        cur.execute(
            """
            INSERT INTO submissions (
              submission_id, asset_id, user_id, r2_object_key, phash_64, primary_sha256,
              capture_source, captured_at, claimed_state, auto_trust_score, status,
              is_canary, canary_expected_verdict
            )
            VALUES (
              %(sid)s, %(aid)s, %(uid)s, %(key)s, %(phash)s, %(sha)s,
              'in_app_camera', %(cat)s, %(claim)s, 1.000, 'pending_peer_review',
              true, %(verdict)s::vote_verdict
            )
            """,
            {
                "sid": sub_id,
                "aid": asset["asset_id"],
                "uid": steward_id,
                "key": key,
                "phash": scrubbed.phash_64,
                "sha": scrubbed.webp_sha256,
                "cat": datetime.now(timezone.utc),
                "claim": Jsonb(claim),
                "verdict": expected_verdict,
            },
        )
        seeded += 1
    return seeded


def ensure_default_canaries(conn: psycopg.Connection, r2: R2StorageService) -> int:
    with conn.cursor(row_factory=dict_row) as cur:
        # Purge any legacy identifiable 'canaries/*' URLs if present
        cur.execute("DELETE FROM submissions WHERE is_canary = true AND r2_object_key LIKE 'canaries/%'")

        cur.execute(
            """
            INSERT INTO users (handle, preferred_locale, trust_tier, vote_weight)
            VALUES ('streetlight-canary-steward', 'en', 3, 1.50)
            ON CONFLICT (handle) DO UPDATE SET trust_tier = 3
            RETURNING user_id
            """
        )
        steward_id = cur.fetchone()["user_id"]

        seeded = 0
        seeded += _seed_module_canaries(cur, r2, steward_id, TRANSIT_KINDS, target_count=6, seed_offset=9100)
        seeded += _seed_module_canaries(cur, r2, steward_id, ASP_KINDS, target_count=4, seed_offset=9500)
    conn.commit()
    if seeded:
        logger.info("Seeded %d balanced opaque gold-standard canary submissions", seeded)
    return seeded

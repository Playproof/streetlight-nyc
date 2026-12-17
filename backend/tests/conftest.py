from __future__ import annotations

import os
from io import BytesIO

import numpy as np
import psycopg
import pytest
from PIL import Image, ImageDraw

os.environ.setdefault("ENV", "test")
os.environ.setdefault("ALLOW_DEV_MAGIC_TOKEN", "true")
os.environ.setdefault("DATABASE_URL", "postgresql://streetlight:streetlight@127.0.0.1:5432/streetlight")
os.environ.setdefault("MTA_OUTAGE_FEED_URL", "fixture")
os.environ.setdefault("SWEEP_NYC_FEED_URL", "fixture")
os.environ.setdefault("S3_ENDPOINT_URL", "http://127.0.0.1:9000")
os.environ.setdefault("S3_PRESIGN_PUBLIC_ENDPOINT", "http://127.0.0.1:9000")

from app.config import get_settings
from app.db import run_migrations
from app.services.r2 import get_r2_service
from etl.sync_asp import run_asp_sync
from etl.sync_socrata import run_sync


def make_patterned_image(seed: int, fmt: str = "WEBP", with_exif: bool = False) -> bytes:
    """Create a distinct high-entropy gradient/checkerboard image with unique 64-bit dHash."""
    rng = np.random.default_rng(seed)
    grid = rng.integers(20, 235, size=(8, 9, 3), dtype=np.uint8)
    img = Image.fromarray(grid, mode="RGB").resize((640, 480), Image.Resampling.NEAREST)
    draw = ImageDraw.Draw(img)
    draw.rectangle([24, 24, 616, 456], outline=(250, 204, 21), width=6)
    draw.text((48, 48), f"STREETLIGHT FIELD EVIDENCE #{seed}", fill=(255, 255, 255))

    buf = BytesIO()
    if with_exif and fmt.upper() == "JPEG":
        exif = Image.Exif()
        exif[0x010F] = "Apple"  # Make
        exif[0x0110] = "iPhone 17 Pro"  # Model
        exif[0x013B] = "Jane Doe Real Name PII"  # Artist
        img.save(buf, format="JPEG", quality=88, exif=exif.tobytes())
    else:
        img.save(buf, format=fmt, quality=85)
    return buf.getvalue()


@pytest.fixture(scope="session", autouse=True)
def bootstrap_db_and_bucket() -> None:
    settings = get_settings()
    run_migrations(settings.database_url)
    get_r2_service().ensure_private_bucket()
    run_sync(settings.database_url, use_fixture=True)
    run_asp_sync(settings.database_url, use_fixture=True)


@pytest.fixture()
def clean_dynamic_tables() -> None:
    settings = get_settings()
    with psycopg.connect(settings.database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                TRUNCATE TABLE
                  asset_state_history,
                  verification_votes,
                  review_assignments,
                  submissions,
                  auth_magic_tokens,
                  auth_webauthn_challenges,
                  users
                RESTART IDENTITY CASCADE;
                UPDATE canonical_assets
                SET verified_state = '{}'::jsonb,
                    last_verified_at = NULL;
                """
            )
        conn.commit()

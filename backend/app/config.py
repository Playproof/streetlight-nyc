from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]

KNOWN_DEV_SECRETS = {
    "dev_jwt_secret_change_me",
    "dev_hmac_secret_change_me",
    "dev_jwt_secret_streetlight_nyc_32bytes_min!",
    "dev_hmac_secret_streetlight_nyc_32bytes_min!",
    "replace_with_32_plus_byte_random_production_jwt_secret",
    "replace_with_32_plus_byte_random_production_hmac_secret",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(REPO_ROOT / ".env"), str(REPO_ROOT / ".env.local")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Fail-closed by default unless local dev/test explicitly sets ENV
    env: str = "production"
    allow_dev_magic_token: bool = False

    database_url: str = "postgresql://streetlight:streetlight@127.0.0.1:5432/streetlight"
    skip_startup_migrations: bool = False
    socrata_app_token: str | None = None
    mta_outage_feed_url: str = (
        "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fnyct_ene.json"
    )
    sweep_nyc_feed_url: str = (
        "https://data.cityofnewyork.us/resource/c23c-uwsm.json"
    )
    nyc311_api_key: str | None = None

    storage_backend: str = "s3"
    gcs_signing_service_account: str | None = None

    s3_endpoint_url: str = "http://127.0.0.1:9000"
    s3_presign_public_endpoint: str = "http://127.0.0.1:9000"
    s3_public_url: str = "http://localhost:8000/api/v1/media/verified"
    s3_access_key_id: str = "minioadmin"
    s3_secret_access_key: str = "minioadmin"
    s3_bucket_name: str = "streetlight-media"
    s3_region: str = "us-east-1"

    jwt_secret: str = "dev_jwt_secret_streetlight_nyc_32bytes_min!"
    capture_token_secret: str = "dev_hmac_secret_streetlight_nyc_32bytes_min!"

    surface_geofence_m: float = 40.0
    surface_platform_geofence_m: float = 120.0
    entrance_breadcrumb_geofence_m: float = 50.0
    asp_sign_geofence_m: float = 25.0
    asp_blockface_geofence_m: float = 45.0
    max_gps_accuracy_m: float = 25.0
    max_velocity_mps: float = 45.0
    max_anchor_age_sec: int = 600
    dhash_max_hamming: int = 5

    base_capture_points: int = 10
    review_vote_points: int = 2
    delta_cooldown_hours: float = 6.0

    webauthn_rp_id: str = "localhost"
    webauthn_rp_name: str = "Streetlight.nyc"
    webauthn_origin: str = "http://localhost:3000"
    cors_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]

    @property
    def is_dev_or_test(self) -> bool:
        return self.env.strip().lower() in ("development", "test")

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Settings":
        if not self.is_dev_or_test:
            if self.allow_dev_magic_token:
                raise ValueError("ALLOW_DEV_MAGIC_TOKEN cannot be enabled outside development/test")
            if len(self.jwt_secret) < 32 or self.jwt_secret in KNOWN_DEV_SECRETS:
                raise ValueError("Production JWT_SECRET must be rotated to >=32 random bytes")
            if len(self.capture_token_secret) < 32 or self.capture_token_secret in KNOWN_DEV_SECRETS:
                raise ValueError("Production CAPTURE_TOKEN_SECRET must be rotated to >=32 random bytes")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

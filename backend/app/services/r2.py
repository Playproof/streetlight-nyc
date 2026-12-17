"""Private S3 / Cloudflare R2 / MinIO / Google Cloud Storage adapter with isolated staging vs scrubbed keys."""

from __future__ import annotations

import logging
from datetime import timedelta
from functools import lru_cache
from typing import Any

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

from app.config import get_settings
from app.services.pii_scrubber import MAX_RAW_UPLOAD_BYTES

logger = logging.getLogger("streetlight.r2")


class R2StorageService:
    def __init__(self) -> None:
        settings = get_settings()
        self.bucket = settings.s3_bucket_name
        self.cors_origins = settings.cors_origins
        s3_cfg = Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        )
        self._internal = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            aws_access_key_id=settings.s3_access_key_id,
            aws_secret_access_key=settings.s3_secret_access_key,
            region_name=settings.s3_region,
            config=s3_cfg,
        )
        self._presigner = boto3.client(
            "s3",
            endpoint_url=settings.s3_presign_public_endpoint or settings.s3_endpoint_url,
            aws_access_key_id=settings.s3_access_key_id,
            aws_secret_access_key=settings.s3_secret_access_key,
            region_name=settings.s3_region,
            config=s3_cfg,
        )

    def ensure_private_bucket(self) -> None:
        try:
            self._internal.head_bucket(Bucket=self.bucket)
        except ClientError:
            self._internal.create_bucket(Bucket=self.bucket)
            logger.info("Created private S3/MinIO bucket %s", self.bucket)

        try:
            self._internal.put_bucket_cors(
                Bucket=self.bucket,
                CORSConfiguration={
                    "CORSRules": [
                        {
                            "AllowedHeaders": ["Content-Type", "Authorization"],
                            "AllowedMethods": ["GET", "PUT", "HEAD"],
                            "AllowedOrigins": self.cors_origins,
                            "ExposeHeaders": ["ETag"],
                            "MaxAgeSeconds": 3600,
                        }
                    ]
                },
            )
        except ClientError as exc:
            logger.debug("CORS config skipped on bucket %s: %s", self.bucket, exc)

    def presign_staging_put(self, staging_key: str, expires_in: int = 600) -> str:
        """Mint presigned PUT strictly to staging/* prefix (never to final scrubbed object key)."""
        if not staging_key.startswith("staging/"):
            raise ValueError("Client PUT URLs may only target staging/ prefix")
        return self._presigner.generate_presigned_url(
            ClientMethod="put_object",
            Params={
                "Bucket": self.bucket,
                "Key": staging_key,
                "ContentType": "image/webp",
            },
            ExpiresIn=expires_in,
        )

    def presign_review_get(self, object_key: str, expires_in: int = 900) -> str:
        if object_key.startswith("staging/"):
            raise ValueError("Staging objects cannot be served to reviewers")
        return self._presigner.generate_presigned_url(
            ClientMethod="get_object",
            Params={"Bucket": self.bucket, "Key": object_key},
            ExpiresIn=expires_in,
        )

    def get_bounded_bytes(self, object_key: str, max_bytes: int = MAX_RAW_UPLOAD_BYTES) -> bytes:
        try:
            head = self._internal.head_object(Bucket=self.bucket, Key=object_key)
            content_len = int(head.get("ContentLength", 0))
            if content_len <= 0:
                raise ValueError("Uploaded media object is empty")
            if content_len > max_bytes:
                raise ValueError("Uploaded media object exceeds maximum permitted byte size")
            resp = self._internal.get_object(Bucket=self.bucket, Key=object_key)
            body = resp["Body"]
            chunk = body.read(max_bytes + 1)
            if len(chunk) > max_bytes:
                raise ValueError("Uploaded media stream exceeds maximum permitted byte size")
            return chunk
        except ClientError as exc:
            raise FileNotFoundError(f"Uploaded media object not found in storage: {object_key}") from exc

    def put_scrubbed_webp(self, object_key: str, webp_bytes: bytes) -> None:
        if object_key.startswith("staging/"):
            raise ValueError("Scrubbed WebP must not be written into staging/ prefix")
        self._internal.put_object(
            Bucket=self.bucket,
            Key=object_key,
            Body=webp_bytes,
            ContentType="image/webp",
            CacheControl="private, max-age=31536000",
        )

    def delete_object_quietly(self, object_key: str | None) -> None:
        if not object_key:
            return
        try:
            self._internal.delete_object(Bucket=self.bucket, Key=object_key)
        except Exception:
            pass


class GCSStorageService:
    """Keyless Google Cloud Storage adapter using Cloud Run ADC + IAM signBlob V4 Signed URLs."""

    def __init__(self) -> None:
        import google.auth
        from google.cloud import storage

        settings = get_settings()
        self.bucket = settings.s3_bucket_name
        self._credentials, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
        self._client = storage.Client(credentials=self._credentials)
        self._bucket = self._client.bucket(self.bucket)
        self._signing_sa_override = (settings.gcs_signing_service_account or "").strip() or None

    def _signing_kwargs(self) -> dict[str, Any]:
        from google.auth.transport import requests as google_requests

        if not self._credentials.valid or not getattr(self._credentials, "token", None):
            self._credentials.refresh(google_requests.Request())
        sa_email = self._signing_sa_override or getattr(
            self._credentials, "service_account_email", None
        )
        if not sa_email or sa_email == "default":
            raise RuntimeError(
                "GCS V4 signing requires a service account email (set GCS_SIGNING_SERVICE_ACCOUNT)"
            )
        return {
            "service_account_email": sa_email,
            "access_token": self._credentials.token,
        }

    def ensure_private_bucket(self) -> None:
        if not self._bucket.exists():
            logger.warning("Configured GCS bucket %s not found or inaccessible", self.bucket)

    def presign_staging_put(self, staging_key: str, expires_in: int = 600) -> str:
        """Mint V4 signed PUT strictly to staging/* prefix (never to final scrubbed object key)."""
        if not staging_key.startswith("staging/"):
            raise ValueError("Client PUT URLs may only target staging/ prefix")
        blob = self._bucket.blob(staging_key)
        return blob.generate_signed_url(
            version="v4",
            expiration=timedelta(seconds=expires_in),
            method="PUT",
            content_type="image/webp",
            **self._signing_kwargs(),
        )

    def presign_review_get(self, object_key: str, expires_in: int = 900) -> str:
        if object_key.startswith("staging/"):
            raise ValueError("Staging objects cannot be served to reviewers")
        blob = self._bucket.blob(object_key)
        return blob.generate_signed_url(
            version="v4",
            expiration=timedelta(seconds=expires_in),
            method="GET",
            **self._signing_kwargs(),
        )

    def get_bounded_bytes(self, object_key: str, max_bytes: int = MAX_RAW_UPLOAD_BYTES) -> bytes:
        from google.api_core.exceptions import NotFound

        blob = self._bucket.blob(object_key)
        try:
            blob.reload()
        except NotFound as exc:
            raise FileNotFoundError(f"Uploaded media object not found in storage: {object_key}") from exc
        size = int(blob.size or 0)
        if size <= 0:
            raise ValueError("Uploaded media object is empty")
        if size > max_bytes:
            raise ValueError("Uploaded media object exceeds maximum permitted byte size")
        data = blob.download_as_bytes(start=0, end=size - 1)
        if len(data) > max_bytes:
            raise ValueError("Uploaded media stream exceeds maximum permitted byte size")
        return data

    def put_scrubbed_webp(self, object_key: str, webp_bytes: bytes) -> None:
        if object_key.startswith("staging/"):
            raise ValueError("Scrubbed WebP must not be written into staging/ prefix")
        blob = self._bucket.blob(object_key)
        blob.cache_control = "private, max-age=31536000"
        blob.upload_from_string(webp_bytes, content_type="image/webp")

    def delete_object_quietly(self, object_key: str | None) -> None:
        if not object_key:
            return
        try:
            self._bucket.blob(object_key).delete()
        except Exception:
            pass


@lru_cache(maxsize=1)
def get_r2_service() -> R2StorageService | GCSStorageService:
    settings = get_settings()
    if settings.storage_backend.strip().lower() == "gcs":
        return GCSStorageService()
    return R2StorageService()

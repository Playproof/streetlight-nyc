from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class PlatformBarrierClaim(BaseModel):
    barrier_present: bool
    barrier_type: Literal[
        "none",
        "yellow_steel_guard",
        "mesh_fence",
        "platform_screen_door",
        "other",
    ] = "none"
    condition: Literal["intact", "damaged", "under_installation"] | None = None

    @model_validator(mode="after")
    def normalize_barrier_state(self) -> "PlatformBarrierClaim":
        if not self.barrier_present:
            self.barrier_type = "none"
            self.condition = None
        else:
            if self.barrier_type == "none":
                self.barrier_type = "yellow_steel_guard"
            if self.condition is None:
                self.condition = "intact"
        return self


class ElevatorEscalatorClaim(BaseModel):
    operational_status: Literal["working", "out_of_service", "restricted"]


class SubwayEntranceClaim(BaseModel):
    accessible_entry_open: bool


def validate_claimed_state(kind: str, raw: dict[str, Any]) -> dict[str, Any]:
    if kind == "subway_platform_barrier":
        return PlatformBarrierClaim.model_validate(raw).model_dump()
    if kind == "elevator_escalator":
        return ElevatorEscalatorClaim.model_validate(raw).model_dump()
    if kind == "subway_entrance":
        return SubwayEntranceClaim.model_validate(raw).model_dump()
    raise ValueError(f"Unsupported asset_kind: {kind!r}")


class MagicLinkRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    preferred_locale: Literal["en", "es"] = "en"


class MagicLinkResponse(BaseModel):
    status: str = "sent"
    dev_token: str | None = None


class MagicLinkVerifyRequest(BaseModel):
    token: str = Field(..., min_length=16)


class PasskeyRegisterOptionsRequest(BaseModel):
    preferred_locale: Literal["en", "es"] = "en"


class PasskeyVerifyRequest(BaseModel):
    challenge: str = Field(..., min_length=16, max_length=256)
    credential: dict[str, Any]


class PasskeyLoginOptionsRequest(BaseModel):
    handle: str = Field(..., min_length=3, max_length=80)


class UserOut(BaseModel):
    user_id: UUID
    handle: str
    preferred_locale: Literal["en", "es"]
    trust_tier: int
    vote_weight: float
    canary_correct: int
    canary_total: int
    accepted_captures: int
    rejected_captures: int
    points_balance: int
    points_pending: int


class LocaleUpdateRequest(BaseModel):
    preferred_locale: Literal["en", "es"]


class LiveOutageOut(BaseModel):
    is_out: bool
    reason: str | None = None
    outage_since: str | None = None
    estimated_return: str | None = None
    upcoming_outage_since: str | None = None
    ada: bool | None = None


class NearbyAssetOut(BaseModel):
    asset_id: UUID
    kind: Literal["subway_platform_barrier", "subway_entrance", "elevator_escalator"]
    socrata_uid: str
    external_key: str
    complex_id: int | None
    station_id: int | None
    gtfs_stop_id: str | None
    structure_type: str | None
    borough: str
    lat: float
    lon: float
    distance_m: float
    official_meta: dict[str, Any]
    verified_state: dict[str, Any]
    last_verified_at: datetime | None
    is_stale: bool
    live_outage: LiveOutageOut | None = None
    mta_discrepancy: bool = False


class CaptureSessionTokenRequest(BaseModel):
    complex_id: int
    entrance_anchor_id: UUID
    lat: float = Field(..., ge=-90.0, le=90.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    gps_accuracy_m: float = Field(..., ge=0.0, le=500.0)


class CaptureSessionTokenResponse(BaseModel):
    capture_token: str
    complex_id: int
    entrance_anchor_id: UUID
    issued_at: datetime
    expires_at: datetime


class PresignRequest(BaseModel):
    asset_id: UUID
    needs_anchor_photo: bool = False


class PresignResponse(BaseModel):
    submission_id: UUID
    r2_object_key: str
    upload_url: str
    r2_anchor_key: str | None = None
    anchor_upload_url: str | None = None
    expires_in_sec: int = 900


class SubmissionCreateRequest(BaseModel):
    submission_id: UUID
    asset_id: UUID
    r2_object_key: str
    r2_anchor_key: str | None = None
    capture_source: Literal["in_app_camera"] = "in_app_camera"
    captured_at: datetime
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lon: float | None = Field(default=None, ge=-180.0, le=180.0)
    gps_accuracy_m: float | None = Field(default=None, ge=0.0)
    entrance_anchor_id: UUID | None = None
    anchor_age_sec: int | None = None
    capture_token: str | None = None
    claimed_state: dict[str, Any]


class SubmissionOut(BaseModel):
    submission_id: UUID
    asset_id: UUID
    status: str
    auto_trust_score: float
    phash_64: int
    escrow_points: int
    spoof_signals: dict[str, Any]
    claimed_state: dict[str, Any]


class ReviewCardOut(BaseModel):
    submission_id: UUID
    asset_id: UUID
    asset_kind: str
    external_key: str
    structure_type: str | None
    borough: str
    official_meta: dict[str, Any]
    live_outage: LiveOutageOut | None = None
    claimed_state: dict[str, Any]
    captured_at: datetime
    photo_url: str
    anchor_photo_url: str | None = None


class VoteRequest(BaseModel):
    verdict: Literal[
        "confirm",
        "reject_wrong_state",
        "reject_bad_photo",
        "reject_wrong_station",
        "flag_pii",
    ]
    response_ms: int = Field(..., ge=0, le=600_000)


class VoteResponse(BaseModel):
    vote_id: UUID
    submission_id: UUID
    submission_status: str
    weight_applied: float
    voter_points_balance: int
    voter_vote_weight: float
    is_delta_change: bool = False

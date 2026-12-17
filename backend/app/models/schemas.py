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


class AspSignPoleClaim(BaseModel):
    discrepancy_type: Literal[
        "matches_dot",
        "missing_sign",
        "twisted_arrow",
        "obscured_unreadable",
        "conflicting_signs",
        "temp_paper_override",
    ]
    observed_schedule_note: str | None = Field(default=None, max_length=160)

    @model_validator(mode="after")
    def clean_note(self) -> "AspSignPoleClaim":
        if self.observed_schedule_note is not None:
            stripped = self.observed_schedule_note.strip()
            self.observed_schedule_note = stripped if stripped else None
        return self


class AspBlockfaceClaim(BaseModel):
    mode: Literal["broom_sighting", "curb_audit"]
    curb_verdict: Literal[
        "broom_spotted",
        "swept_clean",
        "center_lane_bypass",
        "ghost_no_show",
    ]

    @model_validator(mode="after")
    def validate_mode_verdict(self) -> "AspBlockfaceClaim":
        if self.mode == "broom_sighting" and self.curb_verdict != "broom_spotted":
            raise ValueError("broom_sighting mode requires curb_verdict='broom_spotted'")
        if self.mode == "curb_audit" and self.curb_verdict == "broom_spotted":
            raise ValueError("curb_audit mode requires swept_clean, center_lane_bypass, or ghost_no_show")
        return self


AssetKindLiteral = Literal[
    "subway_platform_barrier",
    "subway_entrance",
    "elevator_escalator",
    "asp_sign_pole",
    "asp_blockface",
]


def validate_claimed_state(kind: str, raw: dict[str, Any]) -> dict[str, Any]:
    if kind == "subway_platform_barrier":
        return PlatformBarrierClaim.model_validate(raw).model_dump()
    if kind == "elevator_escalator":
        return ElevatorEscalatorClaim.model_validate(raw).model_dump()
    if kind == "subway_entrance":
        return SubwayEntranceClaim.model_validate(raw).model_dump()
    if kind == "asp_sign_pole":
        return AspSignPoleClaim.model_validate(raw).model_dump()
    if kind == "asp_blockface":
        return AspBlockfaceClaim.model_validate(raw).model_dump()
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


class AspCalendarDayOut(BaseModel):
    date: str
    status: Literal["IN_EFFECT", "SUSPENDED", "NOT_IN_EFFECT"]
    reason_en: str | None = None
    reason_es: str | None = None
    meters_in_effect: bool = True
    is_major_legal_holiday: bool = False
    source: str = "dot_ics"


class AspCalendarResponse(BaseModel):
    nyc_now_iso: str
    today: AspCalendarDayOut
    days: list[AspCalendarDayOut]


class SweepNycStatusOut(BaseModel):
    swept_logged: bool = False
    date_visited: str | None = None
    cscl_version: str | None = None
    visited_today: bool = False


class BroomRadarAlertOut(BaseModel):
    broom_passed_here: bool = False
    source_blockface_key: str
    source_street: str
    blocks_upstream: int
    distance_m: float
    eta_minutes: int
    minutes_ago: int
    spotted_at: str
    confidence: Literal["verified", "unconfirmed"]
    corroboration_count: int = 1


class AspLiveStatusOut(BaseModel):
    phase: Literal["suspended", "dormant", "window_active", "broom_passed_hold", "post_window_audit"]
    day_status: AspCalendarDayOut
    active_window: dict[str, Any] | None = None
    sweep_nyc: SweepNycStatusOut | None = None
    dsny_discrepancy: bool = False
    dot_sign_discrepancy: bool = False
    corridor_radar: BroomRadarAlertOut | None = None
    ticket_shield_ready: bool = False


class NearbyAssetOut(BaseModel):
    asset_id: UUID
    kind: AssetKindLiteral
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
    cscl_physical_id: int | None = None
    segment_geojson: dict[str, Any] | None = None
    asp_live: AspLiveStatusOut | None = None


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
    sweep_nyc: SweepNycStatusOut | None = None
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

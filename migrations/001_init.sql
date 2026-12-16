CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- 1. Polymorphic canonical registry (extensible for future Streetlight.nyc modules)
DO $$ BEGIN
  CREATE TYPE asset_kind AS ENUM (
    'subway_platform_barrier',
    'subway_entrance',
    'elevator_escalator'
  );
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

CREATE TABLE IF NOT EXISTS canonical_assets (
  asset_id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  kind               asset_kind NOT NULL,
  socrata_portal     TEXT NOT NULL,               -- 'data.ny.gov'
  socrata_uid        TEXT NOT NULL,               -- '39hk-dx4f', '94fv-bak7', 'i9wp-a4ja'
  external_key       TEXT NOT NULL,               -- 'station:120:northbound', 'equip:EL213', 'entrance:...'
  complex_id         INTEGER,
  station_id         INTEGER,
  gtfs_stop_id       TEXT,
  structure_type     TEXT,                        -- 'Subway' | 'Elevated' | 'At Grade' | 'Open Cut' | 'Viaduct' | 'Embankment'
  borough            TEXT NOT NULL,
  geom               GEOGRAPHY(Point, 4326) NOT NULL,
  official_meta      JSONB NOT NULL DEFAULT '{}', -- stop_name, routes, ada_flags, asset_class, street_access
  verified_state     JSONB NOT NULL DEFAULT '{}', -- e.g. {"barrier_present": true, "barrier_type": "yellow_steel_guard", "condition": "intact"}
  stale_after_days   INTEGER NOT NULL DEFAULT 90,
  last_verified_at   TIMESTAMPTZ,
  updated_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (socrata_uid, external_key)
);

CREATE INDEX IF NOT EXISTS idx_assets_geom ON canonical_assets USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_assets_complex ON canonical_assets (complex_id);
CREATE INDEX IF NOT EXISTS idx_assets_stale ON canonical_assets (kind, last_verified_at NULLS FIRST);

-- 2. Pseudonymous accounts & reputation (no real names required)
CREATE TABLE IF NOT EXISTS users (
  user_id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  handle              TEXT NOT NULL UNIQUE,       -- Pseudonymous handle (e.g. 'crown-heights-owl')
  email_hash          TEXT UNIQUE,                -- SHA-256 of normalized email for magic-link login
  passkey_credential  JSONB,                      -- Optional WebAuthn passkey metadata
  preferred_locale    TEXT NOT NULL DEFAULT 'en' CHECK (preferred_locale IN ('en', 'es')),
  trust_tier          SMALLINT NOT NULL DEFAULT 1, -- 1=new (0.75), 2=trusted (1.00), 3=steward (1.50)
  vote_weight         NUMERIC(3,2) NOT NULL DEFAULT 0.75,
  canary_correct      INTEGER NOT NULL DEFAULT 0,
  canary_total        INTEGER NOT NULL DEFAULT 0,
  accepted_captures   INTEGER NOT NULL DEFAULT 0,
  rejected_captures   INTEGER NOT NULL DEFAULT 0,
  points_balance      INTEGER NOT NULL DEFAULT 0,
  points_pending      INTEGER NOT NULL DEFAULT 0,
  shadowbanned        BOOLEAN NOT NULL DEFAULT false,
  created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 3. Peer consensus verdict enum (declared ahead of submissions for canary_expected_verdict)
DO $$ BEGIN
  CREATE TYPE vote_verdict AS ENUM (
    'confirm',
    'reject_wrong_state',
    'reject_bad_photo',
    'reject_wrong_station',
    'flag_pii'
  );
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

-- 4. Append-only field evidence submissions
DO $$ BEGIN
  CREATE TYPE submission_status AS ENUM (
    'queued_auto_check',
    'auto_rejected',
    'pending_peer_review',
    'verified',
    'disputed',
    'rejected'
  );
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

CREATE TABLE IF NOT EXISTS submissions (
  submission_id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  asset_id                UUID NOT NULL REFERENCES canonical_assets(asset_id),
  user_id                 UUID NOT NULL REFERENCES users(user_id),
  r2_object_key           TEXT NOT NULL,               -- '{socrata_uid}/{external_key}/{submission_id}.webp'
  r2_anchor_key           TEXT,                        -- Required 2nd shot of station signage when underground
  phash_64                BIGINT NOT NULL,             -- Signed 64-bit dHash for duplicate/repost blocking
  capture_source          TEXT NOT NULL CHECK (capture_source = 'in_app_camera'),
  captured_at             TIMESTAMPTZ NOT NULL,
  uploaded_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
  capture_geom            GEOGRAPHY(Point, 4326),      -- NULL allowed if structure_type = 'Subway'
  gps_accuracy_m          REAL,
  entrance_anchor_id      UUID REFERENCES canonical_assets(asset_id),
  anchor_age_sec          INTEGER,                     -- Elapsed seconds from street entrance lock to platform shot
  claimed_state           JSONB NOT NULL,              -- Validated per asset_kind Pydantic schema
  spoof_signals           JSONB NOT NULL DEFAULT '{}',
  auto_trust_score        NUMERIC(4,3) NOT NULL DEFAULT 0.000,
  status                  submission_status NOT NULL DEFAULT 'queued_auto_check',
  is_canary               BOOLEAN NOT NULL DEFAULT false,
  canary_expected_verdict vote_verdict,
  pii_redacted            BOOLEAN NOT NULL DEFAULT false,
  escrow_points           INTEGER NOT NULL DEFAULT 0,
  resolved_at             TIMESTAMPTZ,
  CONSTRAINT chk_canary_verdict CHECK (NOT is_canary OR canary_expected_verdict IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_submissions_queue ON submissions (status, uploaded_at)
  WHERE status = 'pending_peer_review' AND is_canary = false;
CREATE INDEX IF NOT EXISTS idx_submissions_canary ON submissions (submission_id)
  WHERE is_canary = true;
CREATE INDEX IF NOT EXISTS idx_submissions_asset_recent ON submissions (asset_id, captured_at DESC);

-- 5. Peer consensus votes & canary tracking
CREATE TABLE IF NOT EXISTS verification_votes (
  vote_id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  submission_id       UUID NOT NULL REFERENCES submissions(submission_id),
  voter_id            UUID NOT NULL REFERENCES users(user_id),
  verdict             vote_verdict NOT NULL,
  weight_applied      NUMERIC(3,2) NOT NULL,
  is_canary           BOOLEAN NOT NULL DEFAULT false,
  response_ms         INTEGER NOT NULL CHECK (response_ms >= 0),
  created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (submission_id, voter_id)
);

CREATE INDEX IF NOT EXISTS idx_votes_voter_recent ON verification_votes (voter_id, created_at DESC);

-- 6. Immutable audit log of canonical state transitions
CREATE TABLE IF NOT EXISTS asset_state_history (
  history_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  asset_id            UUID NOT NULL REFERENCES canonical_assets(asset_id),
  winning_submission  UUID NOT NULL REFERENCES submissions(submission_id),
  previous_state      JSONB,
  new_state           JSONB NOT NULL,
  is_delta_change     BOOLEAN NOT NULL DEFAULT false,
  promoted_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_history_asset_promoted ON asset_state_history (asset_id, promoted_at DESC);

-- 7. Passwordless magic-link tokens & WebAuthn challenge nonces (zero PII stored)
CREATE TABLE IF NOT EXISTS auth_magic_tokens (
  token_hash          TEXT PRIMARY KEY,
  user_id             UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
  expires_at          TIMESTAMPTZ NOT NULL,
  consumed_at         TIMESTAMPTZ,
  created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS auth_webauthn_challenges (
  challenge           TEXT PRIMARY KEY,
  user_id             UUID REFERENCES users(user_id) ON DELETE CASCADE,
  handle_hint         TEXT,
  preferred_locale    TEXT NOT NULL DEFAULT 'en' CHECK (preferred_locale IN ('en', 'es')),
  flow                TEXT NOT NULL CHECK (flow IN ('register', 'authenticate')),
  expires_at          TIMESTAMPTZ NOT NULL,
  created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE auth_webauthn_challenges
  ADD COLUMN IF NOT EXISTS preferred_locale TEXT NOT NULL DEFAULT 'en';

CREATE TABLE IF NOT EXISTS review_assignments (
  voter_id            UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
  submission_id       UUID NOT NULL REFERENCES submissions(submission_id) ON DELETE CASCADE,
  served_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (voter_id, submission_id)
);


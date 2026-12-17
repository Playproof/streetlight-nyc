-- Streetlight.nyc Milestone 2 Hardening: Anchor dHash, Image Digests & Immutable Ticket Shield Snapshots

ALTER TABLE submissions
  ADD COLUMN IF NOT EXISTS anchor_phash_64 BIGINT,
  ADD COLUMN IF NOT EXISTS primary_sha256 TEXT,
  ADD COLUMN IF NOT EXISTS anchor_sha256 TEXT;

CREATE INDEX IF NOT EXISTS idx_submissions_anchor_phash
  ON submissions (anchor_phash_64)
  WHERE anchor_phash_64 IS NOT NULL;

ALTER TABLE asset_state_history
  ADD COLUMN IF NOT EXISTS official_meta_snapshot JSONB;

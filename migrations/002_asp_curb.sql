-- Streetlight.nyc Milestone 2: Alternate Side Parking (Curb, Sign Poles, Blockfaces & CSCL Geometry)

ALTER TYPE asset_kind ADD VALUE IF NOT EXISTS 'asp_sign_pole';
ALTER TYPE asset_kind ADD VALUE IF NOT EXISTS 'asp_blockface';

ALTER TABLE canonical_assets
  ADD COLUMN IF NOT EXISTS cscl_physical_id INTEGER,
  ADD COLUMN IF NOT EXISTS segment_geom GEOGRAPHY(MultiLineString, 4326);

CREATE INDEX IF NOT EXISTS idx_assets_cscl_physical_id
  ON canonical_assets (cscl_physical_id)
  WHERE cscl_physical_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_assets_segment_geom
  ON canonical_assets USING GIST (segment_geom)
  WHERE segment_geom IS NOT NULL;

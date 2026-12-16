# Streetlight.nyc — Milestone 1: Transit & Accessibility Ground Truth

Open-source (**Apache-2.0** code / **CC BY 4.0** verified GeoJSON data), bilingual (**`EN | ES`**), offline-first NYC civic infrastructure verification platform built with a high-contrast Vignelli / Swiss transit design language.

Milestone 1 pairs canonical NY State Open Data (`data.ny.gov`) subway & elevator registries and live MTA outage feeds (`nyct_ene.json`) with an anti-spoofed, PII-scrubbed, peer-verified photo crowdsourcing loop.

## Quick Start (Zero-Docker Local WSL2 Stack)

All services run inside an isolated **`streetlight-dev`** WSL2 instance (PostgreSQL 16 + PostGIS 3.4 + SeaweedFS S3 on `:9000`) so host environments remain clean and idle RAM drops to `0 MB` on `down`.

```powershell
# Start isolated PostGIS 16 + S3 object store & apply SQL migrations
powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1 -Command up

# Run Gate 1 (Idempotent Socrata ETL verification)
powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1 -Command gate1

# Sync all live NYC Subway stations, entrances & elevators from data.ny.gov
$env:DATABASE_URL="postgresql://streetlight:streetlight@127.0.0.1:5432/streetlight"
.\backend\.venv\Scripts\python.exe -m etl.sync_socrata

# Run Gate 2 (Backend anti-fraud, PII face/EXIF scrubber, MTA outage join & consensus pytest suite)
powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1 -Command gate2

# Run Gate 3 (Bilingual EN/ES, offline IndexedDB camera outbox & peer-review Playwright E2E suite)
powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1 -Command gate3

# Shut down WSL2 instance (0 MB idle RAM)
powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1 -Command down
```

### Container Alternative (`docker-compose.yml`)

For contributors running Docker / Podman Compose:

```bash
cp .env.example .env
docker compose up --build
```

## Architecture & Security Highlights

- **Polymorphic PostGIS Registry (`migrations/001_init.sql`):** Normalizes `5f5g-n3cz` (Station Complexes), `39hk-dx4f` (per-platform `:northbound` / `:southbound` barrier targets), `i9wp-a4ja` (deterministic street entrance GPS breadcrumb anchors), and `94fv-bak7` (Elevators & Escalators with coordinate/complex spatial fallbacks).
- **Live MTA Outage Feed Join (`mta_outages.py`):** Polls `nyct_ene.json`, joining by `equipment` and partitioning active outages (`isupcomingoutage = "N"`) from scheduled future maintenance (`"Y"`), flagging `mta_discrepancy = true` when peer-verified outages contradict MTA's feed.
- **Server-Enforced PII Scrubbing (`pii_scrubber.py`):** Client Web Worker strips EXIF and compresses to WebP (`<= 1600px`, `<= 180 KB`) before upload; FastAPI independently re-decodes every uploaded image, detects and blurs bystander faces via OpenCV YuNet ONNX (`FaceDetectorYN`), strips 100% of residual EXIF/XMP/GPS metadata, and keeps the raw S3 bucket private (15-min signed review URLs; public media served strictly after `status = 'verified'` with instant `flag_pii` revocation).
- **Anti-Spoofing & Reputation Consensus (`antifraud.py`, `consensus.py`):**
  - Structure-aware geofencing (`40m` entrances/elevators, `120m` surface 185m platforms, `<= 600s` underground entrance breadcrumb + second station signage photo), `> 45 m/s` impossible-travel rejection, and 64-bit perceptual dHash (`Hamming <= 5`) duplicate blocking.
  - Zero-point new submitters require `>= 3` distinct confirming reviewers (`weight >= 2.50`); established contributors (`points_balance > 0`) require `>= 2` distinct reviewers (`weight >= 2.50`). Includes 10% canary injection, `< 600ms` / `< 80%` canary shadow-throttling (`vote_weight -> 0.10`), and `<= 3` 7-day pair-upvote anti-ring protection.
- **Public Civic Data Feed:** `GET /api/v1/export/verified.geojson` publishes peer-verified ground truth under **CC BY 4.0**.

# Streetlight.nyc — Engineering Guardrails & Verification Gates (`AGENTS.md`)

Streetlight.nyc is an open-source (Apache-2.0 code / CC BY 4.0 verified GeoJSON data), bilingual (`EN | ES`), offline-first NYC civic infrastructure ground-truth platform built with a high-contrast Vignelli / Swiss transit design language.

## 1. Repository Layout & Architecture Rules

```text
streetlight-nyc/
├── AGENTS.md                  # Engineering rules & Phase 1-3 verification gates
├── LICENSE                    # Apache-2.0 (source code); data export is CC BY 4.0
├── docker-compose.yml         # Container stack (PostGIS 16, MinIO, FastAPI, Next.js)
├── scripts/
│   └── dev.ps1                # Zero-Docker local WSL2 controller (streetlight-dev)
├── .env.example
├── migrations/                # Plain idempotent SQL migrations (001_init.sql, ...)
├── backend/                   # Python 3.12+ FastAPI + Socrata ETL + Anti-Fraud + PII Scrub
│   ├── Dockerfile
│   ├── pyproject.toml
│   ├── app/
│   │   ├── api/v1/
│   │   ├── services/          # antifraud.py, consensus.py, mta_outages.py, pii_scrubber.py, r2.py
│   │   └── models/
│   ├── etl/                   # sync_socrata.py + fixtures/socrata_sample.json
│   └── tests/                 # pytest unit, anti-fraud, PII & consensus state-machine tests
└── web/                       # Next.js (App Router) / React + TypeScript PWA
    ├── Dockerfile
    ├── src/
    │   ├── app/[locale]/      # Bilingual EN | ES routing (next-intl)
    │   ├── components/        # Vignelli UI primitives, MapLibre, Camera, SwipeQueue
    │   ├── lib/               # Dexie.js offline DB, WebP/EXIF worker, auth
    │   └── messages/          # en.json, es.json
    └── e2e/                   # Playwright E2E tests
```

1. **Workspace Isolation:** Keep all `Streetlight.nyc` services, databases, and branches strictly isolated inside `E:\Gemini\GG\streetlight-nyc` and the dedicated `streetlight-dev` WSL2 distro (`E:\wsl\streetlight-dev`). Never mutate `Playproof` repositories or the `baeond-runner` WSL2 CI instance.
2. **Zero Paid Map Keys:** Use **MapLibre GL JS** with open vector tiles (OpenFreeMap) styled in high-contrast monochrome matching Vignelli transit tokens.
3. **Vignelli / Swiss Design Tokens:**
   - Light theme (`#FAFAF9` surface, `#0A0A0B` ink) and Dark theme (`#0A0A0B` surface, `#FAFAF9` ink), crisp `1px` hairlines, Helvetica Neue / Inter typography, tabular numerals, and official MTA route bullet colors.
   - Utility-first one-handed controls built for use on moving subway platforms.
4. **Bilingual `EN | ES` From Day One:**
   - Every UI label, quest prompt, camera framing notice, verification verdict, and error string must live in `web/src/messages/en.json` and `web/src/messages/es.json` with 1:1 key parity. Zero hardcoded user-facing English strings in components.
5. **Server-Enforced Privacy & PII Scrubbing:**
   - Live in-app camera only (`getUserMedia`, `capture_source = 'in_app_camera'`); client Web Worker strips EXIF and encodes WebP (`<= 1600px`, `<= 180 KB`).
   - Backend **never** trusts client privacy stripping alone: `pii_scrubber.py` re-decodes every uploaded object, detects and blurs bystander faces on our end, strips all residual EXIF/XMP/GPS metadata chunks, and stores raw uploads in a **private** S3/MinIO bucket.
   - Armchair review uses short-lived (`15 min`) signed `GET` URLs; public media URLs are exposed **only** after `status = 'verified'` and immediately revoked (`pii_redacted = true`) if flagged `flag_pii`.
6. **Consensus & Reputation Hardening:**
   - Zero-point new submitters (`points_balance = 0` and `accepted_captures = 0`) require **>= 3 distinct confirming reviewers** and `confirm_weight >= 2.50`; established contributors (`points_balance > 0`) require **>= 2 distinct confirming reviewers** and `confirm_weight >= 2.50`.
   - Tier 1 (`0.75`) -> Tier 2 (`1.00`) auto-promotes at `>= 5` accepted captures, `< 20%` rejection rate, and `>= 80%` canary accuracy. Tier 3 Steward (`1.50`) is manual-grant only in Milestone 1.

## 2. Verification Gates

- **Gate 1 (Infrastructure, Schema & Idempotent Socrata ETL):**
  - PostgreSQL 16 + PostGIS and MinIO boot cleanly (`./scripts/dev.ps1 up` or `docker compose up -d db minio`).
  - `python -m etl.sync_socrata --fixture` runs twice and produces identical row counts in `canonical_assets` with normalized boroughs, non-null geometries, and complex arrays.
- **Gate 2 (Backend API, PII Scrubbing, Anti-Fraud & Consensus — `pytest`):**
  - Surface geofence pass/fail (`40m` entrances/elevators, configurable `SURFACE_PLATFORM_GEOFENCE_M` for 185m platforms, street-elevator GPS or breadcrumb) & `> 45 m/s` impossible-travel rejection.
  - Underground breadcrumb pass/fail (`anchor_age_sec <= 600` vs `> 600`) & 64-bit dHash Hamming `<= 5` duplicate rejection.
  - Server-side EXIF stripping + automated face blur + private bucket signed URL gating.
  - Consensus state machine (`verified` with zero-point 3-voter vs established 2-voter quorum `>= 2.50`, `rejected >= 2.00` with escrow forfeiture, `disputed` split & `flag_pii` hold, `< 600ms` / `< 80%` canary shadow-throttle to `0.10`, and `2x` `is_delta_change` payout with cooldown).
  - `GET /api/v1/export/verified.geojson` returns valid CC BY 4.0 GeoJSON with Socrata/GTFS/equipment join keys and MTA discrepancy flags.
- **Gate 3 (Bilingual Offline-First PWA — `playwright`):**
  - `EN <-> ES` locale switching with zero missing translation keys (`en.json` === `es.json`).
  - Offline camera capture queued into IndexedDB (`Dexie.js`) while offline, then auto-flushed to FastAPI/MinIO upon reconnect.
  - Peer-review quorum completion in the Armchair Swipe Queue promoting the asset into `/api/v1/export/verified.geojson`.

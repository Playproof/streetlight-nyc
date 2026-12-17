# Streetlight.nyc — Engineering Guardrails & Verification Gates (`AGENTS.md`)

Streetlight.nyc is an open-source (**Apache-2.0** code / **CC BY 4.0** verified GeoJSON data), bilingual (**`EN | ES`**), offline-first NYC civic infrastructure ground-truth suite built with an **Evolved NYC Street Signage** design language across two apps on one shared verification kernel:
- **`01 · Transit & Accessibility` (`/[locale]`):** Subway platform edge barriers, entrances, and elevators/escalators joined to live MTA outage feeds (`nyct_ene.json`).
- **`02 · Curb & Alternate Side Parking` (`/[locale]/asp`):** DOT ASP sign poles (`nfid-uabd`) & CSCL blockfaces (`inkn-q76z`), offline DOT 2026/2027 holiday suspension calendars, Ticket Shield DOF hearing packets, Ghost Broom audits vs DSNY SweepNYC GPS (`c23c-uwsm`), and Corridor Broom Radar.

## 1. Repository Layout & Architecture Rules

```text
streetlight-nyc/
├── AGENTS.md                  # Engineering rules & Gates 1–3
├── LICENSE                    # Apache-2.0 (source code); data export is CC BY 4.0
├── docker-compose.yml         # Cross-platform stack (PostGIS 16, MinIO, FastAPI, Next.js)
├── scripts/
│   ├── dev.ps1                # Optional Windows/WSL2 zero-Docker controller
│   └── start_wsl_infra.sh     # WSL2 PostGIS/S3 helper
├── .env.example
├── migrations/                # Plain idempotent SQL migrations (001_init.sql, 002_asp_curb.sql, 003_asp_hardening.sql)
├── backend/                   # Python 3.12+ FastAPI + Socrata ETL + Anti-Fraud + PII Scrub
│   ├── Dockerfile
│   ├── pyproject.toml
│   ├── app/
│   │   ├── api/v1/            # assets.py, auth.py, export.py, review.py, submissions.py
│   │   ├── data/              # asp-calendar-2026.ics, asp-calendar-2027.ics
│   │   ├── services/          # antifraud.py, asp_calendar.py, consensus.py, mta_outages.py, pii_scrubber.py, r2.py, sweep_nyc.py
│   │   └── models/
│   ├── etl/                   # sync_socrata.py, sync_asp.py + fixtures/
│   └── tests/                 # pytest Gates 1 & 2 suites (Transit + ASP)
└── web/                       # Next.js 15 (App Router) / React 19 + TypeScript + Tailwind CSS PWA
    ├── Dockerfile
    ├── public/                # manifest.webmanifest, sw.js, webp-worker.js, icons
    ├── src/
    │   ├── app/[locale]/      # Bilingual EN | ES routing (next-intl): / (Transit) & /asp (Curb & ASP)
    │   ├── components/        # Modular Evolved Signage shell, MapCanvas, SideRail, Icons, Onboarding, TierHUD, Camera, SwipeQueue, TicketShield
    │   ├── lib/               # Dexie.js offline DB, WebP/EXIF worker, API & NYC Geosearch client
    │   └── messages/          # en.json, es.json (strict 1:1 key parity)
    └── e2e/                   # Cross-platform Playwright Gate 3 E2E tests
```

1. **Repository & Environment Isolation:** Keep all `Streetlight.nyc` services, databases, and feature branches strictly scoped to this repository. Never mutate unrelated sibling repositories. Support both **Linux/macOS Docker Compose** (`docker compose up -d db minio minio-init`) and Windows/WSL2 (`scripts/dev.ps1`).
2. **Zero Paid Map Keys & True Color Maps:** Use **MapLibre GL JS** with **OpenFreeMap** vector tiles (`liberty` in Daylight mode, `dark` in Night Streetlight mode) and offline-safe inline style fallback. **Never** apply CSS `grayscale(1)` filters to the map canvas—curb colors and pins must stay vivid and legible. Offset dual-side `asp_blockface` lines by segment bearing and `side_of_street` so opposite curbs never overlap.
3. **Evolved NYC Street Signage Design System:**
   - **Daylight Street Sign (`data-theme="light"`):** `#FAFAF9` surface, `#FFFFFF` card, `#111318` ink, `#525866` muted, `#E4E4E7` hairline borders.
   - **Night Streetlight (`data-theme="dark"`):** `#0E1116` surface, `#161B22` card, `#F4F4F5` ink, `#9CA3AF` muted, `#272D38` borders.
   - **Semantic Accents:** NYC DOT Red (`#DC2626` / `#EF4444` — sign discrepancies, Ghost Broom, Ticket Shield), Sodium Amber (`#F59E0B` — active ASP windows, Broom Radar, bounty points), Park Emerald (`#059669` / `#10B981` — ASP suspended, verified clean, confirm), Civic Cobalt (`#2563EB` / `#3B82F6` — DSNY SweepNYC GPS, live user location, Mon/Thu badge).
   - **Compact Controls & Typography:** Use Tailwind CSS + Lucide / bespoke monoline curb SVGs, compact `30–34px` (`h-8`) rounded controls (`rounded-lg` / `rounded-full`), `>= 12px` (`text-xs`) text floor, and `tabular-nums` for coordinates, distances, schedules, and hashes.
   - **Location-First & Game-Loop Transparency:** Auto-center on live GPS inside NYC with dynamic pan/zoom search (`Search this area`) and free **NYC Planning Labs Geosearch** autocomplete, plus graceful out-of-NYC fallback. Explain escrow (`+10 PTS`), `2x` delta bounties, review votes (`+2 PTS`), and Tier 2 progression via the 3-step onboarding sheet and clickable Tier HUD popover.
4. **Bilingual `EN | ES` From Day One:**
   - Every UI label, quest prompt, camera framing notice, onboarding step, Tier tooltip, verification verdict, and error string must live in `web/src/messages/en.json` and `web/src/messages/es.json` with strict 1:1 key parity. Zero hardcoded user-facing English strings in React components.
5. **Server-Enforced Privacy & PII/ALPR Scrubbing:**
   - Live in-app camera only (`getUserMedia`, `capture_source = 'in_app_camera'`); client Web Worker strips EXIF and encodes WebP (`<= 1600px`, `<= 180 KB`).
   - Backend **never** trusts client privacy stripping alone: `pii_scrubber.py` re-decodes every uploaded image, detects and blurs **both bystander faces (YuNet ONNX)** and **vehicle license plates (tiled YOLOv9-tiny 384 ONNX)**, strips 100% of residual EXIF/XMP/GPS metadata, and stores raw uploads in a **private** S3/MinIO bucket.
   - Armchair review uses short-lived (`15 min`) signed `GET` URLs; public media URLs are exposed **only** after `status = 'verified'` and immediately revoked (`pii_redacted = true`) if flagged `flag_pii`.
6. **Consensus & Reputation Hardening:**
   - Zero-point / unproven submitters (`points_balance = 0` or `accepted_captures = 0`) require **>= 3 distinct confirming reviewers** and `confirm_weight >= 2.50`; established contributors require **>= 2 distinct confirming reviewers** and `confirm_weight >= 2.50`.
   - Tier 1 (`0.75`) -> Tier 2 (`1.00`, instant Trusted Broom Radar) auto-promotes at `>= 5` accepted captures, `< 20%` rejection rate, and `>= 80%` canary accuracy across `>= 2` real canaries. Tier 3 Steward (`1.50`) is manual-grant only.

## 2. Verification Gates

- **Gate 1 (Infrastructure, Schema & Idempotent Socrata ETL):**
  - PostgreSQL 16 + PostGIS and MinIO boot cleanly (`docker compose up -d db minio minio-init` or `./scripts/dev.ps1 up`).
  - `python -m etl.sync_socrata --fixture` and `python -m etl.sync_asp --fixture` each run twice and produce identical row counts in `canonical_assets` with normalized boroughs, non-null geometries, `EPSG:2263 -> 4326` sign projection, and CSCL `MultiLineString` blockfaces (`pytest tests/test_gate1_etl.py`).
- **Gate 2 (Backend API, PII/ALPR Scrubbing, Anti-Fraud & Consensus — `pytest`):**
  - Transit + ASP geofence pass/fail (`40m` entrances/elevators, `120m` surface platforms, `25m` ASP sign poles, `45m` ASP blockfaces), ASP time-fence validation, `> 45 m/s` bidirectional impossible-travel rejection, underground breadcrumb pass/fail (`anchor_age_sec <= 600`), and 64-bit dHash (`Hamming <= 5`) primary + anchor duplicate blocking.
  - Server-side EXIF stripping + YuNet face blur + YOLOv9 license-plate blur + private bucket signed URL gating.
  - Consensus state machine (`verified`, `rejected`, `disputed`, `flag_pii` revocation, `< 600ms` / `< 80%` canary shadow-throttle to `0.10`, `2x` `is_delta_change` payout with cooldown & daily blockface cap).
  - `GET /api/v1/export/verified.geojson` and `GET /api/v1/export/ticket-shield/{asset_id}` return valid CC BY 4.0 outputs with immutable DOT snapshots, SHA-256 + HMAC receipts, and MTA/DSNY discrepancy flags (`pytest`).
- **Gate 3 (Bilingual Offline-First PWA — `playwright`):**
  - `EN <-> ES` locale switching with zero missing translation keys (`en.json` === `es.json`) on both `/[locale]` and `/[locale]/asp`.
  - Offline camera capture queued into IndexedDB (`Dexie.js`) while offline, then auto-flushed to FastAPI/MinIO upon reconnect.
  - Peer-review quorum completion in the Verify Queue promoting both Transit and 2-shot Ticket Shield ASP assets into `/api/v1/export/verified.geojson` and unlocking the printable DOF Hearing Packet (`npm run test:e2e`).

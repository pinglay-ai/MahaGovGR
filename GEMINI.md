---
description: Production rules for MahaGov GBD Pulse — Google Cloud Run (asia-south1 Mumbai) + Vercel (bom1) + Turso Cloud DB + GitHub Actions.
---

# Cloud Production Rules: Maharashtra Government Business Intelligence Monitor (Kotak GBD Workflow Prototype)

## 1. Product Owner Profile & Autonomous Cloud Delivery
- Non-technical banking stakeholder & hackathon reviewers requiring 24/7 shared cloud URLs on **Google Cloud Run (`asia-south1` Mumbai)** and **Vercel (`bom1` Mumbai)**.
- Handle Python/Node package resolution, Vite builds, FastAPI routing, Turso cloud database schema migrations, container builds, and deployments autonomously.

## 2. Dual-Region Mumbai Cloud Architecture (Cloud Run + Vercel + Turso + GitHub Worker)
- **Primary Unified Container (`asia-south1` Mumbai Cloud Run)**: Multi-stage `Dockerfile` running as non-root `appuser` (`UID 10001`), bundling compiled React 19 Vite SPA (`dist/`), FastAPI (`app.py` / `api/index.py`), and headless Playwright Chromium (`20 MB` direct PDF uploads + dual-mode Vertex AI `gemini-3.8-flash`).
- **24/7 Serverless Mirror (`bom1` Mumbai Vercel)**: Lean FastAPI ASGI entrypoint (`api/index.py`) + static `dist/` (`vercel.json` pinned to `["bom1"]`, zero Playwright binary bloat, `<45s` bounded timeouts).
- **Shared 24/7 Cloud Database (Turso libSQL via `turso_http.py`)**: Connects to `TURSO_DATABASE_URL` + `TURSO_AUTH_TOKEN` over HTTPS Hrana `/v2/pipeline` with interactive `baton` transaction atomicity (`BEGIN`/`COMMIT`/`ROLLBACK`), falling back to local SQLite WAL (`data/maharashtra_gbd.db`, gitignored) offline. Enforces unique `gr_code` constraints.
- **08:00 AM IST Scheduled Worker (`.github/workflows/daily_run.yml`)**: Runs Tier 1 Playwright `.gov.in` scraping + Tier 2 Orgpedia mirror fallback + `gemini-3.8-flash` multimodal PDF extraction + schedule-gated Resend/SMTP morning email dispatch + Dead-Man failure alert (`sys.exit(1)` on error).

## 3. Multi-User Security & Data Integrity
- **Frictionless Evaluation + Protected Live Mutations**: All 7 dashboard tabs, `Preview Demo Dataset`, and `Live AI Workbench` stay open for reviewers (protected by proxy-safe `_client_ip` sliding-window rate limits, `%PDF` magic-byte checks, and IP-pinned DNS-rebinding SSRF guards). Live `production` alert updates (`PATCH /api/intelligence/alerts/{id}`) and outbound `/api/send-email` require `TEAM_ACCESS_PASSCODE` via a signed `HttpOnly` cookie (`SESSION_SECRET` HMAC), failing closed (`503`) if unset and ignoring caller-supplied email recipient overrides.
- **Strict Live vs. Demo Quarantine**: Default `APP_MODE=production`. Isolate showcase data strictly inside `demo_sandbox.db` behind the per-tab `Preview Demo Dataset` toggle (`X-Kotak-Data-Mode: demo`).

## 4. Banking-Grade Marathi Multimodal Extraction
- Send raw `application/pdf` bytes directly to `gemini-3.8-flash` (`google-genai` SDK, Vertex AI + API-key dual mode) to parse Devanagari tables, stamps, and numerals (`1 Cr = 100 Lakh`).
- Enforce Pydantic + deterministic banking guardrails: separate `total_scheme_outlay_crores` from `current_sanctioned_release_crores`; clamp `Corrigendum (Shuddhipatrak)`, `Policy Circular`, treasury re-appropriations/surrenders, `IAS/Officer Transfer`, and pre-approval `विकास कामांची निवड` work-selection GRs (without `निधी वितरित`) to `₹0.00 Cr` immediate release; record verbatim financial proof + page number; disambiguate Pune MIDCs from municipal councils; and verify 14-day IAS transfers via per-officer `grounding_supports` URLs.

## 5. Verification Standard
- Verify `14/14` `pytest` tests, `npm run lint`, `npm run build`, and desktop (`1280px`) + mobile (`375px`) browser flows across all 7 tabs before final sign-off.

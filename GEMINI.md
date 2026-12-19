---
description: Multi-user 24/7 Vercel (bom1 Mumbai) + Turso Cloud DB + GitHub Actions production rules for Kotak Mahindra Bank GBD Maharashtra Intelligence Monitor.
---

# Cloud Production Rules: Maharashtra Government Business Intelligence Monitor (Kotak GBD)

## 1. Product Owner Profile & Autonomous Cloud Delivery
- The user is a non-technical banking stakeholder requiring a 24/7 shared cloud URL on Vercel for multiple Kotak GBD team members.
- Handle Python/Node package resolution, Vite builds, FastAPI serverless routing, Turso cloud database schema migrations, and Vercel CLI configuration autonomously.

## 2. Decoupled Cloud Architecture (Vercel Web + Turso Shared DB + GitHub Worker)
- **Web & API Hosting (Vercel `bom1` Mumbai)**: Consolidate the web backend into a Vercel-ready Python FastAPI ASGI entrypoint (`api/index.py`) alongside the compiled React Vite frontend (`dist/`), configured via `vercel.json` with `"regions": ["bom1"]`. Do NOT bundle Playwright/Chromium binaries into the Vercel serverless bundle (must stay well below Vercel's 500 MB Python limit).
- **Shared 24/7 Cloud Database (Turso libSQL)**: Upgrade `database.py` to connect to `TURSO_DATABASE_URL` + `TURSO_AUTH_TOKEN` in production (falling back to local SQLite `data/maharashtra_gbd.db` only during offline local dev). Enforce unique `gr_code` constraints so multiple team members and scheduled runs share one source of truth without duplicates.
- **Background Ingestion & 8:00 AM Email Worker (GitHub Actions)**: Run heavy Playwright `.gov.in` scraping + Orgpedia mirror fallback + batch Gemini PDF extraction + Resend HTML email dispatch inside `.github/workflows/daily_run.yml` writing directly to Turso. Wire `/api/sync-now` on Vercel to trigger `daily_run.yml` via GitHub's `workflow_dispatch` REST API (`GITHUB_WORKFLOW_TOKEN`) and report live run status from Turso's `run_history` table.

## 3. Multi-User Security & Data Integrity
- **Team Access Gate**: Implement a clean Kotak-branded login gate requiring `TEAM_ACCESS_PASSCODE` (stored strictly in server environment variables) that issues an encrypted `HttpOnly` cookie before allowing access to any `/api/*` data, live PDF analysis, or manual sync triggers.
- **Strict Live vs. Demo Quarantine**: Default `APP_MODE=production`. Never mix mock seed data into live Turso tables or morning email briefings; isolate demo data behind an explicit UI "Preview Demo Dataset" switch.
- **Large Scanned PDF Handling**: Support both direct `.gov.in` PDF URL fetching and file uploads in `LiveAIAnalyzer` (configured for `VERCEL_SUPPORT_LARGE_REQUEST_BODY=1` plus client-side size guardrails).

## 4. Banking-Grade Marathi Multimodal Extraction
- Use `google-genai` with an explicit versioned Gemini model ID server-side, sending raw `application/pdf` bytes directly to Gemini to parse Devanagari tables, scans, and digits accurately.
- Enforce Pydantic schemas separating `total_scheme_outlay_crores` from `current_sanctioned_release_crores`, flagging `Shuddhipatrak` corrigendums, recording verbatim quote + page number proof, tagging Pune entities (PMC, PCMC, PMRDA, SARTHI Pune, ZP Pune, MahaMetro Pune, Pune MIDCs), and combining GAD GRs with Google Search-grounded IAS transfer tracking.

## 5. Verification Standard
- Test locally and via `/browser` across login gate, all 7 dashboard tabs, PDF URL/file analysis, and HTML email rendering before running Vercel deployment checks.
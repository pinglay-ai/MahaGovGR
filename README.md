# Maharashtra Government Business Intelligence Monitor (MahaGov GBD Pulse)

> **Multimodal Marathi GR & Public-Finance Intelligence Platform** — tracking official Maharashtra Government Resolutions (`gr.maharashtra.gov.in`), real sanctioned tranche releases, Pune metropolitan & MIDC mandates, scheme expansions, and verified IAS officer transfers using **Google Gemini 3.8 Flash** on **Google Cloud Run (`asia-south1` Mumbai)**.
>
> *Disclaimer: Independent open-source hackathon prototype (`Apache-2.0`) built for **Gemini 4 Sprints – Pune Edition** using 100% public Government of Maharashtra resolutions (`gr.maharashtra.gov.in` & `orgpedia/mahGRs`). Institutional "Kotak GBD" UI labels illustrate a commercial government-banking workflow and are not an official product of, or endorsed by, Kotak Mahindra Bank Ltd.*

---

## Live Cloud Deployments & Demo Video

- **Primary (Google Cloud Run `asia-south1` Mumbai + Vertex AI `gemini-3.8-flash`):** https://kotak-maha-gbd-monitor-304493249304.asia-south1.run.app
- **24/7 Permanent Cloud Mirror (Vercel `bom1` Mumbai + Turso Cloud):** https://kotak-mahagov-gbd.vercel.app
- **1080p Narrated Demo Video (`1m50s` MP4):** https://github.com/pinglay-ai/MahaGovGR/releases/tag/v2.1.0 (Direct file: https://github.com/pinglay-ai/MahaGovGR/releases/download/v2.1.0/MahaGov_GBD_Pulse_Demo.mp4)

---

## Architecture Overview

```text
+-------------------------------------------------------------------------+
| 1. Unified Cloud Run Mumbai Container (Dockerfile -> asia-south1 :8080) |
|    & 08:00 AM IST Worker (.github/workflows/daily_run.yml)              |
|    - Tier 1: Playwright Chromium -> gr.maharashtra.gov.in PDFs          |
|    - Tier 2: Orgpedia GitHub mirror fallback (zero fake fallback rows)  |
|    - Dual-Mode Gemini 3.8 Flash Multimodal PDF (Vertex AI + API Key)    |
|    - Google Search-grounded Maharashtra IAS transfer verification       |
|    - Resend HTTPS / SMTP morning HTML briefing + Dead-Man failure alert |
+------------------------------------+------------------------------------+
                                     |
                                     v
+-------------------------------------------------------------------------+
| 2. Shared 24/7 Cloud Database (Turso libSQL via Hrana HTTPS)            |
|    - Pure-HTTPS SQLAlchemy dialect (`turso_http.py`, zero Rust wheel)   |
|    - Unique `gr_code` + `pdf_sha256` deduplication + SQLite WAL fallback|
|    - Strict quarantine: Demo Sandbox (`demo_sandbox.db`) isolated       |
+------------------------------------+------------------------------------+
                                     |
                                     v
+-------------------------------------------------------------------------+
| 3. 7-Tab Intelligence Portal (React 19 + Tailwind CSS 4 + FastAPI)      |
|    - Executive Overview, Fund Flow & GRs, Pune Watch, Scheme Tracker,   |
|      IAS Transfers, Live AI Workbench (20 MB PDF), Daily Email Briefing |
|    - Per-tab `X-Kotak-Data-Mode: demo` preview without touching live DB |
|    - DNS/IP SSRF guard, PII email masking, & `/api/send-email` PIN gate |
+-------------------------------------------------------------------------+
```

---

## Key Banking-Grade Safeguards

1. **Outlay vs. Sanctioned Release Separation**: Distinguishes multi-year `total_scheme_outlay_crores` announcements from immediate `current_sanctioned_release_crores` money in motion. `Corrigendum (Shuddhipatrak)`, `Policy Circular`, and `IAS/Officer Transfer` orders force `current_sanctioned_release_crores = 0.0`.
2. **Verbatim Marathi Proof**: Every financial extraction records `verbatim_financial_proof`, `proof_page_number`, and `verification_confidence` (`High` vs `Verify_PDF`), handling Devanagari digits (`०-९`) and Lakh-to-Crore conversion (`1 Cr = 100 Lakh`).
3. **Dedicated Pune & Western Maharashtra Radar**: Tracks `PMRDA`, `PMC`, `PCMC`, `MahaMetro Pune`, `SARTHI Pune`, `ZP Pune`, `Pune Smart City`, and Pune MIDCs (`Hinjawadi`, `Chakan`, `Ranjangaon`, `Talegaon`), mapping each lead to GBD banking products (`SNA-SPARSH`, `Single Nodal Account`, `CNA`, `Escrow/SPV`, `CASA Float`, `DBT Mandate`, `Signatory Transition`).
4. **Strict Live vs. Demo Quarantine**: Defaults to `APP_MODE=production` with zero synthetic seed rows. Toggling **Preview Demo Dataset** scopes only that browser tab via `X-Kotak-Data-Mode: demo` against `demo_sandbox.db` and blocks live email dispatch.

---

## Quick Start (One Command)

```bash
cp .env.example .env   # Add GEMINI_API_KEY or GOOGLE_GENAI_USE_VERTEXAI=true + GOOGLE_CLOUD_PROJECT
./start.sh             # Auto-creates .venv, builds dist/, serves UI + API on :3000
```

---

## Project Layout

```text
.
├── Dockerfile                             # Multi-stage Node 22 + Python 3.11 + Playwright Cloud Run image
├── api/index.py                           # FastAPI ASGI server + Vercel entrypoint + SSRF/PIN guards
├── app.py                                 # Unified Uvicorn launcher (0.0.0.0:$PORT, default 8080)
├── database.py                            # 11 SQLAlchemy ORM models, Turso/WAL engines & ledger
├── turso_http.py                          # Pure-HTTPS Turso Hrana v2 DBAPI2 + SQLAlchemy dialect
├── demo_seed.py                           # Quarantined showcase dataset for demo_sandbox.db only
├── ingestion.py                           # 3-Tier live GR ingestion (Playwright -> Orgpedia)
├── ai_extractor.py                        # Dual-mode Gemini 3.8 Flash multimodal PDF & grounded IAS radar
├── processor.py                           # Deduplicated scoring, alert engine & pipeline runner
├── email_generator.py                     # Resend HTTPS / SMTP HTML briefing & Dead-Man alert
├── config.yaml                            # Scoring weights, Pune entities & product mapping rules
├── vercel.json                            # Mumbai (bom1) serverless routing mirror
├── requirements.txt                       # Lean web/API Python dependencies
├── requirements-worker.txt                # Container/worker dependencies (+ Playwright)
├── requirements-dev.txt                   # Test & development dependencies (+ pytest, httpx)
└── .github/workflows/daily_run.yml        # 08:00 AM IST automated ingestion & email workflow
```

## License

Licensed under the [Apache License, Version 2.0](LICENSE).

# Maharashtra Government Business Intelligence Monitor (MahaGov GBD Pulse)

> **Turning Scanned Marathi State PDFs into Verified Public-Finance Intelligence** — powered by **Google Gemini 3.8 Flash** Multimodal Document Vision on **Google Cloud Run (`asia-south1` Mumbai)**.
>
> *Disclaimer: Independent open-source hackathon prototype (`Apache-2.0`) built for **Gemini 4 Sprints – Pune Edition** using 100% public Government of Maharashtra resolutions (`gr.maharashtra.gov.in` & `orgpedia/mahGRs`). Institutional "Kotak GBD" UI labels illustrate a realistic government-banking workflow and are not affiliated with or endorsed by Kotak Mahindra Bank Ltd.*

---

## Live Cloud Deployments & Demo Video

- **Primary Live App (Google Cloud Run `asia-south1` Mumbai + Vertex AI `gemini-3.8-flash`):** https://kotak-maha-gbd-monitor-304493249304.asia-south1.run.app
- **24/7 Permanent Cloud Mirror (Vercel `bom1` Mumbai + Turso Cloud):** https://kotak-mahagov-gbd.vercel.app
- **Narrated 1080p Demo Video (`1m50s` MP4 — Direct Inline Stream):** https://storage.googleapis.com/geminisprints26pnq-4824-demo/MahaGov_GBD_Pulse_Demo.mp4
- **GitHub Release Archive (`v2.1.0`):** https://github.com/pinglay-ai/MahaGovGR/releases/tag/v2.1.0

---

## What Problem Does This Solve? (Plain-English Overview)

Across **34 real Government of Maharashtra orders** published over a six-week window, **₹57,907.7 Crore** (~USD 6.8 Billion; *1 Crore = 10 Million INR*) appears in headlines and budget tables—yet only **₹895.4 Crore (`1.5%`)** is actual cash authorized to move today. Standard OCR and generic LLM prompts overestimate real cash flow by **more than 60x**.

1. **What is a Maharashtra Government Resolution (GR)?**
   Whenever the Government of Maharashtra approves public spending (metro lines, city water pipes, student scholarships) or appoints senior administrators, it publishes a legally binding Marathi PDF (*Shasan Nirnay*) on `gr.maharashtra.gov.in`.
2. **Why do banks and civic teams track GRs?**
   Every public project or state scheme must open a dedicated institutional bank account (such as a Construction Escrow account or a Scheme Nodal account) at an authorized bank to hold funds and pay contractors or beneficiaries. Relationship teams race to spot genuine fund releases within 24 hours.
3. **Why generic AI fails on `.gov.in` PDFs:**
   - **Deferred Clause Traps:** A resolution announces ₹20 Cr on Page 1, while **Clause 14 on Page 4** (*"निधी वितरणाबाबतचे आदेश स्वतंत्रपणे टप्प्या-टप्प्याने निर्गमित करण्यात येतील"*) defers actual cash disbursement to future orders (`₹0` today).
   - **Typo Amendments (*Shuddhipatrak* / Corrigendums):** Fixing a clerical code on an old ₹32,679 Cr order moves `₹0` new cash.
   - **Treasury Book Adjustments (*पुस्तकी समायोजन*):** Paper offsets between utility ledgers move `₹0` through real bank accounts.
   - **Scanned Devanagari Tables & Units:** Legacy Marathi fonts, Devanagari numerals (`रु. ३५.८८ कोटी`), and mixed Lakh/Crore units (`1 Cr = 100 Lakh`) break text-only parsers.

| Dashboard Term | Plain-English Meaning |
| :--- | :--- |
| **Sanctioned Release vs. Envelope Outlay** | **Sanctioned Release (`₹895.4 Cr`)** is real cash unlocked *today*; **Envelope Outlay (`₹57,907.7 Cr`)** is the multi-year ceiling or paper announcement. |
| **Corrigendum (*Shuddhipatrak*)** | An amendment fixing a typo or budget code on an earlier order—clamped to **₹0.00 Cr** new cash. |
| **Escrow / SNA / DBT** | Institutional account types: **Escrow/SPV** (project construction account), **SNA / SNA-SPARSH** (scheme nodal account), **DBT** (direct citizen payouts). |
| **IAS Transfers (*Signatory Transition*)** | Reassignment of a senior civil servant (e.g., City Commissioner or Collector), changing bank account signing authority. |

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
|    - Transactional HTTPS SQLAlchemy dialect (`turso_http.py`, Hrana v2) |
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
|    - IP-pinned SSRF guard, `%PDF` magic check, non-root `UID 10001`     |
+-------------------------------------------------------------------------+
```

---

## Reproducibility & Verification Guide

### 1. One-Command Local Run
```bash
git clone https://github.com/pinglay-ai/MahaGovGR.git
cd MahaGovGR
cp .env.example .env   # Set GEMINI_API_KEY (or GOOGLE_GENAI_USE_VERTEXAI=true + GOOGLE_CLOUD_PROJECT)
./start.sh             # Creates .venv, builds React dist/, serves UI + API on http://localhost:3000
```

### 2. Automated Verification Suite (`14/14` Production Readiness Tests + TypeScript Build)
```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest -v    # Verifies financial clamps, SSRF guards, Turso rollback atomicity, & demo quarantine
npm run lint && npm run build
```

### 3. Container Build & Cloud Run Deployment (`asia-south1` Mumbai)
```bash
docker build -t mahagov-gbd-pulse .
docker run --rm -p 8080:8080 --env-file .env mahagov-gbd-pulse
```
See [SETUP.md](SETUP.md) and [DAILY_OPERATIONS.md](DAILY_OPERATIONS.md) for full Google Cloud Run, Turso Cloud, Vercel `bom1`, and `08:00 AM IST` GitHub Actions setup.

---

## Project Layout

```text
.
├── Dockerfile                             # Multi-stage Node 22 + Python 3.11 + Playwright non-root image
├── api/index.py                           # FastAPI ASGI server + Vercel entrypoint + SSRF/PIN guards
├── app.py                                 # Unified Uvicorn launcher (0.0.0.0:$PORT, default 8080)
├── database.py                            # 11 SQLAlchemy ORM models, Turso/WAL engines & ledger
├── turso_http.py                          # Transactional HTTPS Turso Hrana v2 DBAPI2 + SQLAlchemy dialect
├── demo_seed.py                           # Quarantined showcase dataset for demo_sandbox.db only
├── ingestion.py                           # 3-Tier live GR ingestion (Playwright -> Orgpedia)
├── ai_extractor.py                        # Dual-mode Gemini 3.8 Flash multimodal PDF & grounded IAS radar
├── processor.py                           # Deduplicated scoring, alert engine & incremental watermark runner
├── email_generator.py                     # Resend HTTPS / SMTP HTML briefing & Dead-Man alert
├── config.yaml                            # Scoring weights, Pune entities & product mapping rules
├── tests/test_production_readiness.py     # 14 automated guardrail, security & isolation tests
├── vercel.json                            # Mumbai (bom1) serverless routing mirror
└── .github/workflows/daily_run.yml        # 08:00 AM IST automated ingestion & email workflow
```

## License

Licensed under the [Apache License, Version 2.0](LICENSE).

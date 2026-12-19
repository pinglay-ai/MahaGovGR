# Setup & Cloud Deployment Guide

## Prerequisites

- **Python 3.11+** and **Node.js 20+**
- **Gemini Credentials** (either **Vertex AI** `GOOGLE_GENAI_USE_VERTEXAI=true` + `GOOGLE_CLOUD_PROJECT`, or **Google AI Studio** `GEMINI_API_KEY`)
- **Turso Cloud DB** (`TURSO_DATABASE_URL` + `TURSO_AUTH_TOKEN` for shared 24/7 production state)
- **Resend API Key** (`RESEND_API_KEY`) or **SMTP** credentials for 08:00 AM IST email delivery

---

## 1. Local Setup & Test Suite

```bash
cp .env.example .env
# Populate GEMINI_API_KEY (or Vertex AI project) and optional TURSO_* / RESEND_API_KEY

./start.sh
```

`./start.sh` creates `.venv`, installs `requirements.txt`, compiles the React frontend (`npm run build` -> `dist/`), and serves both the dashboard and `/api/*` endpoints from a single FastAPI process at `http://localhost:3000`.

For full local Playwright `.gov.in` scraping and automated tests:
```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/playwright install chromium
.venv/bin/pytest -v
```

---

## 2. Google Cloud Run (`asia-south1` Mumbai) Unified Container Deployment

`Dockerfile` packages the compiled Vite frontend (`dist/`), FastAPI server (`app.py` / `api/index.py`), and headless Playwright Chromium into a single Mumbai container supporting 20 MB direct Marathi PDF uploads and dual-mode Vertex AI (`gemini-3.8-flash`):

```bash
gcloud services enable run.googleapis.com aiplatform.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com
gcloud run deploy kotak-maha-gbd-monitor \
  --source . \
  --region asia-south1 \
  --allow-unauthenticated \
  --memory 2Gi \
  --timeout 300 \
  --port 8080 \
  --set-env-vars APP_MODE=production,GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=YOUR_GCP_PROJECT,GOOGLE_CLOUD_LOCATION=global,GEMINI_MODEL=gemini-3.8-flash
```

---

## 3. Turso Cloud Database Provisioning

```bash
turso db create mahagovgr-db --location bom
turso db show mahagovgr-db --url
turso db tokens create mahagovgr-db
```

Set `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` in Cloud Run, Vercel, and GitHub Actions Secrets. Tables and idempotent schema migrations run automatically on startup via `init_db()`.

---

## 4. Vercel (`bom1` Mumbai) Mirror & GitHub Actions 08:00 AM IST Worker

1. **Vercel (`bom1`)**: `vercel.json` deploys the lean serverless Python API (`api/index.py`) + static SPA (`dist/`). Direct browser uploads on `.vercel.app` automatically adjust to Vercel's `4.4 MB` payload cap while supporting `20 MB` server-side `.gov.in` PDF URL fetching.
2. **Access & Abuse Protection**: All 7 dashboard tabs, the `Preview Demo Dataset` sandbox toggle, and `Live AI Workbench` are open for frictionless evaluation (protected by per-IP rate limits and DNS/IP SSRF validation), while outbound `/api/send-email` requires `TEAM_ACCESS_PASSCODE` (`HttpOnly` signed session cookie) and `/api/intelligence/email-preview` masks recipient email addresses until unlocked.
3. **GitHub Actions Cron (`.github/workflows/daily_run.yml`)**: Runs daily at `02:30 UTC` (**08:00 AM IST**) and dispatches a plain-text Dead-Man alert on failure.

#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
  echo "ERROR: .env file not found in project root." >&2
  exit 1
fi

echo "==> 1. Checking Vercel CLI authentication..."
if ! .venv/bin/python -c '
import subprocess, sys
try:
    r = subprocess.run(["npx", "--yes", "vercel@latest", "whoami"], capture_output=True, text=True, timeout=8)
    sys.exit(0 if r.returncode == 0 else 1)
except subprocess.TimeoutExpired:
    sys.exit(1)
'; then
  echo "==> Please complete the one-time Vercel browser sign-in below:"
  npx --yes vercel@latest login
fi

echo "==> 2. Linking Vercel project (kotak-mahagov-gbd)..."
npx --yes vercel@latest link --yes --project kotak-mahagov-gbd

echo "==> 3. Syncing production environment variables from .env to Vercel..."
.venv/bin/python - <<'PY'
import subprocess
from dotenv import dotenv_values

vals = dotenv_values(".env")
keys = [
    "APP_MODE",
    "GEMINI_API_KEY",
    "GEMINI_MODEL",
    "TURSO_DATABASE_URL",
    "TURSO_AUTH_TOKEN",
    "RESEND_API_KEY",
    "EMAIL_FROM",
    "ALERT_RECIPIENT_EMAILS",
    "RECIPIENT_EMAILS",
    "GITHUB_REPOSITORY",
    "GITHUB_WORKFLOW_TOKEN",
    "TEAM_ACCESS_PASSCODE",
]
vals.setdefault("APP_MODE", "production")
vals.setdefault("GEMINI_MODEL", "gemini-3.8-flash")

for key in keys:
    raw = (vals.get(key) or "").strip()
    if not raw or raw.startswith(("MY_", "your_", "<")):
        continue
    proc = subprocess.run(
        [
            "npx",
            "--yes",
            "vercel@latest",
            "env",
            "add",
            key,
            "--environment",
            "production,preview",
            "--force",
            "--yes",
        ],
        input=raw.encode("utf-8"),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    if proc.returncode == 0:
        print(f"  ✓ Synced {key} (production, preview)")
    else:
        print(f"  ! Warning syncing {key}: {proc.stderr.decode('utf-8', 'ignore').strip()}")
PY

echo "==> 4. Building & deploying production bundle to Vercel (bom1 Mumbai)..."
npx --yes vercel@latest deploy --prod --yes

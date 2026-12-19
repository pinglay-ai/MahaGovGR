# ==============================================================================
# Stage 1: Build React 19 + Vite 6 Static Frontend (`dist/`)
# ==============================================================================
FROM node:22-slim AS frontend-builder

WORKDIR /build

COPY package.json package-lock.json ./
RUN npm ci

COPY index.html tsconfig.json vite.config.ts metadata.json ./
COPY src ./src
RUN npm run build

# ==============================================================================
# Stage 2: Unified Cloud Run Python 3.11 + FastAPI + Playwright Chromium Runtime
# ==============================================================================
FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    HOST=0.0.0.0 \
    APP_MODE=production \
    CLOUD_RUN_REGION=asia-south1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app

# Install Python worker + API dependencies and headless Chromium + OS libs
COPY requirements.txt requirements-worker.txt ./
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 ca-certificates \
    && pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements-worker.txt \
    && python -m playwright install --with-deps chromium \
    && chmod -R 755 /ms-playwright \
    && rm -rf /var/lib/apt/lists/*

# Copy backend modules, configuration, ledger seed, and compiled React SPA
COPY config.yaml app.py database.py turso_http.py demo_seed.py ingestion.py ai_extractor.py processor.py email_generator.py ./
COPY api ./api
COPY data/run_ledger.json ./data/run_ledger.json
COPY --from=frontend-builder /build/dist ./dist

RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8080

CMD ["python", "app.py"]

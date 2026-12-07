# GM FormPilot — Production Cloud Container (FastAPI + Playwright Chromium)
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    APP_ENV=production \
    FORCE_HEADLESS=true \
    HOST=0.0.0.0 \
    PORT=8000

WORKDIR /app

# Install system dependencies required by Playwright's Node driver & Chromium
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    ca-certificates \
    libatomic1 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --upgrade pip && \
    pip install -r requirements.txt && \
    playwright install-deps chromium && \
    playwright install chromium

# Copy application source
COPY app ./app
COPY static ./static
COPY seed_profile.json ./seed_profile.json

# Create runtime directories for SQLite & browser session
RUN mkdir -p /app/data /app/browser_session

EXPOSE 8000

# Bind to platform-provided $PORT (Render, Railway, Fly.io) or default 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]

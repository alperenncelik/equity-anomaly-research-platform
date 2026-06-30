# Dockerfile — AI hedge fund (scheduler + LangGraph pipeline + Telegram bot)
# Runs the always-on scheduler. Redis Stack is a separate service (compose).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=UTC

WORKDIR /app

# System timezone database — the scheduler uses tz "US/Eastern" for market-hours
# cron jobs, and the slim image ships no zoneinfo data.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

# Install Python deps first (better layer caching). All scientific deps ship
# manylinux wheels for cp312, so no compiler toolchain is needed.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt tzdata

# Copy the application (secrets via .env are provided at RUNTIME, not baked in —
# see .dockerignore which excludes .env).
COPY . .

# Persistent data (SQLite trade journal + equity snapshots) lives here; a named
# volume is mounted at this path by docker-compose so it survives restarts.
RUN mkdir -p /app/data

CMD ["python", "scheduler.py"]

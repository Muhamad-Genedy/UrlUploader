# ── Build stage ───────────────────────────────────────────────────────────────
FROM python:3.11-slim AS base

# Prevent Python from writing .pyc files and enable unbuffered output
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# ── System dependencies ──────────────────────────────────────────────────────
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        ffmpeg \
        aria2 \
        curl \
    && rm -rf /var/lib/apt/lists/*

# ── Non-root user ────────────────────────────────────────────────────────────
RUN groupadd -r botuser && useradd -r -g botuser -d /app -s /sbin/nologin botuser

# ── App directory ─────────────────────────────────────────────────────────────
WORKDIR /app

# ── Install Python dependencies ──────────────────────────────────────────────
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# ── Copy application code ────────────────────────────────────────────────────
COPY config.py auth.py stats.py utils.py \
     queue_manager.py downloader.py uploader.py bot.py ./

# ── Create download directory ─────────────────────────────────────────────────
RUN mkdir -p /tmp/downloads && chown -R botuser:botuser /tmp/downloads /app

# ── Switch to non-root user ──────────────────────────────────────────────────
USER botuser

# ── Health check ──────────────────────────────────────────────────────────────
HEALTHCHECK --interval=60s --timeout=10s --retries=3 \
    CMD python -c "import os; exit(0)"

# ── Run ───────────────────────────────────────────────────────────────────────
CMD ["python", "-u", "bot.py"]

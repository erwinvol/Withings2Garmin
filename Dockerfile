FROM python:3.11-slim

ARG VERSION=1.0.0
ARG REVISION=unknown
ARG CREATED=""

LABEL maintainer="erwinvol" \
      org.opencontainers.image.title="Withings2Garmin" \
      org.opencontainers.image.description="Local Withings Body Fit/Smart to Garmin Connect sync service (Playwright web pull + CSV/ZIP import with built-in cron scheduler)" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.created="${CREATED}" \
      org.opencontainers.image.source="https://github.com/erwinvol/Withings2Garmin" \
      org.opencontainers.image.licenses="MIT"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DATA_DIR=/data \
    GARMIN_TOKEN_DIR=/data/garmin_tokens \
    WITHINGS_PROFILE_DIR=/data/withings_profile \
    IMPORT_DIR=/data/imports \
    BROWSER_HEADLESS=true \
    SYNC_CRON="0 8,20 * * *" \
    SYNC_ON_STARTUP=true \
    SYNC_INTERVAL_MINUTES=60

WORKDIR /app

# Install baseline libraries required by Playwright's bundled Node driver on slim images
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    libatomic1 \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies and Playwright Chromium with system libraries
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

# Create persistent data directories
RUN mkdir -p /data/garmin_tokens /data/withings_profile /data/imports

# Copy application source
COPY src/ /app/src/

VOLUME ["/data"]

ENTRYPOINT ["python", "-m", "src.main"]
CMD ["--daemon"]

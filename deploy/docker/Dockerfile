FROM python:3.12-slim

ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    XDG_STATE_HOME=/data/state \
    AIPASS_PROFILE_DIR=/data/chrome-profile \
    AIPASS_DISPLAY=:98 \
    PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
      xvfb \
      x11vnc \
      novnc \
      websockify \
      ca-certificates \
      curl \
      procps \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt playwright \
    && playwright install --with-deps chromium \
    && chmod -R a+rX /ms-playwright \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 1000 --shell /bin/bash aipass \
    && mkdir -p /data/state /data/chrome-profile \
    && chown -R aipass:aipass /data /app

COPY --chown=aipass:aipass bridge.py protocol.py requirements.txt ./
COPY --chown=aipass:aipass extension/ ./extension/
COPY deploy/docker/entrypoint.sh /app/entrypoint.sh
COPY deploy/docker/aipass-vnc.sh /usr/local/bin/aipass-vnc
COPY deploy/docker/healthcheck.sh /usr/local/bin/aipass-healthcheck

RUN chmod 0755 /app/entrypoint.sh /usr/local/bin/aipass-vnc /usr/local/bin/aipass-healthcheck \
    && chown aipass:aipass /app/entrypoint.sh

USER aipass

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD ["/usr/local/bin/aipass-healthcheck"]

ENTRYPOINT ["/app/entrypoint.sh"]

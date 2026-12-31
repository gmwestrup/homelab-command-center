FROM python:3.12-slim

LABEL org.opencontainers.image.source="https://github.com/gmwestrup/homelab-command-center" \
      org.opencontainers.image.licenses="MIT"

# iproute2 provides `ip`, used to read the neighbor table.
# The Docker CLI is used only for read-only container listing, and only when CC_DOCKER=1.
RUN apt-get update \
    && apt-get install -y --no-install-recommends iproute2 util-linux \
    && rm -rf /var/lib/apt/lists/*
COPY --from=docker:cli /usr/local/bin/docker /usr/local/bin/docker

WORKDIR /app
COPY docker-entrypoint.sh ./
COPY command_center ./command_center
RUN mkdir -p /app/data

ENV CC_DB=/app/data/command-center.db \
    CC_HOST=0.0.0.0 \
    CC_PORT=8080 \
    HOME=/tmp \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD python -c "import os,urllib.request as u; u.urlopen('http://127.0.0.1:'+os.environ['CC_PORT']+'/api/health', timeout=4)"
ENTRYPOINT ["sh", "/app/docker-entrypoint.sh"]
CMD ["python", "-m", "command_center", "serve"]

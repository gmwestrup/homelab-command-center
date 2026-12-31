FROM python:3.12-slim

# iproute2 provides `ip`, used to read the neighbor table on Linux.
# The Docker CLI is copied from the official image and is used only for
# read-only container listing, and only when CC_DOCKER=1.
RUN apt-get update \
    && apt-get install -y --no-install-recommends iproute2 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=docker:cli /usr/local/bin/docker /usr/local/bin/docker

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY command_center ./command_center
RUN useradd --create-home commandcenter \
    && mkdir -p /app/data \
    && chown commandcenter /app/data
USER commandcenter

ENV CC_DB=/app/data/command-center.db \
    CC_HOST=0.0.0.0 \
    CC_PORT=8080 \
    PYTHONUNBUFFERED=1

EXPOSE 8080
CMD ["python", "-m", "command_center", "serve"]

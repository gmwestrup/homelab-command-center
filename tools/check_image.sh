#!/usr/bin/env bash
# Build the image, start it with a root-owned data folder, and check login and saving.
set -euo pipefail
IMAGE=homelab-command-center:check
docker build -t "$IMAGE" .
DATA=$(mktemp -d)
sudo chown root:root "$DATA"
trap 'docker rm -f hcc-check >/dev/null 2>&1 || true' EXIT
docker run -d --name hcc-check -p 127.0.0.1:18080:8080 -e CC_PASSWORD=ci-only -v "$DATA:/app/data" "$IMAGE"
URL=http://127.0.0.1:18080
for _ in $(seq 30); do curl -fs "$URL/api/health" && break; sleep 1; done || true
fail() { echo "FAILED: $1"; docker logs hcc-check; exit 1; }
curl -fs "$URL/api/health" >/dev/null || fail "health"
[ "$(curl -s -o /dev/null -w '%{http_code}' "$URL/api/assets")" = 401 ] || fail "page is open without the password"
[ "$(curl -s -o /dev/null -w '%{http_code}' -u admin:ci-only -H 'Content-Type: application/json' -d '{"name":"CI"}' "$URL/api/assets")" = 201 ] || fail "could not save"
docker run --rm --entrypoint sh -v /:/host:ro "$IMAGE" -c 'setpriv --reuid 1000 --regid 1000 --clear-groups python -c "
from command_center.health import read_health
r = read_health(\"ci\", 300); print(r); assert r[\"memory_total\"] and r[\"volumes\"]"' || fail "health"
docker exec hcc-check docker --version || fail "docker CLI missing"
docker exec hcc-check ip -V || fail "ip missing"
echo; echo "image OK"

#!/bin/sh
# Starts as root only to make the data folder writable, then drops to PUID:PGID.
set -e
PUID="${PUID:-1000}"
PGID="${PGID:-1000}"
if [ "$(id -u)" = "0" ] && [ "$PUID" != "0" ]; then
    chown -R "$PUID:$PGID" /app/data
    groups="$PGID"
    # The Docker socket is present only if you mounted it for container snapshots.
    if [ -S /var/run/docker.sock ]; then
        groups="$groups,$(stat -c %g /var/run/docker.sock)"
    fi
    exec setpriv --reuid "$PUID" --regid "$PGID" --groups "$groups" "$@"
fi
exec "$@"

"""Read-only container inventory from the Docker CLI.

This runs `docker ps -a` and never starts, stops or changes a container.
It needs the Docker CLI and access to a Docker daemon. Access to the Docker
socket is effectively root on the host, so it is off unless CC_DOCKER=1.
See SECURITY.md before enabling it.
"""

from __future__ import annotations

import json
import re
import subprocess

COMMAND = ["docker", "ps", "-a", "--no-trunc", "--format", "{{json .}}"]


class ContainerError(RuntimeError):
    pass


def parse_docker_ps(text: str) -> list[dict[str, str]]:
    """Parse the JSON-lines output of `docker ps --format '{{json .}}'`."""
    rows: list[dict[str, str]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        rows.append({
            "container_id": str(item.get("ID", "")),
            "name": str(item.get("Names", "")),
            "image": str(item.get("Image", "")),
            "state": str(item.get("State", "")),
            "status": str(item.get("Status", "")),
            "ports": str(item.get("Ports", "")),
        })
    return [r for r in rows if r["container_id"]]


def read_docker_ps() -> str:
    try:
        result = subprocess.run(COMMAND, capture_output=True, text=True, timeout=30, check=True)
    except FileNotFoundError as exc:
        raise ContainerError("the 'docker' command was not found") from exc
    except subprocess.CalledProcessError as exc:
        raise ContainerError(f"docker ps failed: {exc.stderr.strip()[:200]}") from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise ContainerError(f"docker ps failed: {exc}") from exc
    return result.stdout


PUBLISHED_RE = re.compile(r"(\[[0-9a-fA-F:]*\]|[0-9.]+):(\d+)(?:-(\d+))?->[\d-]+/tcp")
DATABASE_IMAGES = ("postgres", "mariadb", "mysql", "redis", "valkey", "mongo", "influxdb", "pgvecto")


def published_ports(ports: str) -> list[dict[str, object]]:
    """TCP ports reachable on the host, from the Ports column of `docker ps`."""
    found: dict[int, str] = {}
    for address, first, last in PUBLISHED_RE.findall(ports):
        host = "" if address in ("0.0.0.0", "[::]") else address
        for port in range(int(first), min(int(last or first), int(first) + 9) + 1):
            if port not in found or not host:
                found[port] = host
    return [{"port": port, "host": host} for port, host in sorted(found.items())]


def describe(row: dict[str, str]) -> dict[str, object]:
    """Add the fields the status page needs to a stored container row."""
    image = row["image"]
    if image.startswith("sha256:") or re.fullmatch(r"[0-9a-f]{12,64}", image):
        short = f"untagged ({image.replace('sha256:', '')[:12]})"
    else:
        short = image.split("@", 1)[0]
    health = "unhealthy" if "(unhealthy)" in row["status"] else ""
    return {
        "name": row["name"], "image": image, "image_short": short, "state": row["state"],
        "status": row["status"], "health": health, "published": published_ports(row["ports"]),
        "is_database": any(word in image.lower() for word in DATABASE_IMAGES),
    }

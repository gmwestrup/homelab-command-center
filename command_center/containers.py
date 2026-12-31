"""Read-only container inventory from the Docker CLI.

This runs `docker ps -a` and never starts, stops or changes a container.
It needs the Docker CLI and access to a Docker daemon. Access to the Docker
socket is effectively root on the host, so it is off unless CC_DOCKER=1.
See SECURITY.md before enabling it.
"""

from __future__ import annotations

import json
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

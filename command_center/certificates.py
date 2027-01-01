"""When the certificate of each https service ends.

A certificate is public: the server shows it to everyone who connects. Nothing is sent but the
start of a connection. The date is read from the certificate itself, because Python shows it
only for certificates that it trusts, and those at home are often made by the device itself.
"""

from __future__ import annotations

import json
import socket
import ssl
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from .db import Database

CHECK_HOURS = 12


def _next(data: bytes, at: int) -> tuple[int, bytes, int]:
    """One item of a certificate: (type, contents, where the next one starts)."""
    kind, length = data[at], data[at + 1]
    at += 2
    if length & 0x80:
        count = length & 0x7F
        if not 1 <= count <= 4:
            raise ValueError("Not a certificate")
        length = int.from_bytes(data[at:at + count], "big")
        at += count
    if at + length > len(data):
        raise ValueError("Not a certificate")
    return kind, data[at:at + length], at + length


def _date(kind: int, text: bytes) -> datetime:
    value = text.decode("ascii")
    if kind == 0x17:  # the short form has two digits for the year
        value = ("19" if value[:2] >= "50" else "20") + value
    return datetime.strptime(value, "%Y%m%d%H%M%SZ").replace(tzinfo=timezone.utc)


def read_certificate(data: bytes) -> dict[str, Any]:
    """{"from", "until", "own"}. own: made by the device itself. Raises ValueError when it is not understood."""
    try:
        inner = _next(_next(data, 0)[1], 0)[1]
        parts, at = [], 0
        while at < len(inner) and len(parts) < 7:
            kind, content, at = _next(inner, at)
            parts.append((kind, content))
        if parts[0][0] == 0xA0:  # the version, which old certificates leave out
            parts.pop(0)
        issuer, validity, subject = parts[2][1], parts[3][1], parts[4][1]
        kind, text, at = _next(validity, 0)
        start = _date(kind, text)
        kind, text, _ = _next(validity, at)
        return {"from": start.isoformat(), "until": _date(kind, text).isoformat(), "own": issuer == subject}
    except (IndexError, ValueError, UnicodeDecodeError):
        raise ValueError("The certificate was not understood") from None


def fetch(host: str, port: int) -> dict[str, Any]:
    context = ssl.create_default_context()
    context.check_hostname = False  # the question is only until when it is valid
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=8) as raw, context.wrap_socket(raw, server_hostname=host) as secure:
        return read_certificate(secure.getpeercert(binary_form=True) or b"")


def update(db: Database, now: datetime | None = None, ask=fetch) -> None:
    """Look at each certificate twice a day. One that cannot be read keeps what was known."""
    now = now or datetime.now(timezone.utc)
    known = json.loads(db.all_meta().get("certificates") or "{}")
    wanted = {s["name"]: s["target"] for s in db.list_services() if s["target"].lower().startswith("https://")}
    fresh = lambda row, target: row and row["target"] == target and now - datetime.fromisoformat(row["at"]) < timedelta(hours=CHECK_HOURS)
    due = [(name, target) for name, target in wanted.items() if not fresh(known.get(name), target)]
    if not due and set(known) == set(wanted):
        return

    def look(item: tuple[str, str]) -> dict[str, Any] | None:
        parts = urlsplit(item[1])
        try:
            return ask(parts.hostname or "", parts.port or 443)
        except (OSError, ValueError):
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        for (name, target), found in zip(due, pool.map(look, due)):
            before = known.get(name)
            kept = before if before and before["target"] == target else {"until": ""}
            known[name] = (found or kept) | {"target": target, "at": now.isoformat(timespec="seconds")}
    db.set_meta("certificates", json.dumps({n: r for n, r in known.items() if n in wanted}))


def listed(meta: dict[str, str], now: datetime | None = None) -> list[dict[str, Any]]:
    """Every certificate with the days it has left, the most urgent first."""
    now = now or datetime.now(timezone.utc)
    found = []
    for name, row in json.loads(meta.get("certificates") or "{}").items():
        if row.get("until"):
            left = datetime.fromisoformat(row["until"]) - now
            life = datetime.fromisoformat(row["until"]) - datetime.fromisoformat(row["from"])
            # Most are renewed by themselves with a third of their time left. Later than this, something is wrong.
            soon = left < min(timedelta(days=14), life / 5)
            found.append({"name": name, "until": row["until"], "days": left.days, "own": row["own"], "soon": soon})
    return sorted(found, key=lambda c: c["until"])


def ending(meta: dict[str, str], now: datetime | None = None) -> dict[str, str]:
    """Alerts by key. A certificate that a device made for itself is left out: browsers never trusted it."""
    return {f"certificate:{c['name']}|{c['until'][:10]}":
            f"The certificate of {c['name']} " + (f"ends on {c['until'][:10]}" if c["days"] >= 0 else f"ended on {c['until'][:10]}")
            for c in listed(meta, now) if c["soon"] and not c["own"]}

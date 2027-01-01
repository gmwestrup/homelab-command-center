"""Observation review: network devices wait here until a person links them to an asset.

Observations come from router or DHCP CSV files, or from an ARP scan of ranges you
list. Each interface is keyed by network label and normalized MAC address. Its IP
address is recorded as history and never used as an identity on its own. Linking an
interface to an asset is always a person's decision, and a confirmed link is never
changed by a later import.
"""

from __future__ import annotations

import csv
import io
import ipaddress
import re
import sqlite3
from typing import Any

from .db import Database, utcnow
from .oui import vendor_for_mac
from .register import insert_asset, normalize

SOURCES = ("Router", "DHCP", "ARP scan", "Other")


class LinkConflict(ValueError):
    pass


def observation_rows(content: str) -> tuple[list[tuple[str, str, str]], list[str], int]:
    """Parse observation CSV. Returns (accepted rows, row errors, duplicate count)."""
    reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff"), newline=""), strict=True)
    required, allowed = {"mac", "ip"}, {"mac", "ip", "hostname"}
    rows: set[tuple[str, str, str]] = set()
    accepted: list[tuple[str, str, str]] = []
    errors: list[str] = []
    skipped = 0
    try:
        headers = reader.fieldnames or []
        if len(set(headers)) != len(headers) or not required <= set(headers) <= allowed:
            raise ValueError("Use unique CSV headers mac, ip and optional hostname")
        for row in reader:
            line = reader.line_num
            if None in row or None in row.values():
                errors.append(f"Line {line}: Wrong number of columns")
                continue
            mac = row["mac"].strip().lower()
            if not re.fullmatch(
                r"(?:[0-9a-f]{12}|(?:[0-9a-f]{2}:){5}[0-9a-f]{2}|(?:[0-9a-f]{2}-){5}[0-9a-f]{2}|(?:[0-9a-f]{4}\.){2}[0-9a-f]{4})",
                mac,
            ):
                errors.append(f"Line {line}: Invalid MAC address")
                continue
            digits = re.sub(r"[:.\-]", "", mac)
            if digits == "000000000000" or int(digits[:2], 16) & 1:
                errors.append(f"Line {line}: MAC must be a unicast address")
                continue
            try:
                ip = ipaddress.ip_address(row["ip"].strip())
                if getattr(ip, "scope_id", None):
                    raise ValueError
            except ValueError:
                errors.append(f"Line {line}: Invalid IP address")
                continue
            hostname = row.get("hostname", "").strip()
            if hostname and not re.fullmatch(r"[A-Za-z0-9_.-]{1,253}", hostname):
                errors.append(f"Line {line}: Invalid hostname")
                continue
            entry = (":".join(digits[i:i + 2] for i in range(0, 12, 2)), str(ip), hostname)
            if entry in rows:
                skipped += 1
                continue
            rows.add(entry)
            accepted.append(entry)
    except csv.Error:
        raise ValueError(f"Malformed CSV near line {reader.line_num}") from None
    return accepted, errors, skipped


def import_observations(db: Database, data: dict[str, Any]) -> dict[str, Any]:
    network, source, content = (data.get(key) for key in ("network", "source", "csv"))
    if not all(isinstance(value, str) for value in (network, source, content)):
        raise ValueError("Network, source and CSV are required")
    network, source = network.strip().lower(), source.strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_. /-]{0,79}", network):
        raise ValueError("Enter a network label of up to 80 characters")
    if source not in SOURCES:
        raise ValueError("Choose Router, DHCP, ARP scan or Other as the source")
    rows, errors, skipped = observation_rows(content)
    with db.connect() as conn:
        batch = conn.execute(
            "INSERT INTO observation_imports (network, source, added, skipped, rejected) VALUES (?, ?, ?, ?, ?)",
            (network, source, len(rows), skipped, len(errors)),
        ).lastrowid
        for mac, ip, hostname in rows:
            conn.execute(
                "INSERT INTO observed_interfaces (network, mac) VALUES (?, ?) ON CONFLICT(network, mac) DO NOTHING",
                (network, mac),
            )
            conn.execute(
                """INSERT INTO observations (interface_id, import_id, ip, hostname)
                   SELECT id, ?, ?, ? FROM observed_interfaces WHERE network = ? AND mac = ?""",
                (batch, ip, hostname, network, mac),
            )
    return {"added": len(rows), "skipped": skipped, "rejected": len(errors), "errors": errors}


def observed_devices(db: Database, oui_table: dict[str, str] | None = None) -> list[dict[str, Any]]:
    with db.connect() as conn:
        devices = [
            dict(row)
            for row in conn.execute(
                """
                SELECT i.id, i.network, i.mac, i.asset_id, a.name AS asset_name,
                       o.ip, o.hostname, b.source, b.imported_at,
                       COALESCE((SELECT MAX(last_seen) FROM sightings s WHERE s.network = i.network AND s.mac = i.mac),
                                b.imported_at) AS seen_at
                FROM observed_interfaces AS i
                JOIN observations AS o ON o.id = (
                    SELECT id FROM observations WHERE interface_id = i.id ORDER BY id DESC LIMIT 1
                )
                JOIN observation_imports AS b ON b.id = o.import_id
                LEFT JOIN assets AS a ON a.id = i.asset_id
                ORDER BY i.asset_id IS NOT NULL, o.id DESC
                """
            )
        ]
    for device in devices:
        # A vendor is a suggestion from the MAC prefix, shown beside the MAC, never a link.
        device["vendor"] = vendor_for_mac(device["mac"], oui_table or {}) or ""
    return devices


def observation_history(db: Database, interface_id: int) -> list[dict[str, Any]]:
    with db.connect() as conn:
        history = [
            dict(row)
            for row in conn.execute(
                """
                SELECT o.ip, o.hostname, b.source, b.imported_at
                FROM observations AS o JOIN observation_imports AS b ON b.id = o.import_id
                WHERE o.interface_id = ? ORDER BY o.id DESC
                """,
                (interface_id,),
            )
        ]
    if not history:
        raise KeyError("Observed interface not found")
    return history


def identify(db: Database, interface_id: int, data: dict[str, Any]) -> dict[str, str]:
    """Link an observed interface to an existing asset, or create a new asset from it."""
    existing, new = data.get("asset_id"), data.get("new_asset")
    if existing is not None and isinstance(existing, str) and existing and new is None:
        record = None
    elif existing is None and isinstance(new, dict):
        record = normalize({
            "name": new.get("name"), "category": new.get("category"),
            "manufacturer": new.get("manufacturer"), "location": new.get("location"),
            "source": "Observation review",
        })
    else:
        raise ValueError("Choose an existing asset or enter a new asset")
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        interface = conn.execute(
            "SELECT asset_id FROM observed_interfaces WHERE id = ?", (interface_id,)
        ).fetchone()
        if interface is None:
            raise KeyError("Observed interface not found")
        if interface["asset_id"] is not None:
            if existing == interface["asset_id"]:
                return {"asset_id": existing}
            raise LinkConflict("This interface is already linked to an asset")
        if record is not None:
            insert_asset(conn, record)
            existing = record["id"]
        elif not conn.execute("SELECT 1 FROM assets WHERE id = ?", (existing,)).fetchone():
            raise KeyError("Asset not found")
        conn.execute("UPDATE observed_interfaces SET asset_id = ? WHERE id = ?", (existing, interface_id))
        record_link(conn, interface_id, "linked", existing)
    return {"asset_id": existing}


def record_link(conn, interface_id: int, action: str, asset_id: str) -> None:
    conn.execute(
        "INSERT INTO link_history (interface_id, action, asset_name, at) "
        "SELECT ?, ?, name, ? FROM assets WHERE id = ?",
        (interface_id, action, utcnow(), asset_id),
    )


MAC_IN_TEXT = re.compile(r"(?<![0-9a-f])[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}(?![0-9a-f])")


def link_matching(db: Database) -> dict[str, int]:
    """Link waiting devices whose MAC address is written on exactly one asset.

    A person starts this, and a person wrote the address on the asset. An address that
    appears on two assets is left for review, and existing links are never changed.
    """
    linked = 0
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        owners: dict[str, set[str]] = {}
        for row in conn.execute("SELECT id, mac FROM assets WHERE mac != ''"):
            for mac in MAC_IN_TEXT.findall(row["mac"].lower()):
                owners.setdefault(mac.replace("-", ":"), set()).add(row["id"])
        for row in conn.execute("SELECT id, mac FROM observed_interfaces WHERE asset_id IS NULL").fetchall():
            match = owners.get(row["mac"], set())
            if len(match) == 1:
                asset_id = next(iter(match))
                conn.execute("UPDATE observed_interfaces SET asset_id = ? WHERE id = ?", (asset_id, row["id"]))
                record_link(conn, row["id"], "linked", asset_id)
                linked += 1
    return {"linked": linked}


def unlink(db: Database, interface_id: int) -> dict[str, bool]:
    """Undo a link. The device goes back to the review queue and the asset is kept."""
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT asset_id FROM observed_interfaces WHERE id = ?", (interface_id,)).fetchone()
        if row is None:
            raise KeyError("Observed interface not found")
        if row["asset_id"] is None:
            raise ValueError("This device is not linked to an asset")
        record_link(conn, interface_id, "unlinked", row["asset_id"])
        conn.execute("UPDATE observed_interfaces SET asset_id = NULL WHERE id = ?", (interface_id,))
    return {"unlinked": True}


def link_history(db: Database, interface_id: int) -> list[dict[str, Any]]:
    with db.connect() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT action, asset_name, at FROM link_history WHERE interface_id = ? ORDER BY id DESC",
            (interface_id,))]


def delete_asset(db: Database, asset_id: str) -> dict[str, bool]:
    """Delete an asset. Its devices go back to the review queue."""
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        linked = conn.execute("SELECT id FROM observed_interfaces WHERE asset_id = ?", (asset_id,)).fetchall()
        for row in linked:
            record_link(conn, row["id"], "unlinked", asset_id)
        conn.execute("UPDATE observed_interfaces SET asset_id = NULL WHERE asset_id = ?", (asset_id,))
        conn.execute("DELETE FROM watched_assets WHERE asset_id = ?", (asset_id,))
        conn.execute("DELETE FROM service_checks WHERE name = ?", (f"asset:{asset_id}",))
        conn.execute("DELETE FROM alert_state WHERE key = ?", (f"device:{asset_id}",))
        if not conn.execute("DELETE FROM assets WHERE id = ?", (asset_id,)).rowcount:
            raise KeyError("Asset not found")
    return {"deleted": True}

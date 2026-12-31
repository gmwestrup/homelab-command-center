"""Asset register: the system of record for technology assets.

Assets are created and edited by people, or imported from CSV. Discovered network
devices never become assets on their own. They wait in the review queue (see
identity.py) until someone links them to an asset.
"""

from __future__ import annotations

import csv
import io
import re
import sqlite3
import uuid
from datetime import date
from typing import Any

from .db import FIELDS, Database

CATEGORIES = (
    "Unknown", "Computer", "NAS / Server", "Network equipment", "IoT",
    "Security", "Entertainment", "Peripheral", "Other",
)
STATUSES = ("Active", "Spare", "Repair", "Retired", "Unknown")


def normalize(data: dict[str, Any], asset_id: str | None = None) -> dict[str, str]:
    record = {key: str(data.get(key) or "").strip() for key in FIELDS}
    record["id"] = asset_id or record["id"] or uuid.uuid4().hex
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", record["id"]):
        raise ValueError("Invalid asset ID")
    if not record["name"] or len(record["name"]) > 160:
        raise ValueError("Name must be 1 to 160 characters")
    record["category"] = record["category"] or "Unknown"
    record["status"] = record["status"] or "Unknown"
    record["source"] = record["source"] or "Manual"
    if record["category"] not in CATEGORIES or record["status"] not in STATUSES:
        raise ValueError("Invalid category or status")
    for key in ("purchase_date", "warranty_end"):
        if record[key]:
            record[key] = date.fromisoformat(record[key]).isoformat()
    if any(len(value) > 4000 for value in record.values()):
        raise ValueError("Field exceeds maximum length")
    return record


def insert_asset(conn, record: dict[str, str]) -> None:
    conn.execute(
        "INSERT INTO assets VALUES (" + ",".join("?" for _ in FIELDS) + ")",
        [record[k] for k in FIELDS],
    )


def all_assets(db: Database) -> list[dict[str, Any]]:
    with db.connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM assets ORDER BY name COLLATE NOCASE")]


def put(db: Database, data: dict[str, Any], asset_id: str | None = None) -> dict[str, str]:
    record = normalize(data, asset_id)
    with db.connect() as conn:
        if asset_id:
            result = conn.execute(
                "UPDATE assets SET " + ",".join(f"{k}=?" for k in FIELDS[1:]) + " WHERE id=?",
                [record[k] for k in FIELDS[1:]] + [asset_id],
            )
            if not result.rowcount:
                raise KeyError("Asset not found")
        else:
            insert_asset(conn, record)
    return record


def import_csv(db: Database, content: str) -> dict[str, Any]:
    """Import assets from CSV. Existing IDs are skipped, never overwritten."""
    reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")))
    if not reader.fieldnames or "name" not in reader.fieldnames:
        raise ValueError("CSV must have a name column")
    added = skipped = 0
    errors: list[str] = []
    for line, row in enumerate(reader, 2):
        try:
            if None in row:
                raise ValueError("Too many columns")
            row["source"] = row.get("source") or "CSV import"
            put(db, row)
            added += 1
        except sqlite3.IntegrityError:  # duplicate ID: keep the existing asset
            skipped += 1
        except KeyError:
            skipped += 1
        except (ValueError, TypeError) as exc:
            errors.append(f"Row {line}: {exc}")
    return {"added": added, "skipped": skipped, "errors": errors}


def export_csv(db: Database) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=FIELDS)
    writer.writeheader()
    writer.writerows(all_assets(db))
    return out.getvalue()


DEMO_ASSETS = (
    ("Example NAS", "NAS / Server", "Example Vendor", "", "Office", "Active", "", "demo, storage"),
    ("Example router", "Network equipment", "Example Vendor", "", "Office", "Active", "", "demo, router"),
    ("Example switch", "Network equipment", "Example Vendor", "", "", "Active", "", "demo, wired"),
    ("Example smart device", "Unknown", "", "", "", "Unknown", "192.0.2.14", "demo, identify"),
    ("Example smart plug", "IoT", "", "", "Garage", "Spare", "", "demo, smart-home"),
)


def seed_demo(db: Database) -> None:
    """Add clearly labeled sample assets. Does nothing if the register already has assets."""
    if all_assets(db):
        return
    keys = ("name", "category", "manufacturer", "model", "location", "status", "ip", "tags")
    for item in DEMO_ASSETS:
        put(db, dict(zip(keys, item)) | {"source": "DEMO"})

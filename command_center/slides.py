"""A few photos from Immich for the slideshow on the Home page.

The browser never gets the Immich key. The collector copies a small version of each photo to
a folder next to the database, and replaces them every hour. They are not in the backups.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
import urllib.parse
from pathlib import Path
from typing import Any

from .apps import picture_type
from .db import Database
from .media import App, AppError, fetch, fetch_json

PHOTOS = 24
MAX_PHOTO = 5_000_000


def folder(db: Database) -> Path:
    return Path(db.path).parent / "slides"


def _album_id(app: App, url: str, name: str) -> str:
    albums = fetch_json(app, url, "/api/albums")
    for album in albums if isinstance(albums, list) else []:
        if str(album.get("albumName", "")).strip().lower() == name.strip().lower():
            return str(album["id"])
    raise AppError(f"There is no album named {name} in Immich. Check CC_IMMICH_ALBUM.")


def update(db: Database, app: App, url: str, album: str = "", count: int = PHOTOS) -> int:
    """Replace the photos. Raises AppError when Immich does not cooperate; the old ones then stay."""
    # Archived, hidden and locked photos are left out, and so are videos.
    wanted: dict[str, Any] = {"size": count, "type": "IMAGE", "visibility": "timeline"}
    if album:
        wanted["albumIds"] = [_album_id(app, url, album)]
    answer = fetch_json(app, url, "/api/search/random", body=wanted)
    target, rows = folder(db), []
    target.mkdir(parents=True, exist_ok=True)
    for asset in answer if isinstance(answer, list) else []:
        number = str(asset.get("id") or "") if isinstance(asset, dict) else ""
        if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", number):
            continue
        try:
            data = fetch(app, url, f"/api/assets/{urllib.parse.quote(number)}/thumbnail", {"size": "preview"})
        except AppError:
            if not rows and asset is answer[-1]:
                raise
            continue
        mime = picture_type(data)
        if not mime or mime == "image/svg+xml" or len(data) > MAX_PHOTO:
            continue
        name = hashlib.sha256(number.encode()).hexdigest()[:20]
        (target / name).write_bytes(data)
        rows.append({"file": name, "mime": mime, "day": str(asset.get("localDateTime") or "")[:10], "id": number})
    if not rows:
        raise AppError("Immich gave no photos." + (" Is the album empty?" if album else ""))
    db.set_meta("slides", json.dumps({"url": url, "photos": rows, "at": time.time(), "album": album}))
    keep = {row["file"] for row in rows}
    for old in target.iterdir():
        if old.name not in keep:
            old.unlink(missing_ok=True)
    return len(rows)


def forget(db: Database) -> None:
    if db.take_meta("slides") is not None:
        shutil.rmtree(folder(db), ignore_errors=True)


def photo(db: Database, name: str) -> tuple[str, bytes]:
    """Only a photo that is in the list, so a name can never point to another file."""
    rows = json.loads(db.all_meta().get("slides") or '{"photos": []}')["photos"]
    row = next((r for r in rows if r["file"] == name), None)
    try:
        if row:
            return row["mime"], (folder(db) / row["file"]).read_bytes()
    except OSError:
        pass
    raise KeyError("There is no such photo")

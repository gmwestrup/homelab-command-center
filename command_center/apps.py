"""The app buttons on the Home page: what to show, in which order, and with which picture.

Pictures come from the apps themselves. The collector opens an app's own page, as a browser
would, and keeps the icon that the page names. Nothing is fetched from the internet, no
password or key is sent, and only the app's own address is asked.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import http.client
import json
import ssl
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit

from .db import Database, utcnow

# Ports that no browser can open: databases, file sharing, remote access and messaging.
NOT_WEB = {21, 22, 23, 25, 53, 139, 445, 554, 1433, 1883, 2049, 3306, 3389, 5432, 5433, 5672, 5900, 6379, 8883, 9042,
           11211, 27017}
MAX_ICON = 400_000
MAX_PAGE = 1_000_000
LOOK_AGAIN = {True: timedelta(days=7), False: timedelta(hours=12)}  # after finding one, or not


def _layout(meta: dict[str, str]) -> dict[str, dict[str, Any]]:
    """{name: {"place", "hidden", "group"}} as chosen on the Home page."""
    chosen = json.loads(meta.get("home_apps") or "[]")
    found = {a["name"]: {"place": i, "hidden": a["hidden"], "group": a["group"]} for i, a in enumerate(chosen)}
    for name in json.loads(meta.get("home_hidden_apps") or "[]"):  # as version 0.7.0 kept it
        found.setdefault(name, {"place": None, "hidden": True, "group": ""})
    return found


def app_links(db: Database, meta: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Everything with a web page: the services, then connected media apps that are not among them."""
    meta = db.all_meta() if meta is None else meta
    layout, icons = _layout(meta), db.icon_versions()
    found: dict[str, dict[str, Any]] = {}

    def add(name: str, target: str, status: str) -> None:
        url = target if "://" in target else f"http://{target}"
        parts = urlsplit(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
        place = f"{parts.hostname}:{port}"
        taken = place in found or any(a["name"].lower() == name.lower() for a in found.values())
        if port in NOT_WEB or taken:
            return
        if port == 32400 and parts.path in ("", "/"):  # Plex shows its page only under /web
            url = url.rstrip("/") + "/web"
        chosen = layout.get(name, {"place": None, "hidden": False, "group": ""})
        icon = icons.get(name, {"version": "", "own": False})
        found[place] = {"name": name, "url": url, "status": status, "icon": icon["version"], "own_icon": icon["own"]} | chosen

    for service in db.service_overview("9999", 1):
        add(service["name"], service["target"], service["status"])
    for app in json.loads(meta.get("media") or "{}").get("apps", {}).values():
        add(app["label"], app["url"], "down" if app["error"] else "up")
    # New apps go last, by name, until they are given a place.
    links = sorted(found.values(), key=lambda a: (a["place"] is None, a["place"] or 0, a["name"].lower()))
    for link in links:
        del link["place"]
    return links


def save_layout(db: Database, apps: Any) -> int:
    """Keep the order, groups and hidden apps. Raises ValueError when it is not understood."""
    if not isinstance(apps, list) or len(apps) > 1000:
        raise ValueError("apps must be a list")
    rows, seen = [], set()
    for app in apps:
        if not isinstance(app, dict) or not isinstance(app.get("name"), str) or not isinstance(app.get("group", ""), str):
            raise ValueError("Each app needs a name, and its group must be text")
        name, group = app["name"], " ".join(app.get("group", "").split())
        if not name or len(name) > 60 or len(group) > 40 or name in seen:
            raise ValueError("A group name can be up to 40 characters, and each app can be listed once")
        seen.add(name)
        rows.append({"name": name, "hidden": app.get("hidden") is True, "group": group})
    db.set_meta("home_apps", json.dumps(rows))
    db.take_meta("home_hidden_apps")
    return len(rows)


# Pictures -----------------------------------------------------------------------

def picture_type(data: bytes) -> str:
    """The type of a picture, from its contents. Empty when it is not one that is shown here."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:4] == b"\x00\x00\x01\x00":
        return "image/x-icon"
    start = data[:3000].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if b"\x00" not in data and start.startswith((b"<svg", b"<?xml", b"<!--", b"<!doctype svg")) and b"<svg" in start:
        return "image/svg+xml"
    return ""


def version_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:12]


def save_own_icon(db: Database, name: Any, text: Any) -> str:
    """Keep a picture that was chosen by hand, given as base64."""
    if not isinstance(name, str) or name not in {a["name"] for a in app_links(db)}:
        raise KeyError("There is no such app")
    try:
        data = base64.b64decode(text if isinstance(text, str) else "", validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("The picture could not be read") from None
    if len(data) > MAX_ICON:
        raise ValueError("Choose a picture smaller than 400 KB")
    mime = picture_type(data)
    if not mime:
        raise ValueError("Choose a PNG, JPEG, WebP, GIF, SVG or ICO picture")
    db.save_icon(name, mime, data, version_of(data), True, "", utcnow())
    return version_of(data)


class _SameHost(urllib.request.HTTPRedirectHandler):
    """Follow an app to its login page, but never to another machine."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).hostname != urlsplit(req.full_url).hostname:
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _get(url: str, limit: int) -> tuple[str, bytes]:
    """(final address, contents). An error page is an answer too, since it can name the icon."""
    context = ssl.create_default_context()  # as for service checks: nothing secret is sent
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context), _SameHost())
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (homelab-command-center)",
                                                   "Accept": "text/html,image/*,*/*"})
    try:
        with opener.open(request, timeout=5) as response:
            data, final = response.read(limit + 1), response.geturl()
    except urllib.error.HTTPError as exc:
        with exc:
            data, final = exc.read(limit + 1), exc.geturl() or url
    return final, data if len(data) <= limit else b""


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.base, self.icons = "", []

    def handle_starttag(self, tag, attrs):
        given = {k: v or "" for k, v in attrs}
        if tag == "base" and not self.base:
            self.base = given.get("href", "")
        rel = given.get("rel", "").lower().split()
        if tag == "link" and given.get("href") and ("icon" in rel or any(r.startswith("apple-touch-icon") for r in rel)):
            sizes = [int(s.split("x")[0]) for s in given.get("sizes", "").lower().split() if s.split("x")[0].isdigit()]
            href = given["href"]
            drawn = href.split("?")[0].lower().endswith(".svg") or "svg" in given.get("type", "")
            size = max(sizes, default=180 if "icon" not in rel else 32)
            # A drawing is sharp at any size. Otherwise the best is about 180 pixels, not a huge file.
            self.icons.append((1000 if drawn else size if size <= 256 else 200, href))


def find_icon(url: str) -> tuple[str, bytes] | None:
    """(type, contents) of the icon that the page at this address uses."""
    wanted: list[str] = []
    final = url
    try:
        final, page = _get(url, MAX_PAGE)
        links = _Links()
        links.feed(page.decode("utf-8", "replace"))
        base = urljoin(final, links.base)
        wanted = [urljoin(base, href) for _, href in sorted(links.icons, key=lambda i: -i[0])[:6]]
    except (OSError, ValueError, http.client.HTTPException):
        pass
    wanted += [urljoin(final, name) for name in ("/apple-touch-icon.png", "/favicon.svg", "/favicon.ico")]
    host = urlsplit(url).hostname
    for address in dict.fromkeys(wanted):
        parts = urlsplit(address)
        if parts.scheme not in ("http", "https") or parts.hostname != host:
            continue
        try:
            data = _get(address, MAX_ICON)[1]
        except (OSError, ValueError, http.client.HTTPException):
            continue
        mime = picture_type(data)
        if mime:
            return mime, data
    return None


def update_icons(db: Database, now: datetime | None = None, find=find_icon) -> int:
    """Look for pictures that are missing or old. Returns how many apps were asked."""
    now = now or datetime.now(timezone.utc)
    links = {a["name"]: a for a in app_links(db)}
    known = db.icon_sources()
    due = []
    for name, app in links.items():
        row = known.get(name)
        if row and row["own"] or app["status"] != "up":
            continue
        if row and row["address"] == app["url"] and \
                now - datetime.fromisoformat(row["checked_at"]) < LOOK_AGAIN[bool(row["version"])]:
            continue
        due.append(app)
    if due:
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda app: find(app["url"]), due))
        for app, result in zip(due, results):
            row = known.get(app["name"])
            at = now.isoformat(timespec="seconds")
            if result:
                db.save_icon(app["name"], *result, version_of(result[1]), False, app["url"], at)
            elif row and row["version"] and row["address"] == app["url"]:
                db.touch_icon(app["name"], at)  # keep the picture it had
            else:
                db.save_icon(app["name"], "", b"", "", False, app["url"], at)
    db.forget_icons(set(known) - set(links))
    return len(due)

"""Follow movies, shows, music and books from request to library.

Everything here only reads. Each app is asked what it is doing, and the answers are joined
into one list, so a download that got stuck between two apps is visible.

An app is switched on by its key or login (CC_RADARR_KEY and so on). Its address is found
from the container list, or given with CC_RADARR_URL. Keys stay in the collector: they are
never stored in the database, shown on the page or printed.
"""

from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ElementTree
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from .containers import published_ports
from .services import make_spec

MAX_ANSWER = 30_000_000
STALLED_AFTER = timedelta(hours=1)
RECENT_DAYS = 7
ALERT_AFTER = timedelta(minutes=4)  # shorter problems often solve themselves


@dataclass(frozen=True)
class Kind:
    label: str
    secret: str  # the setting that switches the app on
    port: int  # the port inside the container
    image: str  # how to recognize its container


KINDS = {
    "seerr": Kind("Seerr", "CC_SEERR_KEY", 5055, r"seerr"),
    "radarr": Kind("Radarr", "CC_RADARR_KEY", 7878, r"radarr"),
    "sonarr": Kind("Sonarr", "CC_SONARR_KEY", 8989, r"sonarr"),
    "lidarr": Kind("Lidarr", "CC_LIDARR_KEY", 8686, r"lidarr"),
    "sabnzbd": Kind("SABnzbd", "CC_SABNZBD_KEY", 8080, r"sabnzbd"),
    "plex": Kind("Plex", "CC_PLEX_KEY", 32400, r"plex(?!-)|pms"),
    "audiobookshelf": Kind("Audiobookshelf", "CC_AUDIOBOOKSHELF_KEY", 80, r"/audiobookshelf"),
    "calibre": Kind("Calibre", "CC_CALIBRE_LOGIN", 8081, r"/calibre(:|@|$)"),
    "cwa": Kind("Calibre-Web", "CC_CWA_LOGIN", 8083, r"calibre-web"),
    "prowlarr": Kind("Prowlarr", "CC_PROWLARR_KEY", 9696, r"prowlarr"),
    "immich": Kind("Immich", "CC_IMMICH_KEY", 2283, r"immich-server"),
}
# Outside a container (or with host networking) Audiobookshelf uses another port.
HOST_PORTS = {"audiobookshelf": 13378}
ARRS = ("radarr", "sonarr", "lidarr")


@dataclass(frozen=True)
class App:
    kind: str
    secret: str = field(repr=False)
    url: str = ""  # empty: find it from the container list


class AppError(Exception):
    """A short reason that is safe to show."""


def load_apps(env) -> list[App]:
    """Read the settings. Raises ValueError for one that cannot work."""
    apps = []
    for kind, info in KINDS.items():
        secret = (env.get(info.secret) or "").strip()
        setting = info.secret.rsplit("_", 1)[0] + "_URL"
        url = (env.get(setting) or "").strip().rstrip("/")
        if not secret and not (url and kind in ("calibre", "cwa")):
            continue
        if not secret.isprintable() or not secret.isascii() and info.secret.endswith("_KEY"):
            raise ValueError(f"{info.secret} contains characters that do not belong in a key")
        if info.secret.endswith("_LOGIN") and secret and ":" not in secret:
            raise ValueError(f"{info.secret} must be written as username:password")
        if url:
            if not url.lower().startswith(("http://", "https://")):
                raise ValueError(f"{setting} must start with http:// or https://")
            make_spec(setting, url)
        apps.append(App(kind, secret, url))
    return apps


def find_url(app: App, containers: list[dict[str, Any]]) -> str:
    """The app's address on this machine."""
    info = KINDS[app.kind]
    if app.url:
        return app.url
    matches = [c for c in containers if re.search(info.image, c["image"].lower()) and c["state"] == "running"]
    if app.kind == "calibre":
        matches = [c for c in matches if "calibre-web" not in c["image"].lower()]
    for container in matches:
        mapped = re.search(rf"(?:^|[\s,])(\[[0-9a-fA-F:]*\]|[0-9.]+):(\d+)->{info.port}/tcp", container["ports"])
        if mapped:
            host = "127.0.0.1" if mapped[1] in ("0.0.0.0", "[::]") else mapped[1]
            return f"http://{host}:{mapped[2]}"
        # Some images let the app's port be changed. With one published port there is no doubt.
        ports = published_ports(container["ports"])
        if len(ports) == 1 and app.kind != "calibre":
            return f"http://{ports[0]['host'] or '127.0.0.1'}:{ports[0]['port']}"
    return f"http://127.0.0.1:{HOST_PORTS.get(app.kind, info.port)}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Following a redirect would send the key along to wherever it points."""

    def redirect_request(self, *args, **kwargs):
        return None


def fetch(app: App, url: str, path: str, params: dict[str, Any] | None = None, timeout: float = 20,
          body: dict[str, Any] | None = None) -> bytes:
    """Ask an app something. Raises AppError with a reason that never contains the key."""
    info = KINDS[app.kind]
    headers = {"Accept": "application/json", "User-Agent": "homelab-command-center"}
    handlers: list[Any] = [_NoRedirect()]
    params = dict(params or {})
    if app.kind in (*ARRS, "seerr", "prowlarr", "immich"):
        headers["X-Api-Key"] = app.secret
    elif app.kind == "plex":
        headers["X-Plex-Token"] = app.secret
    elif app.kind == "audiobookshelf":
        headers["Authorization"] = f"Bearer {app.secret}"
    elif app.kind == "sabnzbd":
        params |= {"apikey": app.secret, "output": "json"}
    elif app.kind == "cwa":
        headers["Accept"] = "application/atom+xml"
        if app.secret:
            headers["Authorization"] = "Basic " + base64.b64encode(app.secret.encode()).decode()
    elif app.secret:  # Calibre's own server normally asks for digest, and for basic behind HTTPS
        passwords = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        passwords.add_password(None, url, *app.secret.split(":", 1))
        handlers += [urllib.request.HTTPDigestAuthHandler(passwords), urllib.request.HTTPBasicAuthHandler(passwords)]
    query = "?" + urllib.parse.urlencode(params) if params else ""
    what = "user name or password" if info.secret.endswith("_LOGIN") else "key"
    try:
        if body is not None:  # Immich takes the terms of a search this way
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url + path + query, headers=headers,
                                         data=None if body is None else json.dumps(body).encode())
        with urllib.request.build_opener(*handlers).open(request, timeout=timeout) as response:
            answer = response.read(MAX_ANSWER + 1)
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code in (401, 403):
            raise AppError(f"The {what} was not accepted. Check {info.secret}.") from None
        if exc.code in (301, 302, 303, 307, 308):
            raise AppError("It answers at a different address. Set its _URL setting, with the folder "
                           "if it has one, such as /radarr.") from None
        raise AppError(f"It answered with error {exc.code}.") from None
    except ValueError:  # its text can repeat what was sent
        raise AppError(f"{info.secret} was not understood. Check it.") from None
    except (OSError, urllib.error.URLError) as exc:
        reason = getattr(exc, "reason", None) or exc
        text = getattr(reason, "strerror", None) or ("no answer in time" if isinstance(reason, TimeoutError) else "")
        raise AppError(f"Could not connect ({text or type(reason).__name__}).") from None
    except Exception as exc:
        raise AppError(f"Could not read the answer ({type(exc).__name__}).") from None
    if len(answer) > MAX_ANSWER:
        raise AppError("The answer was too large.")
    return answer


def fetch_json(app: App, url: str, path: str, params: dict[str, Any] | None = None,
               body: dict[str, Any] | None = None) -> Any:
    try:
        return json.loads(fetch(app, url, path, params, body=body))
    except ValueError:
        raise AppError("It did not answer as expected. Check the address.") from None


# Small helpers ---------------------------------------------------------------

def _num(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if number == number and abs(number) != float("inf") else 0.0


def _text(value: Any, limit: int = 300) -> str:
    return " ".join(str(value or "").split())[:limit]


def _clock(value: Any) -> str:
    """Time left. Zero means that the app does not know, for example while nothing moves."""
    text = _text(value, 20).split(".")[0] if str(value or "").count(":") == 2 else ""
    return text if re.search(r"[1-9]", text) else ""


def _when(value: Any) -> str:
    """A time as UTC ISO text, from ISO text or seconds since 1970."""
    try:
        if isinstance(value, (int, float)):
            moment = datetime.fromtimestamp(value, timezone.utc)
        else:
            # Python 3.10 wants exactly 3 or 6 digits of a second, and no Z.
            text = re.sub(r"\.\d+", "", str(value).strip()).replace("Z", "+00:00")
            moment = datetime.fromisoformat(text)
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc).isoformat(timespec="seconds")
    except (ValueError, OverflowError, OSError, TypeError):
        return ""


def _records(answer: Any) -> list[dict[str, Any]]:
    rows = answer.get("records") if isinstance(answer, dict) else answer
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


# Radarr, Sonarr and Lidarr ------------------------------------------------------

def _title(kind: str, rows: list[dict[str, Any]]) -> str:
    first = rows[0]
    if kind == "radarr" and _obj(first.get("movie")).get("title"):
        movie = first["movie"]
        return _text(movie["title"]) + (f" ({movie['year']})" if movie.get("year") else "")
    if kind == "sonarr" and _obj(first.get("series")).get("title"):
        name = _text(first["series"]["title"])
        episodes = sorted({(int(_num(e.get("seasonNumber"))), int(_num(e.get("episodeNumber"))))
                           for e in (_obj(r.get("episode")) for r in rows) if e})
        if len(episodes) == 1:
            return f"{name} S{episodes[0][0]:02}E{episodes[0][1]:02}"
        if episodes:
            seasons = sorted({s for s, _ in episodes})
            return f"{name} S{seasons[0]:02}" + (f"-S{seasons[-1]:02}" if len(seasons) > 1 else "") + \
                   f" ({len(episodes)} episodes)"
        return name
    if kind == "lidarr" and _obj(first.get("artist")).get("artistName"):
        album = _text(_obj(first.get("album")).get("title"))
        return _text(first["artist"]["artistName"]) + (f" - {album}" if album else "")
    return _text(first.get("title") or first.get("sourceTitle")) or "Unknown"


def _group(rows: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """A season pack is one download, but Sonarr lists every episode of it."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(str(row.get("downloadId") or f"#{row.get('id')}"), []).append(row)
    return list(groups.values())


def _reasons(row: dict[str, Any]) -> str:
    """Why it is stuck, in the app's own words."""
    parts = [_text(row.get("errorMessage"))]
    for message in row.get("statusMessages") or []:
        texts = [_text(t) for t in _obj(message).get("messages") or []]
        parts += texts or [_text(_obj(message).get("title"))]
    return _text(" ".join(dict.fromkeys(p for p in parts if p)), 400)


def _arr_item(kind: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    first = rows[0]
    state = str(first.get("trackedDownloadState") or "").lower()
    status = str(first.get("status") or "").lower()
    health = str(first.get("trackedDownloadStatus") or "ok").lower()
    size = sum(_num(r.get("size")) for r in rows)
    left = sum(_num(r.get("sizeleft")) for r in rows)
    reason = _reasons(first)
    step = "downloading"
    if state.startswith("import") or state == "imported" or status == "completed":
        step = "importing"
    elif status in ("queued", "paused", "delay"):
        step = "waiting"
        reason = reason or {"queued": "In line", "paused": "Paused", "delay": "Waiting for a better release"}[status]
    problem = (health in ("warning", "error") or "fail" in state or state == "importblocked"
               or status in ("failed", "warning", "downloadclientunavailable"))
    if problem and not reason:
        reason = {"downloadclientunavailable": "The download client is not available"}.get(
            status, "Needs to be imported by hand" if state == "importblocked" else "The download has a problem")
    ids = {"tmdb": _obj(first.get("movie")).get("tmdbId") or _obj(first.get("series")).get("tmdbId"),
           "tvdb": _obj(first.get("series")).get("tvdbId")}
    return {
        "id": f"{kind}:{first.get('downloadId') or first.get('id')}", "app": kind,
        "download": str(first.get("downloadId") or ""), "title": _title(kind, rows), "step": step,
        "problem": problem, "reason": reason, "percent": round(100 * (1 - left / size)) if size > 0 else None,
        "left": left, "timeleft": _clock(first.get("timeleft")), "ids": {k: v for k, v in ids.items() if v},
    }


IMPORTED = {"downloadfolderimported", "downloadimported"}


def read_arr(app: App, url: str) -> dict[str, Any]:
    kind = app.kind
    version = "v1" if kind == "lidarr" else "v3"
    include = {"radarr": ("Movie",), "sonarr": ("Series", "Episode"), "lidarr": ("Artist", "Album")}[kind]
    extra = {f"include{name}": "true" for name in include}
    unknown = {"radarr": "Movie", "sonarr": "Series", "lidarr": "Artist"}[kind]

    def ask(path: str, **params) -> Any:
        return fetch_json(app, url, f"/api/{version}/{path}", params)

    queue = _records(ask("queue", page=1, pageSize=500, **extra, **{f"includeUnknown{unknown}Items": "true"}))
    history = _records(ask("history", page=1, pageSize=150, sortKey="date", sortDirection="descending", **extra))
    recent, handled = [], []
    for rows in _group(history):
        handled.append(str(rows[0].get("downloadId") or ""))
        for event, step in (("imported", "added"), ("downloadfailed", "failed")):
            found = [r for r in rows if (str(r.get("eventType")).lower() in IMPORTED if event == "imported"
                                         else str(r.get("eventType")).lower() == event)]
            if found:
                recent.append({"app": kind, "title": _title(kind, found), "step": step, "at": _when(found[0].get("date")),
                               "reason": _text(_obj(found[0].get("data")).get("message")) if step == "failed" else ""})
                break
    notes = [_text(h.get("message")) for h in _records(ask("health")) if str(h.get("type")).lower() in ("warning", "error")]
    missing = _obj(ask("wanted/missing", page=1, pageSize=1)).get("totalRecords")
    folders = [{"path": _text(f.get("path")), "free": _num(f.get("freeSpace")), "ok": f.get("accessible") is not False}
               for f in _records(ask("rootfolder"))]
    return {"items": [_arr_item(kind, rows) for rows in _group(queue)], "recent": recent, "handled": handled,
            "notes": notes, "missing": int(_num(missing)), "folders": folders}


# SABnzbd ------------------------------------------------------------------------

def read_sabnzbd(app: App, url: str) -> dict[str, Any]:
    queue = _obj(_obj(fetch_json(app, url, "/api", {"mode": "queue", "limit": 300})).get("queue"))
    history = _obj(_obj(fetch_json(app, url, "/api", {"mode": "history", "limit": 60})).get("history"))
    if not queue:
        raise AppError("It did not answer as expected. Check CC_SABNZBD_KEY.")
    paused = bool(queue.get("paused"))
    items = []
    for number, slot in enumerate(s for s in queue.get("slots") or [] if isinstance(s, dict)):
        status, percent = str(slot.get("status") or ""), int(_num(slot.get("percentage")))
        active = not paused and status not in ("Paused", "Propagating") and (number == 0 or percent > 0)
        reason = "" if active else "SABnzbd is paused" if paused else "Paused" if status == "Paused" else \
            "Waiting until the post is complete" if status == "Propagating" else "In line"
        items.append({"id": f"sabnzbd:{slot.get('nzo_id')}", "app": "sabnzbd", "download": str(slot.get("nzo_id") or ""),
                      "title": _text(slot.get("filename")) or "Unknown", "step": "downloading" if active else "waiting",
                      "problem": False, "reason": reason, "percent": percent, "left": _num(slot.get("mbleft")) * 2**20,
                      "timeleft": _clock(slot.get("timeleft")) if active else "", "ids": {}})
    failed, unpacking = [], []
    for slot in (s for s in history.get("slots") or [] if isinstance(s, dict)):
        status = str(slot.get("status") or "")
        row = {"id": f"sabnzbd:{slot.get('nzo_id')}", "app": "sabnzbd", "download": str(slot.get("nzo_id") or ""),
               "title": _text(slot.get("name")) or "Unknown", "step": "importing", "problem": False, "reason": "",
               "percent": 100, "left": 0, "timeleft": "", "ids": {}, "at": _when(_num(slot.get("completed")))}
        if status == "Failed":
            failed.append(row | {"problem": True, "reason": _text(slot.get("fail_message"), 400) or "The download failed"})
        elif status != "Completed":
            unpacking.append(row | {"reason": {"Queued": "Waiting to unpack"}.get(status, status)})
    gib = 2**30
    folders = [{"path": name, "free": _num(queue.get(key)) * gib, "ok": True}
               for name, key in (("SABnzbd downloads", "diskspace1"), ("SABnzbd finished", "diskspace2")) if queue.get(key)]
    if len(folders) == 2 and folders[0]["free"] == folders[1]["free"]:
        folders.pop()  # both are on the same drive
    return {"items": items + unpacking, "failed": failed, "paused": paused, "folders": folders, "recent": [],
            "speed": _num(queue.get("kbpersec")) * 1024,
            "notes": ["Downloading is paused"] if paused else []}


# Seerr --------------------------------------------------------------------------

def read_seerr(app: App, url: str, titles: dict[str, str]) -> dict[str, Any]:
    """Open requests. Seerr lists them without titles, so those are looked up once and kept."""
    items, lookups = [], 0
    for state in ("failed", "pending", "processing"):
        answer = _obj(fetch_json(app, url, "/api/v1/request", {"take": 50, "skip": 0, "filter": state, "sort": "added"}))
        for request in (r for r in answer.get("results") or [] if isinstance(r, dict)):
            media = _obj(request.get("media"))
            kind, tmdb = "tv" if request.get("type") == "tv" or media.get("mediaType") == "tv" else "movie", media.get("tmdbId")
            key = f"{kind}:{tmdb}"
            if tmdb and key not in titles and lookups < 40:
                lookups += 1
                try:
                    found = _obj(fetch_json(app, url, f"/api/v1/{kind}/{int(_num(tmdb))}"))
                    date = str(found.get("releaseDate") or found.get("firstAirDate") or "")
                    titles[key] = _text(found.get("title") or found.get("name")) + (f" ({date[:4]})" if date[:4].isdigit() else "")
                except AppError:
                    pass
            reason = {"failed": "Seerr could not send the request on", "pending": "Waiting for approval"}.get(state, "")
            if state == "processing":
                reason = "Partly available" if media.get("status") == 4 else "Not found or not released yet"
            items.append({"id": f"seerr:{request.get('id')}", "app": "seerr", "download": "",
                          "title": titles.get(key) or "Unknown title", "step": "requested", "problem": state == "failed",
                          "reason": reason, "percent": None, "left": 0, "timeleft": "", "at": _when(request.get("createdAt")),
                          "ids": {k: v for k, v in (("tmdb", tmdb), ("tvdb", media.get("tvdbId"))) if v}, "media": kind})
    return {"items": items, "recent": [], "notes": []}


# Libraries ----------------------------------------------------------------------

def read_audiobookshelf(app: App, url: str) -> dict[str, Any]:
    recent = []
    for library in _obj(fetch_json(app, url, "/api/libraries")).get("libraries") or []:
        path = f"/api/libraries/{urllib.parse.quote(str(_obj(library).get('id')), safe='')}/items"
        answer = _obj(fetch_json(app, url, path, {"limit": 15, "sort": "addedAt", "desc": 1, "minified": 1}))
        for item in (i for i in answer.get("results") or [] if isinstance(i, dict)):
            meta = _obj(_obj(item.get("media")).get("metadata"))
            author = _text(meta.get("authorName") or meta.get("author"))
            recent.append({"app": app.kind, "title": (_text(meta.get("title")) or "Unknown") + (f" - {author}" if author else ""),
                           "step": "added", "at": _when(_num(item.get("addedAt")) / 1000), "reason": ""})
    return {"items": [], "recent": recent, "notes": []}


def read_calibre(app: App, url: str) -> dict[str, Any]:
    ids = _obj(fetch_json(app, url, "/ajax/search", {"num": 15, "sort": "timestamp", "sort_order": "desc"})).get("book_ids")
    if not isinstance(ids, list):
        raise AppError("It did not answer as expected. CC_CALIBRE_URL must be Calibre's Content server.")
    books = _obj(fetch_json(app, url, "/ajax/books", {"ids": ",".join(str(int(i)) for i in ids)})) if ids else {}
    recent = [{"app": app.kind, "title": _text(b.get("title")) + (f" - {_text(b['authors'][0])}" if b.get("authors") else ""),
               "step": "added", "at": _when(b.get("timestamp")), "reason": ""} for b in books.values() if isinstance(b, dict)]
    return {"items": [], "recent": recent, "notes": []}


def read_cwa(app: App, url: str) -> dict[str, Any]:
    """Calibre-Web lists new books in order, but does not say when each was added."""
    body = fetch(app, url, "/opds/new")
    if b"<!DOCTYPE" in body[:2000].upper() or b"<!ENTITY" in body.upper():
        raise AppError("It did not answer as expected. Check the address and CC_CWA_LOGIN.")
    try:
        root = ElementTree.fromstring(body)
    except ElementTree.ParseError:
        raise AppError("It did not answer as expected. Check the address.") from None
    atom = "{http://www.w3.org/2005/Atom}"
    newest = []
    for entry in root.findall(f"{atom}entry")[:8]:
        author = _text(entry.findtext(f"{atom}author/{atom}name"))
        newest.append(_text(entry.findtext(f"{atom}title")) + (f" - {author}" if author else ""))
    return {"items": [], "recent": [], "notes": [], "newest": newest}


def read_plex(app: App, url: str) -> dict[str, Any]:
    answer = _obj(_obj(fetch_json(app, url, "/library/recentlyAdded",
                                  {"X-Plex-Container-Start": 0, "X-Plex-Container-Size": 40})).get("MediaContainer"))
    recent = []
    for item in (i for i in answer.get("Metadata") or [] if isinstance(i, dict)):
        names = [_text(item.get(k)) for k in ("grandparentTitle", "parentTitle", "title")]
        recent.append({"app": app.kind, "title": " - ".join(dict.fromkeys(n for n in names if n)) or "Unknown",
                       "step": "added", "at": _when(_num(item.get("addedAt"))), "reason": ""})
    return {"items": [], "recent": recent, "notes": []}


def read_prowlarr(app: App, url: str) -> dict[str, Any]:
    """Which indexers work. Prowlarr leaves one alone for a while after it failed."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    resting = {}
    for row in _records(fetch_json(app, url, "/api/v1/indexerstatus")):
        until = _when(row.get("disabledTill"))
        if until > now:
            resting[row.get("indexerId")] = until
    indexers = [{"name": _text(i.get("name"), 80) or "Unknown", "on": i.get("enable") is not False, "until": resting.get(i.get("id"), "")}
                for i in _records(fetch_json(app, url, "/api/v1/indexer"))]
    return {"items": [], "recent": [], "notes": [], "indexers": sorted(indexers, key=lambda i: i["name"].lower())}


def read_immich(app: App, url: str) -> dict[str, Any]:
    """How many photos and videos: of everyone with an administrator's key, and otherwise of its owner."""
    try:
        answer = _obj(fetch_json(app, url, "/api/server/statistics"))
        count = {"photos": answer.get("photos"), "videos": answer.get("videos"), "size": answer.get("usage"),
                 "people": len(answer.get("usageByUser") or [])}
    except AppError:
        answer = _obj(fetch_json(app, url, "/api/assets/statistics"))
        count = {"photos": answer.get("images"), "videos": answer.get("videos"), "size": None, "people": None}
    if count["photos"] is None:
        raise AppError("It did not answer as expected. Check the address.")
    return {"items": [], "recent": [], "notes": [], "library": {k: None if v is None else int(_num(v)) for k, v in count.items()}}


def read_app(app: App, url: str, titles: dict[str, str]) -> dict[str, Any]:
    if app.kind in ARRS:
        return read_arr(app, url)
    if app.kind == "seerr":
        return read_seerr(app, url, titles)
    return {"sabnzbd": read_sabnzbd, "audiobookshelf": read_audiobookshelf, "calibre": read_calibre,
            "cwa": read_cwa, "plex": read_plex, "prowlarr": read_prowlarr, "immich": read_immich}[app.kind](app, url)


# What is playing now, and what comes out soon -------------------------------------

def read_playing(app: App, url: str) -> list[dict[str, Any]]:
    """What people are watching or listening to in Plex."""
    answer = _obj(_obj(fetch_json(app, url, "/status/sessions")).get("MediaContainer"))
    playing = []
    for item in (i for i in answer.get("Metadata") or [] if isinstance(i, dict)):
        title = _text(item.get("title")) or "Unknown"
        if item.get("type") == "episode":
            title = f"{_text(item.get('grandparentTitle'))} S{int(_num(item.get('parentIndex'))):02}E{int(_num(item.get('index'))):02}"
        elif item.get("type") == "track":
            title = f"{_text(item.get('grandparentTitle'))} - {title}"
        elif item.get("type") == "movie" and item.get("year"):
            title += f" ({int(_num(item['year']))})"
        length, player = _num(item.get("duration")), _obj(item.get("Player"))
        playing.append({
            "title": title, "user": _text(_obj(item.get("User")).get("title"), 60),
            "player": _text(player.get("title") or player.get("product"), 60),
            "state": "paused" if player.get("state") == "paused" else "playing",
            "percent": min(100, round(100 * _num(item.get("viewOffset")) / length)) if length > 0 else None,
            "converting": _obj(item.get("TranscodeSession")).get("videoDecision") == "transcode",
        })
    return playing


CALENDAR_DAYS = (-93, 124)  # two whole months back and three ahead
MOVIE_DATES = (("inCinemas", "In cinemas"), ("digitalRelease", "Digital release"), ("physicalRelease", "On disc"))


def read_calendar(app: App, url: str, now: datetime) -> list[dict[str, Any]]:
    """Release dates. "at" is a moment for a show on TV, and "day" a date for everything else."""
    first, last = (now + timedelta(days=d) for d in CALENDAR_DAYS)
    version, extra = {"radarr": ("v3", {}), "sonarr": ("v3", {"includeSeries": "true"}),
                      "lidarr": ("v1", {"includeArtist": "true"})}[app.kind]
    rows = _records(fetch_json(app, url, f"/api/{version}/calendar", {
        "start": first.date().isoformat(), "end": last.date().isoformat(), "unmonitored": "false"} | extra))
    events = []
    for row in rows:
        if app.kind == "sonarr":
            at = _when(row.get("airDateUtc"))
            name = _text(_obj(row.get("series")).get("title")) or "Unknown show"
            number = f"S{int(_num(row.get('seasonNumber'))):02}E{int(_num(row.get('episodeNumber'))):02}"
            if at:
                events.append({"app": app.kind, "at": at, "title": name, "note": f"{number} {_text(row.get('title'))}".strip(),
                               "have": row.get("hasFile") is True})
        elif app.kind == "lidarr":
            artist = _text(_obj(row.get("artist")).get("artistName"))
            events.append({"app": app.kind, "day": _when(row.get("releaseDate"))[:10], "title": artist or "Unknown artist",
                           "note": _text(row.get("title")), "have": _num(_obj(row.get("statistics")).get("percentOfTracks")) >= 100})
        else:
            title = _text(row.get("title")) + (f" ({int(_num(row['year']))})" if row.get("year") else "")
            for key, note in MOVIE_DATES:
                events.append({"app": app.kind, "day": _when(row.get(key))[:10], "title": title, "note": note,
                               "have": row.get("hasFile") is True})
    start, end = first.date().isoformat(), last.date().isoformat()
    return [e for e in events if "at" in e or start <= e["day"] <= end]


def calendar(apps: list[App], containers: list[dict[str, Any]], before: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """Release dates from every manager. One that does not answer keeps what it said before."""
    now = now or datetime.now(timezone.utc)
    events = []
    for app in (a for a in apps if a.kind in ARRS):
        try:
            events += read_calendar(app, find_url(app, containers), now)
        except AppError:
            events += [e for e in before.get("events", []) if e["app"] == app.kind]
    events.sort(key=lambda e: (e.get("at") or e["day"], e["title"], e["note"]))
    return {"at": now.isoformat(timespec="seconds"), "events": events[:5000]}


# Joining it all -----------------------------------------------------------------

def _join(results: dict[str, dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """One entry for each movie, show, album or book, however many apps know about it."""
    sab = results.get("sabnzbd", {})
    in_sab = {i["download"]: i for i in sab.get("items", []) if i["download"]}
    items, claimed = [], set()
    for kind in ARRS:
        for item in results.get(kind, {}).get("items", []):
            detail = in_sab.get(item["download"])
            if detail:
                claimed.add(item["download"])
                # SABnzbd knows best how far it is, but not what the manager thinks of it.
                item |= {k: detail[k] for k in ("step", "percent", "left", "timeleft")}
                item["reason"] = item["reason"] if item["problem"] else detail["reason"]
            items.append(item)
    managed = {i["download"] for i in items if i["download"]}
    items += [i for i in sab.get("items", []) if i["download"] not in claimed]
    handled = {d for kind in ARRS for d in results.get(kind, {}).get("handled", [])}
    oldest = (now - timedelta(days=3)).isoformat(timespec="seconds")
    # A failure that Radarr and friends know about is theirs to solve: they look for another release.
    items += [i for i in sab.get("failed", []) if i["download"] not in managed | handled and i["at"] >= oldest]

    for request in results.get("seerr", {}).get("items", []):
        app = "sonarr" if request.pop("media", "") == "tv" else "radarr"
        found = next((i for i in items if i["app"] == app and any(
            i["ids"].get(k) == v for k, v in request["ids"].items())), None)
        if found:
            found["requested"] = True
        else:
            items.append(request)
    return items


def build_snapshot(results: dict[str, dict[str, Any]], apps: dict[str, dict[str, Any]], before: dict[str, Any],
                   now: datetime, free_limit: float) -> dict[str, Any]:
    """Combine the answers, and compare with last time to see what stopped moving."""
    stamp = now.isoformat(timespec="seconds")
    old = {i["id"]: i for i in before.get("items", [])}
    items = _join(results, now)
    # An app that did not answer this time has not solved anything. Keep what it said before.
    silent = {k for k, a in apps.items() if a["error"]}
    known = {i["id"] for i in items}
    items += [i for i in old.values() if i["app"] in silent and i["id"] not in known]
    paused = results.get("sabnzbd", {}).get("paused", False)
    for item in items:
        last = old.get(item["id"], {})
        if item is last:
            continue
        same = last and (last["step"], last["left"]) == (item["step"], item["left"])
        item["since"] = last["since"] if same else stamp
        waited = now - datetime.fromisoformat(item["since"])
        if not item["problem"] and waited >= STALLED_AFTER and not paused and item["step"] in ("downloading", "importing"):
            item["problem"] = True
            item["reason"] = ("Finished downloading, but was not imported" if item["step"] == "importing"
                              else "The download has not moved for over an hour")
        item["problem_since"] = (last.get("problem_since") or stamp) if item["problem"] else ""

    folders: dict[str, dict[str, Any]] = {}
    for result in results.values():
        for folder in result.get("folders", []):
            folders.setdefault(folder["path"], folder)
    was_low = {f["path"] for f in before.get("folders", []) if f.get("low")}
    for folder in folders.values():
        # Once low, it needs 10% more than the limit to count as solved, so it cannot flap.
        folder["low"] = folder["ok"] and folder["free"] < free_limit * (1.1 if folder["path"] in was_low else 1)

    oldest = (now - timedelta(days=RECENT_DAYS)).isoformat(timespec="seconds")
    recent = [r for result in results.values() for r in result["recent"] if r["at"] >= oldest]
    recent.sort(key=lambda r: r["at"], reverse=True)
    for kind, app in apps.items():
        result = results.get(kind, {})
        app |= {"notes": result.get("notes", []), "missing": result.get("missing", 0)}
    return {
        "at": stamp, "apps": apps, "items": items, "recent": recent[:80], "folders": list(folders.values()),
        "free_limit": free_limit, "speed": results.get("sabnzbd", {}).get("speed", 0), "paused": paused,
        "newest_books": results.get("cwa", {}).get("newest", []),
        "indexers": results["prowlarr"]["indexers"] if "prowlarr" in results else before.get("indexers") if "prowlarr" in apps else None,
        "library": results["immich"]["library"] if "immich" in results else before.get("library") if "immich" in apps else None,
    }


def snapshot(apps: list[App], containers: list[dict[str, Any]], before: dict[str, Any], titles: dict[str, str],
             free_limit: float, now: datetime | None = None, read: Callable = read_app) -> dict[str, Any]:
    """Ask every app and combine the answers. One that fails does not affect the others."""
    now = now or datetime.now(timezone.utc)
    states: dict[str, dict[str, Any]] = {}
    results: dict[str, dict[str, Any]] = {}

    def one(app: App) -> tuple[str, str, dict[str, Any] | None, str]:
        url = find_url(app, containers)
        try:
            return app.kind, url, read(app, url, titles), ""
        except AppError as exc:
            return app.kind, url, None, str(exc)
        except Exception as exc:  # an unexpected answer must not stop the others
            return app.kind, url, None, f"Its answer was not understood ({type(exc).__name__})."

    with ThreadPoolExecutor(max_workers=max(1, len(apps))) as pool:
        for kind, url, result, error in pool.map(one, apps):
            states[kind] = {"label": KINDS[kind].label, "url": url, "error": error}
            if result is not None:
                results[kind] = result
    return build_snapshot(results, states, before, now, free_limit)


def problems(data: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """{alert key: (app, message)} for everything that needs a person."""
    found = {}
    labels = {k: a["label"] for k, a in data.get("apps", {}).items()}
    for item in data.get("items", []):
        if item["problem"] and datetime.fromisoformat(data["at"]) - datetime.fromisoformat(item["problem_since"]) >= ALERT_AFTER:
            found[f"media:{item['id']}"] = (
                item["app"], f"{labels.get(item['app'], item['app'])}: {item['title']} is stuck. {item['reason']}"[:400])
    for folder in data.get("folders", []):
        if folder["low"]:
            found[f"media:space|{folder['path']}"] = ("", f"Only {folder['free'] / 1e9:.0f} GB free for {folder['path']}")
        elif not folder["ok"]:
            found[f"media:folder|{folder['path']}"] = ("", f"The folder {folder['path']} cannot be reached")
    return found

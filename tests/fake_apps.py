"""Stand-ins for the media apps, for tests. All titles are made up.

The shape of each answer follows the app's own API description or source code.
"""

import base64
import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

KEY = "test0key0test0key0test0key0test0"
LOGIN = "reader:pass:word"


def iso(minutes_ago=0):
    return time.strftime("%Y-%m-%dT%H:%M:%S.1234567Z", time.gmtime(time.time() - 60 * minutes_ago)).replace(".1234567", ".12")


def queue_row(number, download, size=1000, left=400, status="downloading", state="downloading", health="ok", messages=(), **extra):
    return {"id": number, "downloadId": download, "title": f"release.{number}", "size": size, "sizeleft": left,
            "timeleft": "00:10:00", "status": status, "trackedDownloadState": state, "trackedDownloadStatus": health,
            "statusMessages": [{"title": "release", "messages": list(messages)}] if messages else []} | extra


def movie(title, tmdb):
    return {"movieId": tmdb, "movie": {"title": title, "year": 2031, "tmdbId": tmdb}}


def episode(number):
    return {"seriesId": 1, "series": {"title": "Example Show", "tvdbId": 77}, "episode": {"seasonNumber": 2, "episodeNumber": number}}


def day(ahead):
    return time.strftime("%Y-%m-%dT00:00:00Z", time.gmtime(time.time() + 86400 * ahead))


CALENDAR = {
    "radarr": [{"title": "Winter Atlas", "year": 2032, "inCinemas": day(-200), "digitalRelease": day(3), "physicalRelease": day(40), "hasFile": False}],
    "sonarr": [{"series": {"title": "Example Show"}, "seasonNumber": 2, "episodeNumber": n, "title": f"Part {n}",
                "airDateUtc": iso(-60 * 24 * n), "hasFile": n == 1} for n in (1, 2, 8)],
    "lidarr": [{"artist": {"artistName": "The Examples"}, "title": "More Songs", "releaseDate": day(2), "statistics": {"percentOfTracks": 0}}],
}
SESSIONS = {"MediaContainer": {"size": 2, "Metadata": [
    {"type": "episode", "grandparentTitle": "Example Show", "parentIndex": 2, "index": 1, "title": "Part 1", "duration": 1000, "viewOffset": 250,
     "User": {"title": "Sam"}, "Player": {"title": "Living room", "state": "playing"}, "TranscodeSession": {"videoDecision": "transcode"}},
    {"type": "movie", "title": "Morning Tide", "year": 2031, "duration": 1000, "viewOffset": 900,
     "User": {"title": "Alex"}, "Player": {"product": "Plex Web", "state": "paused"}}]}}


def default_answers():
    """{app: {path: answer}}"""
    arr = {"health": [], "wanted/missing": {"totalRecords": 12, "records": []},
           "rootfolder": [{"path": "/movies", "freeSpace": 900e9, "accessible": True}], "history": {"records": []}}
    answers = {
        "radarr": arr | {
            "queue": {"records": [
                queue_row(1, "SAB_1", **movie("Paper Lanterns", 101)),
                queue_row(2, "SAB_9", left=0, status="completed", state="importPending", health="warning",
                          messages=["No files found are eligible for import in /downloads/example"], **movie("Quiet Harbor", 102)),
                queue_row(3, "SAB_2", left=1000, **movie("Glass Orchard", 103))]},
            "health": [{"source": "IndexerStatusCheck", "type": "warning", "message": "Indexers unavailable due to failures: Example"},
                       {"source": "UpdateCheck", "type": "notice", "message": "An update is available"}],
            "history": {"records": [
                {"id": 9, "downloadId": "SAB_5", "eventType": "downloadFolderImported", "date": iso(90), "data": {}, **movie("Morning Tide", 104)},
                {"id": 8, "downloadId": "SAB_5", "eventType": "grabbed", "date": iso(200), "data": {}, **movie("Morning Tide", 104)},
                {"id": 7, "downloadId": "SAB_6", "eventType": "downloadFailed", "date": iso(300),
                 "data": {"message": "Aborted, cannot be completed"}, **movie("Copper Road", 105)},
                {"id": 6, "downloadId": "SAB_0", "eventType": "downloadFolderImported", "date": iso(60 * 24 * 30), "data": {}, **movie("Old News", 106)}]}},
        "sonarr": arr | {
            "queue": {"records": [queue_row(n, "SAB_3", left=1000, **episode(n)) for n in range(1, 9)]},
            "rootfolder": [{"path": "/tv", "freeSpace": 20e9, "accessible": True}],
            "history": {"records": [{"id": n, "downloadId": "SAB_7", "eventType": "downloadFolderImported", "date": iso(30),
                                     "data": {}, **episode(n)} for n in (1, 2)]}},
        "lidarr": arr | {"queue": {"records": []}, "history": {"records": [
            {"id": 1, "downloadId": "SAB_8", "eventType": "downloadImported", "date": iso(10), "data": {},
             "artist": {"artistName": "The Examples"}, "album": {"title": "Sample Songs"}}]}},
        "sabnzbd": {
            "queue": {"queue": {"paused": False, "kbpersec": "25600.00", "diskspace1": "400.00", "diskspace2": "400.00", "slots": [
                {"nzo_id": "SAB_1", "filename": "paper.lanterns.2031", "status": "Downloading", "percentage": "62", "mb": "9000.0", "mbleft": "3400.0", "timeleft": "0:02:16"},
                {"nzo_id": "SAB_2", "filename": "glass.orchard.2031", "status": "Downloading", "percentage": "0", "mb": "8000.0", "mbleft": "8000.0", "timeleft": "0:07:30"},
                {"nzo_id": "SAB_3", "filename": "example.show.s02", "status": "Paused", "percentage": "0", "mb": "800.0", "mbleft": "800.0", "timeleft": "0:00:00"},
                {"nzo_id": "SAB_4", "filename": "a manual download", "status": "Downloading", "percentage": "0", "mb": "10.0", "mbleft": "10.0", "timeleft": "0:08:00"}]}},
            "history": {"history": {"slots": [
                {"nzo_id": "SAB_10", "name": "unpacking.now", "status": "Extracting", "completed": int(time.time()), "fail_message": ""},
                {"nzo_id": "SAB_11", "name": "broken by hand", "status": "Failed", "completed": int(time.time()) - 600, "fail_message": "Unpacking failed, archive requires a password"},
                {"nzo_id": "SAB_6", "name": "copper.road", "status": "Failed", "completed": int(time.time()) - 600, "fail_message": "Aborted"},
                {"nzo_id": "SAB_5", "name": "morning.tide", "status": "Completed", "completed": int(time.time()), "fail_message": ""}]}}},
        "seerr": {
            "request?failed": {"results": []},
            "request?pending": {"results": [{"id": 1, "type": "movie", "status": 1, "createdAt": iso(600), "media": {"tmdbId": 201, "status": 2}}]},
            "request?processing": {"results": [
                {"id": 2, "type": "movie", "status": 2, "createdAt": iso(500), "media": {"tmdbId": 101, "status": 3}},
                {"id": 3, "type": "tv", "status": 2, "createdAt": iso(400), "media": {"tmdbId": 300, "tvdbId": 88, "status": 4}}]},
            "movie/201": {"title": "Winter Atlas", "releaseDate": "2032-01-05"}, "movie/101": {"title": "Paper Lanterns", "releaseDate": "2031-02-02"},
            "tv/300": {"name": "Other Show", "firstAirDate": "2030-09-09"}},
        "audiobookshelf": {
            "libraries": {"libraries": [{"id": "lib one", "mediaType": "book"}]},
            "libraries/lib%20one/items": {"results": [{"addedAt": int(time.time() * 1000) - 3_600_000, "media": {"metadata": {"title": "The Long Shelf", "authorName": "A. N. Author"}}}]}},
        "calibre": {"/ajax/search": {"book_ids": [7]}, "/ajax/books": {"7": {"title": "Field Notes", "authors": ["B. Writer"], "timestamp": iso(120).replace("Z", "+00:00")}}},
        "plex": {"/library/recentlyAdded": {"MediaContainer": {"Metadata": [
            {"type": "season", "title": "Season 2", "parentTitle": "Example Show", "addedAt": int(time.time()) - 1500}]}}},
        "cwa": {"/opds/new": '<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>x</title>'
                             '<entry><title>Tides &amp; Time</title><author><name>C. Scribe</name></author></entry></feed>'},
    }
    for kind, rows in CALENDAR.items():
        answers[kind]["calendar"] = rows
    answers["plex"]["/status/sessions"] = SESSIONS
    answers["prowlarr"] = {
        "/api/v1/indexer": [{"id": 1, "name": "Second Index", "enable": True}, {"id": 2, "name": "First Index", "enable": True}, {"id": 3, "name": "Third Index", "enable": False}],
        "/api/v1/indexerstatus": [{"id": 9, "indexerId": 1, "disabledTill": iso(-90)}, {"id": 8, "indexerId": 2, "disabledTill": iso(90)}]}
    answers["immich"] = {
        "/api/server/statistics": {"photos": 45904, "videos": 793, "usage": 5 * 10**11, "usageByUser": [{}, {}, {}]},
        "/api/assets/statistics": {"images": 12, "videos": 3, "total": 15},
        "/api/albums": [{"id": "11111111-aaaa", "albumName": "Family"}],
        "/api/search/random": [{"id": f"0000000{n}-aaaa", "localDateTime": f"203{n}-04-01T10:00:00.000Z"} for n in range(1, 4)]}
    for n in range(1, 4):
        answers["immich"][f"/api/assets/0000000{n}-aaaa/thumbnail"] = b"\xff\xd8\xff" + bytes([n]) * 50
    return answers


class FakeApps:
    """One small server for each app. Change .answers to change what they say."""

    def __init__(self):
        self.answers, self.requests, self.servers, self.urls = default_answers(), [], [], {}
        self.bodies = []
        for kind in self.answers:
            server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler(kind))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.servers.append(server)
            self.urls[kind] = f"http://127.0.0.1:{server.server_port}"

    def close(self):
        for server in self.servers:
            server.shutdown()
            server.server_close()

    def _find(self, kind, path, query):
        """Returns the name of the answer, or None."""
        if kind in ("radarr", "sonarr", "lidarr"):
            prefix = "/api/v1/" if kind == "lidarr" else "/api/v3/"
            return path[len(prefix):] if path.startswith(prefix) else None
        if kind == "sabnzbd":
            return query.get("mode", [""])[0] if path == "/api" else None
        if kind == "seerr" and path == "/api/v1/request":
            return "request?" + query["filter"][0]
        if kind == "seerr":
            return path[len("/api/v1/"):]
        return path[len("/api/"):] if kind == "audiobookshelf" else path

    def _allowed(self, kind, headers, query, path):
        if kind == "sabnzbd":
            return query.get("apikey") == [KEY]
        if kind == "audiobookshelf":
            return headers.get("Authorization") == f"Bearer {KEY}"
        if kind == "plex":
            return headers.get("X-Plex-Token") == KEY
        if kind == "cwa":
            return headers.get("Authorization") == "Basic " + base64.b64encode(LOGIN.encode()).decode()
        if kind == "calibre":
            import urllib.request
            header = headers.get("Authorization") or ""
            if not header.startswith("Digest "):
                return False
            got = urllib.request.parse_keqv_list(urllib.request.parse_http_list(header[7:]))
            name, password = LOGIN.split(":", 1)
            h = lambda text: hashlib.md5(text.encode()).hexdigest()
            return got["response"] == h(":".join([h(f"{name}:calibre:{password}"), got["nonce"], got["nc"], got["cnonce"], "auth", h("GET:" + path)]))
        return headers.get("X-Api-Key") == KEY

    def _handler(self, kind):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                parts = urlsplit(self.path)
                query = parse_qs(parts.query)
                fake.requests.append((kind, self.command, parts.path))
                if not fake._allowed(kind, self.headers, query, self.path):
                    self.send_response(403 if kind == "sabnzbd" else 401)
                    if kind == "calibre":
                        self.send_header("WWW-Authenticate", 'Digest realm="calibre", nonce="abc", algorithm="MD5", qop="auth"')
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                answer = fake.answers[kind].get(fake._find(kind, parts.path, query))
                if isinstance(answer, tuple):  # (status, location)
                    self.send_response(answer[0])
                    self.send_header("Location", answer[1])
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = answer if isinstance(answer, bytes) else (answer if isinstance(answer, str) else json.dumps(answer)).encode()
                self.send_response(404 if answer is None else 200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                fake.bodies.append(json.loads(self.rfile.read(length)))
                self.do_GET()

            def log_message(self, *args):
                pass

        return Handler

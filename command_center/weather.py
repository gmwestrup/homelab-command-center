"""Weather from your own Tempest station.

The Tempest hub announces every reading on the home network, so the current weather needs no
account and no internet. A forecast does: it comes from Tempest itself, with a personal token.
Everything here is metric. The browser shows it in the units of its own language.
"""

from __future__ import annotations

import json
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from .db import Database, utcnow

PORT = 50222
CLOUD = "https://swd.weatherflow.com/swd/rest"
FRESH = timedelta(minutes=10)  # a station reports every minute
FORECAST_SECONDS = 900


def _number(value: Any, low: float, high: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if low <= value <= high else None


def feels_like(temp: float, humidity: float | None, wind: float | None) -> float:
    """Wind chill in the cold and heat index in the heat, as the US weather service works them out."""
    f, mph = temp * 9 / 5 + 32, (wind or 0) * 2.23694
    if f <= 50 and mph > 3:
        f = 35.74 + 0.6215 * f - 35.75 * mph**0.16 + 0.4275 * f * mph**0.16
    elif f >= 80 and humidity is not None and humidity >= 40:
        h = humidity
        f = (-42.379 + 2.04901523 * f + 10.14333127 * h - 0.22475541 * f * h - 6.83783e-3 * f * f - 5.481717e-2 * h * h
             + 1.22874e-3 * f * f * h + 8.5282e-4 * f * h * h - 1.99e-6 * f * f * h * h)
    return round((f - 32) * 5 / 9, 1)


def read_announcement(data: bytes) -> dict[str, Any] | None:
    """One reading, from what the hub says on the network. None for anything else."""
    try:
        message = json.loads(data)
        if message.get("type") != "obs_st":
            return None
        obs = message["obs"][-1]
        at = datetime.fromtimestamp(obs[0], timezone.utc).isoformat(timespec="seconds")
        temp = _number(obs[7], -90, 70)
        if temp is None:
            return None
        humidity, wind = _number(obs[8], 0, 100), _number(obs[2], 0, 150)
        return {"at": at, "temp": temp, "humidity": humidity, "wind": wind, "gust": _number(obs[3], 0, 150),
                "direction": _number(obs[4], 0, 360), "rain": _number(obs[12], 0, 100) or 0.0,
                "raining": obs[13] in (1, 2, 3), "feels": feels_like(temp, humidity, wind),
                "serial": str(message.get("serial_number") or "")[:40]}
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError, OSError, RecursionError):
        return None


def add_reading(db: Database, reading: dict[str, Any], serial: str = "") -> bool:
    """Keep the newest reading, and the rain of each hour of the last day."""
    before = json.loads(db.all_meta().get("weather_station") or "{}")
    if serial and reading["serial"].upper() != serial.upper():
        return False
    if before and reading["at"] <= before["at"]:
        return False  # announced twice, for example over two network cables
    oldest = (datetime.fromisoformat(reading["at"]) - timedelta(hours=23)).isoformat()[:13]
    hours = {h: mm for h, mm in before.get("hours", {}).items() if h >= oldest}
    hour = reading["at"][:13]
    hours[hour] = round(hours.get(hour, 0) + reading["rain"], 4)
    db.set_meta("weather_station", json.dumps(reading | {"hours": hours, "rain_day": round(sum(hours.values()), 2)}))
    return True


class WeatherError(Exception):
    """A short reason that is safe to show."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _ask(path: str, params: dict[str, Any], base: str) -> dict[str, Any]:
    try:
        url = f"{base}/{path}?{urllib.parse.urlencode(params)}"
        with urllib.request.build_opener(_NoRedirect()).open(url, timeout=15) as response:
            answer = json.loads(response.read(5_000_000))
    except urllib.error.HTTPError as exc:
        exc.close()
        raise WeatherError("Tempest did not accept CC_TEMPEST_TOKEN." if exc.code in (401, 403)
                           else f"Tempest answered with error {exc.code}.") from None
    except (OSError, ValueError) as exc:  # the text of these can repeat the token
        raise WeatherError(f"Could not get the forecast ({type(getattr(exc, 'reason', exc)).__name__}).") from None
    if not isinstance(answer, dict):
        raise WeatherError("The forecast was not understood.")
    return answer


def read_forecast(token: str, station: str, base: str = CLOUD) -> dict[str, Any]:
    if not station:
        stations = _ask("stations", {"token": token}, base).get("stations") or []
        if not stations:
            raise WeatherError("There is no station in this Tempest account.")
        station = str(stations[0].get("station_id"))
    answer = _ask("better_forecast", {"station_id": station, "token": token, "units_temp": "c", "units_wind": "mps",
                                      "units_pressure": "mb", "units_precip": "mm", "units_distance": "km"}, base)
    try:
        now, days = answer.get("current_conditions") or {}, []
        for day in answer["forecast"]["daily"][:6]:
            days.append({"day": f"{day['month_num']:02}-{day['day_num']:02}", "conditions": str(day.get("conditions") or "")[:60],
                         "icon": str(day.get("icon") or "")[:40], "high": _number(day.get("air_temp_high"), -90, 70),
                         "low": _number(day.get("air_temp_low"), -90, 70), "chance": _number(day.get("precip_probability"), 0, 100)})
        current = None
        temp = _number(now.get("air_temperature"), -90, 70)
        if temp is not None:
            feels = _number(now.get("feels_like"), -120, 90)
            current = {"at": datetime.fromtimestamp(now["time"], timezone.utc).isoformat(timespec="seconds"), "temp": temp,
                       "humidity": _number(now.get("relative_humidity"), 0, 100), "wind": _number(now.get("wind_avg"), 0, 150),
                       "gust": _number(now.get("wind_gust"), 0, 150), "direction": _number(now.get("wind_direction"), 0, 360),
                       "feels": temp if feels is None else feels, "raining": False, "rain_day": None}
        return {"station": station, "conditions": str(now.get("conditions") or "")[:60], "icon": str(now.get("icon") or "")[:40],
                "current": current, "days": days}
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError):
        raise WeatherError("The forecast was not understood.") from None


@dataclass
class Weather:
    """Listens to the hub, and asks for the forecast now and then."""
    db: Database
    token: str = field(default="", repr=False)
    station: str = ""
    serial: str = ""
    port: int = PORT
    base: str = CLOUD
    _asked_at: float = 0.0

    def start(self, stop: threading.Event) -> None:
        self.db.set_meta("weather_since", utcnow())
        threading.Thread(target=self._listen, args=(stop,), daemon=True).start()

    def _listen(self, stop: threading.Event) -> None:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # other Tempest programs listen too
                if hasattr(socket, "SO_REUSEPORT"):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                sock.bind(("", self.port))
                sock.settimeout(2)
                while not stop.is_set():
                    try:
                        data = sock.recv(65_535)
                    except socket.timeout:
                        continue
                    except OSError:
                        stop.wait(2)
                        continue
                    reading = read_announcement(data)
                    try:
                        if reading:
                            add_reading(self.db, reading, self.serial)
                    except Exception as exc:  # a busy database must not end the listening
                        print(f"weather: {type(exc).__name__}", file=sys.stderr, flush=True)
        except OSError as exc:
            print(f"weather: cannot listen for the Tempest hub ({exc.strerror or type(exc).__name__})", file=sys.stderr, flush=True)

    def update(self) -> None:
        if not self.token or self._asked_at and time.monotonic() - self._asked_at < FORECAST_SECONDS:
            return
        self._asked_at = time.monotonic()
        before = json.loads(self.db.all_meta().get("weather_forecast") or "{}")
        try:
            data = read_forecast(self.token, self.station or before.get("station", ""), self.base) | {"at": utcnow(), "error": ""}
        except WeatherError as exc:
            print(f"weather: {exc}", file=sys.stderr, flush=True)
            data = before | {"error": str(exc)}
        self.db.set_meta("weather_forecast", json.dumps(data))


def forget(db: Database) -> None:
    for key in ("weather_since", "weather_station", "weather_forecast"):
        db.take_meta(key)


def overview(meta: dict[str, str], now: datetime) -> dict[str, Any] | None:
    """What the Home page shows. The station itself comes first, and the forecast fills in the rest."""
    if "weather_since" not in meta:
        return None
    station, forecast = (json.loads(meta.get(k) or "{}") for k in ("weather_station", "weather_forecast"))
    fresh = lambda row, limit: bool(row) and now - datetime.fromisoformat(row["at"]) < limit
    usable = forecast if forecast.get("at") and fresh(forecast, timedelta(hours=6)) else {}
    current = station if fresh(station, FRESH) else None
    if not current and usable.get("current") and fresh(usable["current"], timedelta(hours=1)):
        current = usable["current"]
    shown = {k: current.get(k) for k in ("at", "temp", "feels", "humidity", "wind", "gust", "direction", "raining", "rain_day")} \
        if current else None
    message = forecast.get("error", "")
    if not shown:
        waiting = now - datetime.fromisoformat(meta["weather_since"]) < timedelta(minutes=3)
        message = "Listening for your Tempest…" if waiting else message or "Nothing was heard from your Tempest hub."
    return {"current": shown, "conditions": usable.get("conditions", ""), "icon": usable.get("icon", ""),
            "days": usable.get("days", []), "message": message}

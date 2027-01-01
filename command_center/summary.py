"""What happened in the last seven days, for the Trends page and as a weekly message."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from typing import Any

from . import certificates, home, trends
from .alerts import Alerter
from .db import Database

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
SEND_HOUR = 9


def _size(size: float) -> str:
    size = abs(size)
    return f"{size / 1e12:.1f} TB" if size >= 1e12 else f"{size / 1e9:.0f} GB"


def _count(number: int, one: str, many: str = "") -> str:
    return f"{number} {one if number == 1 else many or one + 's'}"


def week(db: Database, now: datetime | None = None) -> list[dict[str, str]]:
    """[{"area", "text", "level"}], where level is good, check or problem."""
    now = now or datetime.now(timezone.utc)
    meta, start = db.all_meta(), (now - timedelta(days=7)).isoformat(timespec="seconds")
    lines: list[dict[str, str]] = []
    add = lambda area, text, level="good": lines.append({"area": area, "text": text, "level": level})

    known = home.names(db)
    outages = [o for o in db.outages(start) if o["name"] in known]
    if outages:
        worst = home.reliability(db, now)["worst"][0]
        add("Outages", f"{_count(len(outages), 'outage')} of {_count(len({o['name'] for o in outages}), 'service or device', 'services and devices')}. "
            f"{worst['label']} dropped out most: {_count(worst['count'], 'time')}.", "check")
    elif known:
        add("Outages", f"None. All {len(known)} services and devices stayed up." if len(known) > 1 else "None.")
    for disk in trends.forecasts(db, now):
        if disk["week"] is None or abs(disk["week"]) < 1e9 and disk["full_in"] is None:
            continue
        text = f"{disk['host']} {disk['name']}: {_size(disk['week'])} {'more' if disk['week'] >= 0 else 'less'} than a week ago, {disk['percent']:.0f}% full."
        if disk["full_in"] is not None:
            text += f" Full {trends.in_words(disk['full_in'])} at this pace."
        add("Disks", text, "check" if disk["full_in"] is not None and disk["full_in"] <= trends.SOON_DAYS else "good")
    media = json.loads(meta.get("media") or "{}")
    added = [r for r in media.get("recent", []) if r["step"] == "added" and r["at"] >= start]
    if media:
        add("Added", f"{len(added)}{'+' if len(media.get('recent', [])) >= 80 else ''} downloads were added to your library." if added else "Nothing was added to your library.")
    fresh = db.new_devices_since(start)
    if fresh:
        add("Network", f"{_count(fresh, 'new device')} on your network.", "check")
    for text in certificates.ending(meta, now).values():
        add("Certificates", f"{text}.", "check")
    today, last = now.date().isoformat(), (now + timedelta(days=30)).date().isoformat()
    for asset in db.warranties_between(today, last):
        add("Warranty", f"The warranty for {asset['name']} ends on {asset['warranty_end']}.", "check")
    still = [a for k, a in db.open_alerts().items() if home.AREAS.get(k.partition(":")[0], ("", "", ""))[2] == "problem"]
    if still:
        add("Open now", f"{_count(len(still), 'problem')} still need{'s' if len(still) == 1 else ''} attention.", "problem")
    return lines


def send_when_due(db: Database, alerter: Alerter | None, weekday: str, now: datetime | None = None) -> bool:
    """Once a week, after nine in the morning. now is the local time of this machine."""
    if not alerter or not weekday:
        return False
    now = now or datetime.now().astimezone()
    today = now.date().isoformat()
    if now.weekday() != WEEKDAYS.index(weekday) or now.hour < SEND_HOUR or db.all_meta().get("summary_sent") == today:
        return False
    lines = week(db, now.astimezone(timezone.utc))
    try:
        alerter.send("Your week", "\n".join(f"{line['area']}: {line['text']}" for line in lines) or "Nothing to report.")
    except (OSError, ValueError) as exc:
        print(f"summary: could not send ({type(exc).__name__})", file=sys.stderr, flush=True)
        return False  # tried again next round
    db.set_meta("summary_sent", today)
    return True


def parse_weekday(text: str | None) -> str:
    value = (text or "").strip().lower()
    if value in ("", "0", "off", "no"):
        return ""
    found = [d for d in WEEKDAYS if len(value) >= 3 and d.startswith(value)]
    if len(found) != 1:
        raise ValueError("CC_WEEKLY_SUMMARY must be a day of the week, such as sunday")
    return found[0]

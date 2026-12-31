"""Matches network observations to inventory assets.

Rules, in order:
1. A MAC address is the strongest key. Same MAC means same asset, even if the
   IP address changed.
2. Without a MAC, a unique hostname can match an asset. This is recorded as an
   inferred match.
3. Without a MAC or hostname, an IP can match an asset that has no MAC. This is
   a weak match and is recorded as one. IP alone never creates a confirmed link.
4. Anything else creates a new asset.

Every fact is stored with its confidence level: discovered, inferred, or confirmed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .db import Database, utcnow
from .oui import is_locally_administered, vendor_for_mac

MAC_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")


@dataclass(frozen=True)
class Observation:
    ip: str | None = None
    mac: str | None = None
    hostname: str | None = None
    source: str = "scan"


def normalize_mac(raw: str) -> str:
    mac = raw.strip().lower().replace("-", ":")
    if not MAC_RE.match(mac):
        raise ValueError(f"invalid MAC address: {raw!r}")
    return mac


def _resolve(db: Database, obs: Observation, mac: str | None) -> tuple[str | None, str | None]:
    """Return (asset_id, basis). basis is None for a MAC match or no match."""
    if mac:
        return db.find_asset_by_address("mac", mac), None
    if obs.hostname:
        found = db.find_asset_by_hostname(obs.hostname)
        if found:
            return found, "hostname match (inferred)"
    if obs.ip:
        found = db.find_asset_by_unverified_ip(obs.ip)
        if found:
            return found, "IP address only (weak; not proof of identity)"
    return None, None


def process_observations(
    db: Database,
    observations: list[Observation],
    *,
    now: str | None = None,
    oui_table: dict[str, str] | None = None,
) -> list[str]:
    """Record observations and return the asset IDs they were matched to."""
    now = now or utcnow()
    touched: list[str] = []
    for obs in observations:
        mac = normalize_mac(obs.mac) if obs.mac else None
        if mac is None and obs.ip is None:
            continue

        asset_id, basis = _resolve(db, obs, mac)
        if asset_id is None:
            asset_id = db.create_asset(now)

        db.touch_asset(asset_id, now)
        if obs.ip:
            db.touch_address(asset_id, "ip", obs.ip, now)
        if basis:
            db.set_attribute(asset_id, "identity_basis", basis, "inferred", "matcher", now)
        if mac:
            db.touch_address(asset_id, "mac", mac, now)
            if is_locally_administered(mac):
                db.set_attribute(
                    asset_id, "mac_type", "locally administered (randomized or virtual)",
                    "inferred", "mac-address", now,
                )
            else:
                db.set_attribute(
                    asset_id, "mac_type", "vendor-assigned", "discovered", "mac-address", now,
                )
                vendor = vendor_for_mac(mac, oui_table or {})
                if vendor:
                    db.set_attribute(asset_id, "manufacturer", vendor, "inferred", "oui-prefix", now)
        if obs.hostname:
            db.set_attribute(asset_id, "hostname", obs.hostname, "discovered", obs.source, now)

        touched.append(asset_id)
    return touched

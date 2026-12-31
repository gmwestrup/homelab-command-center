"""MAC address vendor lookup from a user-supplied OUI table.

Command Center does not bundle the IEEE registry. Point CC_OUI_FILE (or --oui-file)
at a CSV you maintain, with one "PREFIX,Vendor" pair per line, for example
"00:AA:BB,Example Vendor". Lines starting with # are ignored.
"""

from __future__ import annotations

import re
from pathlib import Path

PREFIX_RE = re.compile(r"^[0-9a-f]{2}:[0-9a-f]{2}:[0-9a-f]{2}$")


def is_locally_administered(mac: str) -> bool:
    """True when the second-lowest bit of the first octet is set.

    Randomized, virtual, and many private MAC addresses set this bit, so an
    OUI lookup says nothing about their manufacturer.
    """
    return bool(int(mac.split(":")[0], 16) & 0x02)


def load_oui_csv(path: str | Path) -> dict[str, str]:
    table: dict[str, str] = {}
    text = Path(path).read_text(encoding="utf-8")
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        prefix, _, vendor = line.partition(",")
        prefix = prefix.strip().lower().replace("-", ":")
        vendor = vendor.strip()
        if not PREFIX_RE.match(prefix) or not vendor:
            raise ValueError(f"{path}:{lineno}: expected 'PREFIX,Vendor', got {raw!r}")
        table[prefix] = vendor
    return table


def vendor_for_mac(mac: str, table: dict[str, str]) -> str | None:
    if not table or is_locally_administered(mac):
        return None
    return table.get(mac[:8])

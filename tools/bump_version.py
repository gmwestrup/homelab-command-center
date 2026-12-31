#!/usr/bin/env python3
"""Set a new version in pyproject.toml and command_center/__init__.py, and date the changelog.

Usage: python tools/bump_version.py X.Y.Z
Move your notes from [Unreleased] first. They end up under the new version heading.
"""

from __future__ import annotations

import datetime
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not VERSION_RE.match(argv[1]):
        print("usage: python tools/bump_version.py X.Y.Z", file=sys.stderr)
        return 2
    new = argv[1]

    pyproject = ROOT / "pyproject.toml"
    text, n = re.subn(r'^version = "[^"]+"', f'version = "{new}"', pyproject.read_text(encoding="utf-8"), count=1, flags=re.M)
    if n != 1:
        print("error: version line not found in pyproject.toml", file=sys.stderr)
        return 1
    pyproject.write_text(text, encoding="utf-8")

    init = ROOT / "command_center" / "__init__.py"
    text, n = re.subn(r'^__version__ = "[^"]+"', f'__version__ = "{new}"', init.read_text(encoding="utf-8"), count=1, flags=re.M)
    if n != 1:
        print("error: __version__ not found in command_center/__init__.py", file=sys.stderr)
        return 1
    init.write_text(text, encoding="utf-8")

    changelog = ROOT / "CHANGELOG.md"
    text = changelog.read_text(encoding="utf-8")
    if "## [Unreleased]\n" not in text:
        print("error: '## [Unreleased]' heading not found in CHANGELOG.md", file=sys.stderr)
        return 1
    today = datetime.date.today().isoformat()
    text = text.replace("## [Unreleased]\n", f"## [Unreleased]\n\n## [{new}] - {today}\n", 1)
    changelog.write_text(text, encoding="utf-8")

    print(f"Bumped to {new}. Review CHANGELOG.md, then commit to main and push.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

#!/usr/bin/env python3
"""Check that workflow files parse, every version location agrees, and the changelog has notes.

    python tools/check_release.py                   check and report
    python tools/check_release.py --print-version   check and print only the version
"""
import glob
import pathlib
import re
import subprocess
import sys

import yaml

root = pathlib.Path(__file__).resolve().parent.parent


def find(path, pattern):
    match = re.search(pattern, (root / path).read_text(encoding="utf-8"), re.M)
    return match.group(1) if match else None


for name in glob.glob(str(root / ".github" / "workflows" / "*.yml")):
    yaml.safe_load(pathlib.Path(name).read_text(encoding="utf-8"))

versions = {
    "pyproject.toml": find("pyproject.toml", r'^version = "([^"]+)"'),
    "command_center/__init__.py": find("command_center/__init__.py", r'^__version__ = "([^"]+)"'),
    "README.md badge": find("README.md", r"badge/version-([^-]+)-"),
}
if len(set(versions.values())) != 1:
    sys.exit(f"Versions differ: {versions}. Run python tools/bump_version.py X.Y.Z")
version = versions["pyproject.toml"]
if not re.fullmatch(r"\d+\.\d+\.\d+", version or ""):
    sys.exit(f"Version {version!r} is not X.Y.Z")
subprocess.run([sys.executable, str(root / "tools" / "changelog_section.py"), version],
               cwd=root, check=True, stdout=subprocess.DEVNULL)
print(version if "--print-version" in sys.argv else f"version {version} OK, workflows and changelog OK")

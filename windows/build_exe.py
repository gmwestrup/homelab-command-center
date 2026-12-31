"""Build dist/HomelabCommandCenter-vX.Y.Z.exe. Needs: pip install pyinstaller"""

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
version = re.search(r'^__version__ = "([^"]+)"',
                    (ROOT / "command_center" / "__init__.py").read_text(encoding="utf-8"), re.M).group(1)
subprocess.run([
    sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--console",
    "--name", f"HomelabCommandCenter-v{version}",
    "--icon", str(ROOT / "windows" / "homelab-command-center.ico"),
    "--paths", str(ROOT),
    "--add-data", f"{ROOT / 'command_center' / 'static'}{os.pathsep}command_center/static",
    "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build"), "--specpath", str(ROOT / "build"),
    str(ROOT / "windows" / "launcher.py"),
], check=True)

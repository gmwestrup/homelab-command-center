"""Entry point for HomelabCommandCenter.exe.

With no arguments (a double-click) it starts the web interface and opens the browser.
With arguments it behaves like the command line, for example:
    HomelabCommandCenter.exe scan --networks 192.168.x.0/24
Data is kept in %LOCALAPPDATA%\\HomelabCommandCenter unless CC_DB says otherwise.
"""

import os
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def default_db() -> str:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return str(Path(base) / "HomelabCommandCenter" / "command-center.db")


def is_running(url: str) -> bool:
    try:
        with urllib.request.urlopen(url + "/api/health", timeout=1) as response:
            return b'"version"' in response.read()
    except OSError:
        return False


def open_when_ready(url: str) -> None:
    for _ in range(60):
        if is_running(url):
            webbrowser.open(url)
            return
        time.sleep(0.5)


def main() -> int:
    os.environ.setdefault("CC_DB", default_db())
    from command_center.cli import main as cli_main

    if len(sys.argv) > 1:
        return cli_main()

    url = f"http://127.0.0.1:{os.environ.get('CC_PORT', '8080')}"
    quiet = os.environ.get("CC_NO_BROWSER") == "1"
    if is_running(url):
        print(f"Already running at {url}")
        if not quiet:
            webbrowser.open(url)
        return 0
    if not quiet:
        threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
    print(f"Your data: {os.environ['CC_DB']}")
    print("Close this window to stop the program.")
    code = cli_main(["serve", "--collect"])
    if code and not quiet:
        input("Press Enter to close.")
    return code


if __name__ == "__main__":
    sys.exit(main())

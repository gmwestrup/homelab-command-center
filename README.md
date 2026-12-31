<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/logo-horizontal-dark.svg">
    <img src="brand/logo-horizontal.svg" alt="Homelab Command Center" width="520">
  </picture>
</p>

# Homelab Command Center

![Version](https://img.shields.io/badge/version-0.1.0-47264F) ![Python](https://img.shields.io/badge/python-3.10%2B-3776AB) ![License](https://img.shields.io/badge/license-MIT-2F9E63) ![Status](https://img.shields.io/badge/status-early%20release-E2A23B)

Know what you own. Know where it is. Know what is running.

One local app for your homelab. It keeps an asset register with lifecycle and warranty dates, reviews devices seen on your network before anything is linked to an asset, and shows whether your services and containers are up.

**Early release.** Needs Python 3.10 or later and no other packages. Runs on Windows and Linux, and in Docker. See [docs/ROADMAP.md](docs/ROADMAP.md) for what comes next.

## What it does

- **Asset register.** Add, edit, search and filter technology assets. Track category, status, location, owner, serial, purchase date and warranty end. Asset IDs stay stable across edits.
- **CSV exchange.** Import and export assets. Rows with malformed dates or unknown categories are reported, not silently dropped. Existing IDs are skipped, never overwritten.
- **Device review.** Devices come from a router or DHCP CSV, or from an ARP scan of ranges you list. They wait in a review queue. You link each one to an existing asset or create a new asset from it. Scans never create assets by themselves, and an IP address is never used as an identity.
- **Status.** Checks HTTP(S) URLs and TCP ports you list, and optionally lists Docker containers (read-only, off by default).

## How it works

![Devices from your router, DHCP server or a scan wait in a review queue. You link each one to an asset.](assets/workflow.svg)

![The asset register and the device review queue, with sample data.](assets/register-example.svg)

## Windows

**The easy way:** download `HomelabCommandCenter-vX.Y.Z.exe` from [Releases](https://github.com/gmwestrup/homelab-command-center/releases) and double-click it. It opens in your browser. The program is not code-signed, so Windows may show a warning the first time. Your data is kept in `%LOCALAPPDATA%\HomelabCommandCenter`.

**With Python 3.10 or later:** double-click `windows\Start Command Center.bat`, or use the commands:

```powershell
python -m command_center demo                  # sample data, clearly labeled
python -m command_center serve                 # http://127.0.0.1:8080
python -m command_center scan --networks 192.168.1.0/24 --network home
python tests\test_smoke.py
```

The scan reads `arp -a`, which lists only devices your PC has talked to recently.

## Docker

1. Download `homelab-command-center-docker-vX.Y.Z.zip` from [Releases](https://github.com/gmwestrup/homelab-command-center/releases) and unzip it.
2. Copy `.env.example` to `.env`. Set `CC_PASSWORD`, `CC_SERVICES` and `CC_SCAN_NETWORKS`.
3. Start it:

```bash
docker compose up -d
```

In Portainer, paste `compose.yaml` into a new stack and enter the same settings as environment variables. Set `CC_DATA_DIR` to a full path there.

By default the page opens only on the Docker machine itself, at `http://127.0.0.1:8080`. To reach it from other computers on your network, set `CC_BIND=0.0.0.0`. The login page is then visible to your whole network, so choose a long password and never expose it to the internet.

The `collector` service uses host networking so its scans see your real network. To build the image yourself, use `docker compose -f compose.yaml -f compose.build.yaml up -d --build`.

## Configuration

| Variable | Purpose | Default |
|---|---|---|
| `CC_DB` | SQLite database path | `data/command-center.db` |
| `CC_HOST`, `CC_PORT` | Listen address and port for `serve` | `127.0.0.1`, `8080` |
| `CC_PASSWORD` | Required before listening on a network address. Enables login. | not set |
| `CC_USERNAME` | Login user name | `admin` |
| `CC_SERVICES` | `Name=URL` or `Name=host:port`, comma-separated | not set |
| `CC_SCAN_NETWORKS` | Authorized IPv4 ranges to scan | not set |
| `CC_NETWORK_LABEL` | Label for the scanned network | `lan` |
| `CC_OUI_FILE` | Your own `PREFIX,Vendor` CSV, shown as a vendor suggestion | not set |
| `CC_DATA_DIR`, `CC_BIND`, `CC_WEB_PORT` | Compose only: data folder, and the address and port the page is published on | `./data`, `127.0.0.1`, `8080` |
| `PUID`, `PGID` | Docker only: the user that owns the data folder | `1000`, `1000` |
| `CC_DOCKER` | `1` to enable the container snapshot | `0` |
| `CC_WATCH_INTERVAL` | Seconds between `watch` cycles | `300` |

An existing TechInventory database (`data/inventory.sqlite3`) opens unchanged: set `CC_DB` to its path.

## Commands

| Command | What it does |
|---|---|
| `serve` | Run the web interface and JSON API |
| `demo` | Load labeled sample assets and devices |
| `scan` | Queue devices from the neighbor table for review |
| `check` | Run service checks once |
| `containers` | Snapshot containers (needs `CC_DOCKER=1`) |
| `watch` | Run checks, snapshots and scans on an interval. A scan is recorded only when the device list changes. |

## Limitations

- IPv4 only for scanning. No active probing yet.
- The Windows `arp -a` parser was tested against sample text, not a live Windows machine.
- No login accounts or roles yet. The password is one shared login.
- Login is HTTP Basic over plain HTTP. Use HTTPS in front of it on untrusted networks.
- Confirmed links can be made but not yet undone from the interface.

## Contributing and security

[CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [CHANGELOG.md](CHANGELOG.md) · [RELEASING.md](RELEASING.md) · [docs/ROADMAP.md](docs/ROADMAP.md)

## License

MIT. See [LICENSE](LICENSE).

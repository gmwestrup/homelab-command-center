<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/logo-horizontal-dark.svg">
    <img src="brand/logo-horizontal.svg" alt="Homelab Command Center" width="520">
  </picture>
</p>

# Homelab Command Center

Know what you own. Know where it is. Know what is running.

One local app for your homelab. It keeps an asset register with lifecycle and warranty dates, reviews devices seen on your network before anything is linked to an asset, and shows whether your services and containers are up.

**Status: 0.1.0.** Needs Python 3.10 or later and no other packages. Runs on Windows and Linux, and in Docker. See [docs/ROADMAP.md](docs/ROADMAP.md) for what comes next.

## What it does

- **Asset register.** Add, edit, search and filter technology assets. Track category, status, location, owner, serial, purchase date and warranty end. Asset IDs stay stable across edits.
- **CSV exchange.** Import and export assets. Rows with malformed dates or unknown categories are reported, not silently dropped. Existing IDs are skipped, never overwritten.
- **Device review.** Devices come from a router or DHCP CSV, or from an ARP scan of ranges you list. They wait in a review queue. You link each one to an existing asset or create a new asset from it. Scans never create assets by themselves, and an IP address is never used as an identity.
- **Status.** Checks HTTP(S) URLs and TCP ports you list, and optionally lists Docker containers (read-only, off by default).

## Windows

```powershell
python -m command_center demo                  # sample data, clearly labeled
python -m command_center serve                 # http://127.0.0.1:8080
python -m command_center scan --networks 192.168.1.0/24 --network home
python tests\test_smoke.py
```

The scan reads `arp -a`, which lists only devices your PC has talked to recently.

## Docker

```bash
echo "CC_PASSWORD=choose-a-long-password" > .env
# Edit compose.yaml: set CC_SERVICES and CC_SCAN_NETWORKS to your own values.
docker compose up -d --build
```

The web interface is published on `127.0.0.1:8080` and needs the password. The `collector` service uses host networking so its ARP table shows your real LAN.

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

[CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [CHANGELOG.md](CHANGELOG.md) · [docs/ROADMAP.md](docs/ROADMAP.md)

## License

MIT. See [LICENSE](LICENSE).

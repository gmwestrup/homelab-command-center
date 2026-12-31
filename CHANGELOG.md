# Changelog

All notable changes to this project are documented here.

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-12-31

### Added
- Asset register with stable IDs, lifecycle status, warranty and purchase dates, and tags. Stored in the same schema as TechInventory, so existing TechInventory databases open unchanged.
- CSV import and export for assets, with row-level errors and duplicate-ID skipping.
- Device review queue for observations from router or DHCP CSVs and from ARP scans. Devices link to an asset only when a person chooses.
- Scans and imports never create assets, and IP addresses are never used as identity.
- Service checks for HTTP(S) URLs and TCP ports, with bounded history, and a status page.
- Read-only Docker container snapshot, off unless `CC_DOCKER=1`.
- Localhost-only by default. A password (HTTP Basic) is required before listening on a network address.
- Origin and Host checks on writes.
- `watch` command for periodic checks, snapshots and scans. Scans are recorded only when the device list changes.
- Demo data, clearly labeled as sample data.
- Standard-library web server. No third-party packages.
- Windows program (`HomelabCommandCenter-v0.1.0.exe`) that opens the app in your browser. It keeps its data in your local app data folder.
- Docker image for Intel/AMD and ARM, and a Compose file with separate web and collector services. All settings live in one `.env` file.
- Brand kit in `brand/`: icon, logos and social banner.
- Automatic releases and Docker image publishing. See [RELEASING.md](RELEASING.md).

### Known limitations
- IPv4 only for scanning. No active probing yet.
- The Windows `arp -a` parser was tested against sample text, not a live Windows machine.
- No accounts or roles. One shared login.
- Login uses HTTP Basic over plain HTTP. Use HTTPS in front of it on untrusted networks.
- The Windows program is not code-signed, so Windows may warn about it the first time.

[Unreleased]: https://github.com/gmwestrup/homelab-command-center/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/gmwestrup/homelab-command-center/releases/tag/v0.1.0

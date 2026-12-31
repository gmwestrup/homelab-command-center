# Changelog

## [Unreleased]

### Added
- Brand kit in `brand/`: icon, logos and social banner. The icon is now used in the app and as its browser tab icon.

### Changed
- Requires Python 3.10 or later. CI runs on 3.10 and 3.12.

### Fixed
- The status page now uses the full width instead of the narrow sidebar column.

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
- Docker image and a Compose file with separate web and collector services.

### Known limitations
- IPv4 only for scanning. No active probing yet.
- The Windows `arp -a` parser was tested against sample text, not a live Windows machine.
- No accounts or roles. One shared login.
- Login uses HTTP Basic over plain HTTP. Use HTTPS in front of it on untrusted networks.

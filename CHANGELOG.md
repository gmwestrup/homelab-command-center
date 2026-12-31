# Changelog

## [Unreleased]

## [0.1.0] - 2026-12-31

### Added
- Inventory from the neighbor table: `ip -4 neigh show` on Linux and `arp -a` on Windows, or a saved dump.
- Asset records with stable IDs (`HCC-…`), not tied to IP or MAC. IP and MAC history with first-seen and last-seen times.
- Identity matching by MAC first, then a unique hostname, then a weak IP-only match, all recorded as such.
- Confidence levels (discovered, inferred, confirmed) on every attribute. User-confirmed facts are never overwritten by a scan.
- Vendor lookup from a user-supplied OUI table, skipped for locally administered MACs.
- Scope limits: only listed IPv4 ranges, refused if broader than /16.
- Service checks for HTTP(S) URLs and TCP ports, with a bounded history.
- Read-only Docker container snapshot, off unless `CC_DOCKER=1`.
- Web interface and JSON API. Read-only, except for confirming a fixed set of attributes and starting checks or snapshots.
- Password login (HTTP Basic) for everything except `/api/health`. The server refuses to start on a network address without `CC_PASSWORD`.
- `watch` command for periodic checks, snapshots and scans.
- Demo data, clearly marked as sample data.
- Docker image and a Compose file with separate web and collector services.

### Known limitations
- IPv4 only. No active probing yet.
- The Windows `arp -a` parser was tested against sample text, not a live Windows machine.
- Login uses HTTP Basic over plain HTTP. Use HTTPS in front of it on untrusted networks.
- The container snapshot requires Docker daemon access.

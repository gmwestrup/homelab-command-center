# Roadmap

## 0.1.0 (this release)
- Asset register with lifecycle and warranty fields, and CSV exchange
- Device review queue from router, DHCP and ARP scan observations
- Service checks and a status page
- Read-only Docker container snapshot (opt-in)
- Localhost by default, password required for network access

## 0.2.0
- Undo a link, and reassign a device to a different asset, with history
- Merge assets when a device changes its MAC address
- Warranty and lifecycle reminders
- Alerts when a service goes down (ntfy or email webhook)

## 0.3.0
- Network and IP address records, with VLAN and subnet locations
- QR labels for assets
- Media pipeline view: track a download from request to import (SABnzbd, Sonarr, Radarr, Audiobookshelf)

## Later
- Read-only adapters for routers and switches that offer a supported API, verified per model
- Accounts, roles and an audit log
- HTTPS support and a Docker edition for production use
- Backup and recovery status for Compose and configuration files
- Topology map from confirmed links

## Not planned
- Changing network or container settings from this tool
- A replacement for a dashboard launcher

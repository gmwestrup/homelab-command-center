# Roadmap

The vision comes from the HomeOps overall design document. The plan is staged so each release is usable on its own.

## 0.1.0 (this release)
- Device inventory from the neighbor table (Linux `ip neigh`, Windows `arp -a`, or a saved dump)
- Stable asset IDs, address history, and labeled facts (discovered, inferred, confirmed)
- Service checks for HTTP(S) URLs and TCP ports
- Read-only Docker container snapshot (opt-in)
- Password login (HTTP Basic) required for any non-loopback address
- Docker image and Windows run from source

## 0.2.0
- Merge assets when a device changes its MAC address
- Container start, stop and restart actions, with confirmation
- Import an existing Compose project and check it for port and volume conflicts
- Alert when a service goes down (ntfy or email webhook)

## 0.3.0
- Media pipeline view: track a download from request to import (SABnzbd, Sonarr, Radarr, Audiobookshelf)
- Cross-application checks, such as a finished download that never imported

## Later
- Backup and recovery status, including Compose and config backups
- Certificate and domain expiry, Cloudflare tunnels
- Topology map from confirmed links
- Optional automation rules with a dry-run preview
- Windows executable and NAS packages

## Not planned
- A replacement for Portainer or a dashboard launcher
- Storing credentials in plain text in the database

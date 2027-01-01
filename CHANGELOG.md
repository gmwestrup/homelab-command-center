# Changelog

All notable changes to this project are documented here.

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.2.0] - 2027-01-01

### Added
- **How to move it** on the Drives page: the exact commands and stack changes to move an app from a spinning drive to an SSD. Command Center only shows them and never moves anything itself.
- How many apps have their settings on SSDs, and which old copies are left after moving.
- Whether each volume survives a failed drive.

### Fixed
- A volume with a single drive was shown as RAID 1, because some NAS boxes call it that. It now says that there is no second copy.

## [1.1.0] - 2027-01-01

### Added
- Drives page: every drive of each NAS, whether it is an SSD, which volume or cache it belongs to, how busy it is, and how fast it answers.
- Where your apps keep their files: on SSDs or on spinning drives, with advice when moving settings and temporary files would help.
- A notice on the Home page when one drive answers much slower than the others in its volume for half an hour.
- **Restore backup** in the asset inventory, for example to move to a new NAS. What was there before is kept.

## [1.0.0] - 2027-01-01

### Added
- Trends page: processor, memory and temperature of each NAS over a day, a week, a month or a year.
- When each disk will be full at the pace of the last 30 days. The Home page warns when that is less than six weeks away.
- The last 7 days on the Trends page: outages, disks, downloads, new devices, and what ends soon. Set `CC_WEEKLY_SUMMARY` to get it as a message every week.
- Certificates: the Status page shows when the certificate of each https service ends, with a reminder before it does.
- Labels with a QR code for your assets, for Avery 5160 and 5163 sheets and for label printers. Scanning one opens the record.
- Screenshots in the README.

## [0.9.1] - 2027-01-01

### Fixed
- A test of **Working hardest** failed on GitHub, where programs outside of containers are visible. That stopped the release of 0.9.0. The app itself is unchanged.

## [0.9.0] - 2026-12-31

### Added
- **Working hardest** on the Home and Status pages: which containers use the most processor, memory and disk on each NAS. With `pid: host` in the stack it also names programs outside of containers.
- A notice on the Home page when a NAS has been busy for 15 minutes, with what does most of the work, and when a RAID check is running.
- A clock, and weather from your own Tempest station. The current weather comes straight from the hub on your network. A token adds the forecast.
- Photo slideshow from Immich, all photos or one album, with photo and video counts.
- Indexer status from Prowlarr.

### Changed
- Docker's health check of Command Center runs every 2 minutes, not every 30 seconds, to keep the NAS quieter.
- The Home page measures this machine every minute while it is open.

## [0.8.1] - 2026-12-31

### Added
- The Home page shows processor and memory use of each NAS as bars, next to its fullest disk.

### Changed
- While the Home page is open, the numbers of the machine Command Center runs on are measured again every 30 seconds.

## [0.8.0] - 2026-12-31

### Added
- The app buttons on the Home page show each app's own icon. You can also choose a picture yourself.
- Your own order and groups for the apps: choose **Edit**, then drag an app, or choose it to set its group.
- Calendar page with release dates of movies, shows and music, from Radarr, Sonarr and Lidarr. The Home page shows the next 7 days.
- **Playing now** on the Home page shows who is watching what in Plex.

### Changed
- The Plex button opens Plex's own page, not its address without `/web`.

### Fixed
- Two tests for outages failed now and then on a slow machine, which stopped the release of 0.7.0.

## [0.7.0] - 2026-12-31

### Added
- Home page: everything that needs attention on one screen, with your NAS boxes, downloads and the latest outages. **Hide for a week** puts away something you already know about.
- Apps on the Home page: a button for each service and connected media app, with a dot that shows whether it is up. **Edit** hides the ones you do not want.
- History of each service and watched device: when it dropped out, for how long, and its uptime over 1, 7 and 30 days.

### Changed
- The asset inventory moved to `/inventory`. Old links still work.
- A mistake in `CC_SCAN_NETWORKS` no longer stops the collector. Scanning is switched off, and the Home page says why.

### Security
- Public address ranges are refused, so a typing mistake such as `92.168.1.0/24` can no longer send packets to other people's addresses.

## [0.6.0] - 2026-12-31

### Added
- Network page: a map of every address that shows who uses it, what is free, conflicts, and devices that moved. One click writes the current address on the asset.
- An alert when a device joins the network that was never seen before.
- `CC_SCAN_SWEEP=1` asks every address in your ranges, so that quiet devices are found too.
- Daily backups of Command Center, with the last 14 kept, and a **Download backup** button.

### Changed
- **Last seen** under Device observations is now updated by every scan.

### Fixed
- Every time a device came or went, the whole device list was stored again. Only changes are stored now, so the database stays small.

## [0.5.0] - 2026-12-31

### Added
- Downloads page: follows movies, shows, music and books from request to library, and shows what is stuck and why. Works with Seerr, Radarr, Sonarr, Lidarr, SABnzbd, Plex, Audiobookshelf, Calibre and Calibre-Web. Each one is optional.
- Alerts when a download is stuck, when a drive that downloads go to runs low, or when a media folder cannot be reached. Set the limit with `CC_DOWNLOAD_FREE_GB`.
- A reminder 30 days before a warranty ends.
- App addresses are found from the container list, so most apps only need a key.

### Fixed
- The menu kept Asset inventory highlighted after choosing Device observations, Lifecycle overview or Import / export.

## [0.4.0] - 2026-12-31

### Added
- Watch cameras, switches and other assets. The Status page shows which are online, and you get an alert when one goes offline. It works for devices that ignore ping, and notices when another device has taken over an address.
- **Watch … shown** in the asset inventory watches everything in the current filter at once.
- Containers of other NAS boxes, with links, **Watch** buttons and crash alerts. Set `CC_DOCKER=1` in `compose.agent.yaml`.
- `CC_SOURCE_IP` for a NAS with two network ports whose reports time out. The log now suggests it.

### Changed
- More than three new problems at once arrive as one alert.

## [0.3.1] - 2026-12-31

### Fixed
- On Windows, a refused request could end as a dropped connection instead of a clear message. A NAS with the wrong token now always sees why it was refused.

## [0.3.0] - 2026-12-31

### Added
- NAS health on the Status page: processor, memory, temperatures, uptime, disk space for each volume, and RAID state.
- Other NAS boxes and Linux machines can report their health with `compose.agent.yaml` and `CC_AGENT_TOKEN`.
- Alerts when a disk is almost full, a RAID loses a drive, or a NAS stops reporting.
- **Link by MAC address** links all waiting devices whose MAC address is written on an asset.

### Fixed
- A password with accented letters did not work.

## [0.2.0] - 2026-12-31

### Added
- New Status page: summary at the top, colored states, recent results and 24-hour uptime for each service.
- Add and remove services on the Status page. Services from `CC_SERVICES` still work and are marked "From settings".
- **Watch** button for each container with a published port, and one button to watch them all.
- Links that open a container's web page, a search box, and stopped containers in their own list.
- **Check now** button.
- Help page, linked from the menu on every page. It is part of the app and works without internet.
- Alerts through ntfy, Discord or a webhook when a service fails twice in a row, a running container crashes, or a container becomes unhealthy, and again when it recovers. Set `CC_ALERT_URL`.
- Unlink a device from an asset and link it to another. The history shows each change.
- Delete an asset. Its devices go back to the review queue.
- The Windows program now runs the service checks itself while it is open.

### Changed
- Times are shown in your own time zone instead of UTC.
- Long image names and port lists no longer push the table off the screen.
- Services are checked at the same time instead of one after another.
- Self-signed certificates no longer make a service look down.

### Fixed
- The menu was missing on phones.
- A service that answers with something other than HTTP could stop the collector.
- Services removed from `CC_SERVICES` stayed on the Status page.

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

[Unreleased]: https://github.com/gmwestrup/homelab-command-center/compare/v1.2.0...HEAD
[1.2.0]: https://github.com/gmwestrup/homelab-command-center/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/gmwestrup/homelab-command-center/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/gmwestrup/homelab-command-center/compare/v0.9.1...v1.0.0
[0.9.1]: https://github.com/gmwestrup/homelab-command-center/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/gmwestrup/homelab-command-center/compare/v0.8.1...v0.9.0
[0.8.1]: https://github.com/gmwestrup/homelab-command-center/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/gmwestrup/homelab-command-center/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/gmwestrup/homelab-command-center/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/gmwestrup/homelab-command-center/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/gmwestrup/homelab-command-center/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/gmwestrup/homelab-command-center/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/gmwestrup/homelab-command-center/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/gmwestrup/homelab-command-center/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/gmwestrup/homelab-command-center/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/gmwestrup/homelab-command-center/releases/tag/v0.1.0

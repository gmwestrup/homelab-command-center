# Roadmap

## 0.1.0
- Asset register with lifecycle and warranty fields, and CSV exchange
- Device review queue from router, DHCP and ARP scan observations
- Service checks and a status page
- Read-only Docker container snapshot (opt-in)
- Localhost by default, password required for network access

## 0.2.0
- Undo a link and link the device to a different asset, with history
- Delete assets
- Add services on the Status page, or watch a container with a click
- Recent results and uptime for each service
- Alerts when a service or container goes down

## 0.3.0
- NAS health for this machine and others: processor, memory, temperatures, disk space, RAID
- Link devices to assets by MAC address in one step

## 0.4.0
- Watch cameras, switches and other devices, with alerts
- Containers on other machines
- Many problems at once arrive as one alert

## 0.5.0
- Downloads page that follows media from request to library
- Alerts for stuck downloads and low space, and warranty reminders

## 0.6.0
- Network map with free addresses, conflicts and moved devices
- Alerts when a new device joins
- Daily backups, and a button to download one

## 0.7.0
- Home page with everything that needs attention, and buttons for your apps
- History of when each service and device dropped out
- Public address ranges are refused

## 0.8.0
- App icons, and your own order and groups
- Calendar of movie, show and music releases
- What is playing in Plex

## 0.8.1
- Processor and memory bars for each NAS on the Home page

## 0.9.1
- What is keeping a NAS busy
- Weather from a Tempest station, and a clock
- Photo slideshow from Immich, and indexer status from Prowlarr

## 1.0.0
- Trends over time, and when a disk will be full
- Labels with a QR code
- Certificates that end soon
- Weekly summary

## 1.1.0
- Drives: what each is used for, and whether one is slow
- Which apps keep their files on spinning drives
- Restore a backup from the page

## 1.2.0 (this release)
- The steps to move an app to an SSD
- Whether a volume survives a failed drive

## Later
- Read-only adapters for routers and switches that offer a supported API, verified per model
- Accounts, roles and an audit log
- HTTPS support and a Docker edition for production use
- Backup and recovery status for Compose and configuration files
- Topology map from confirmed links

## Not planned
- Changing network or container settings from this tool
- Widgets and page layouts like those of a full dashboard app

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

## 0.9.1 (this release)
- What is keeping a NAS busy
- Weather from a Tempest station, and a clock
- Photo slideshow from Immich, and indexer status from Prowlarr

## Later
- Graphs of processor, memory and disk over time, and when a disk will be full
- QR labels for assets
- Certificate expiry dates
- Read-only adapters for routers and switches that offer a supported API, verified per model
- Accounts, roles and an audit log
- HTTPS support and a Docker edition for production use
- Backup and recovery status for Compose and configuration files
- Topology map from confirmed links

## Not planned
- Changing network or container settings from this tool
- Widgets and page layouts like those of a full dashboard app

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/logo-horizontal-dark.svg">
    <img src="brand/logo-horizontal.svg" alt="Homelab Command Center" width="520">
  </picture>
</p>

# Homelab Command Center

![Version](https://img.shields.io/badge/version-1.2.0-47264F) ![Python](https://img.shields.io/badge/python-3.10%2B-3776AB) ![License](https://img.shields.io/badge/license-MIT-2F9E63) ![Status](https://img.shields.io/badge/status-early%20release-E2A23B)

Know what you own. Know where it is. Know what is running.

One local app for your homelab. It keeps an asset register with lifecycle and warranty dates, reviews devices seen on your network before anything is linked to an asset, and shows whether your services and containers are up.

**Early release.** Needs Python 3.10 or later and no other packages. Runs on Windows and Linux, and in Docker. See [docs/ROADMAP.md](docs/ROADMAP.md) for what comes next.

## What it does

- **Home page.** What needs attention, buttons for your apps with their own icons, in your own order and groups, what is playing in Plex, the weather from your Tempest station, photos from Immich, NAS space, downloads and recent outages on one screen.
- **Asset register.** Add, edit, search and filter technology assets. Track category, status, location, owner, serial, purchase date and warranty end. Asset IDs stay stable across edits.
- **CSV exchange.** Import and export assets. Rows with malformed dates or unknown categories are reported, not silently dropped. Existing IDs are skipped, never overwritten.
- **Device review.** Devices come from a router or DHCP CSV, or from an ARP scan of ranges you list. They wait in a review queue. You link each one to an existing asset or create a new asset from it. Scans never create assets by themselves, and an IP address is never used as an identity.
- **Status.** Checks web addresses and ports, with recent results and 24-hour uptime. Add services on the page or in the settings. Lists Docker containers with links to open them (read-only, off by default), and watches one with a click.
- **Network map.** Shows every address: who uses it, what is free, conflicts, and devices that moved. Tells you when a device you have never seen joins.
- **Device watching.** Shows whether cameras, switches and other equipment are online, even when they ignore ping, and notices when another device has taken over an address.
- **History.** When each service or device dropped out, for how long, and its uptime over 1, 7 and 30 days.
- **Calendar.** Release dates of the movies, shows and music you follow, from Radarr, Sonarr and Lidarr.
- **Downloads.** Follows movies, shows, music and books from request to library, and shows what is stuck and why.
- **NAS health.** Processor, memory, temperatures, disk space and RAID state for this machine and any other NAS or Linux box.
- **What is keeping it busy.** Which containers work hardest on each NAS, and a notice when one stays busy.
- **Drives.** What each drive is used for, whether one lags behind, and which apps keep their files on slow drives.
- **Trends.** How busy and how full each NAS was over time, and when a disk will be full.
- **Labels.** Print QR codes for your equipment. Scan one to open its record.
- **Certificates.** When the certificate of each https service ends.
- **Alerts.** Tells you through ntfy, Discord or a webhook when a service or container goes down, and when it recovers.

## How it works

![The Home page: weather, what needs attention, and buttons for your apps.](assets/screenshots/home.png)

| | |
|---|---|
| ![The Trends page, with graphs for each NAS and when its disks will be full.](assets/screenshots/trends.png) | ![The Status page, with NAS health and watched devices.](assets/screenshots/status.png) |
| ![The release calendar.](assets/screenshots/calendar.png) | ![Printing labels with QR codes.](assets/screenshots/labels.png) |

![The Drives page, with the volumes, drives and folders of a NAS.](assets/screenshots/drives.png)

The screenshots show invented data.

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

## Help

Choose **Help** in the menu for a guide to every page, the settings, and common problems.

## NAS health

The machine Command Center runs on is shown automatically. To see all of its volumes, uncomment `- /:/host:ro` in the collector. It is read-only, and only the size and free space of each volume are read.

To add another NAS, set `CC_AGENT_TOKEN` (16 or more random characters) on Command Center, then run [compose.agent.yaml](compose.agent.yaml) on the other machine with the same token. To list its containers too, set `CC_DOCKER=1` there and uncomment the socket line.

If that machine has two network ports and the log says `timed out`, set `CC_SOURCE_IP` to its other address. Joining the two ports (link aggregation or bonding) is the better long-term fix.

## Network map and new devices

The **Network** page draws the ranges in `CC_SCAN_NETWORKS`. By default a scan only reads which devices this machine talked to recently. Set `CC_SCAN_SWEEP=1` to ask every address in those ranges first, with one empty packet each, so that quiet devices show up too. It covers up to 1,024 addresses. Only use it on networks you own.

After the first scan, you get an alert when a device joins that was never seen before. `CC_NEW_DEVICE_ALERTS=0` turns that off.

## Backups

Command Center copies its own database once a day to a `backups` folder next to it, checks the copy, and keeps the last 14. **Download backup** in the asset inventory gives you a copy right away. Keep one on another machine, because the daily copies are on the same disk.

To restore one: stop the program or stack, rename `command-center.db`, delete `command-center.db-wal` and `command-center.db-shm` if they exist, put the backup in its place under the name `command-center.db`, and start again.

## Watching devices

In the asset inventory, choose **Watch** next to an asset, or filter the list and choose **Watch … shown**. The collector must be on the same network as the devices, with host networking, as in `compose.yaml`. Devices on other networks are checked by connecting to common ports instead.

## Downloads

Each app is optional. Set its key on the collector and it appears on the **Downloads** page.

| App | Setting | Where to find it |
|---|---|---|
| Seerr | `CC_SEERR_KEY` | Settings > General > API Key |
| Radarr, Sonarr, Lidarr | `CC_RADARR_KEY`, `CC_SONARR_KEY`, `CC_LIDARR_KEY` | Settings > General > API Key |
| SABnzbd | `CC_SABNZBD_KEY` | Config > General > API Key (not the NZB Key) |
| Audiobookshelf | `CC_AUDIOBOOKSHELF_KEY` | Settings > API Keys |
| Calibre | `CC_CALIBRE_LOGIN` | `username:password` of its Content server (Preferences > Sharing over the net) |
| Calibre-Web, also Automated | `CC_CWA_LOGIN` | `username:password` you sign in with |
| Prowlarr | `CC_PROWLARR_KEY` | Settings > General > API Key. Shows the indexers on the Home page. |
| Immich | `CC_IMMICH_KEY` | Account Settings > API Keys. See below for its permissions. |
| Plex | `CC_PLEX_KEY` | A Plex token. Plex's support site explains how to find it. |

Addresses are found from the container list when `CC_DOCKER=1`, or the app's usual port on this machine is tried. For an app on another machine, or one that lives under a path, set its address: `CC_PLEX_URL=http://192.168.x.20:32400` or `CC_RADARR_URL=http://127.0.0.1:7878/radarr`. Every app has such a `_URL` setting.

The same keys fill the **Calendar** page and **Playing now** on the Home page. Nothing else has to be set.

Command Center only reads. It never starts, retries, deletes or approves anything.

## Trends and certificates

The **Trends** page fills by itself. The first graphs appear after a few minutes, and the forecast for your disks after 7 days. Numbers are kept for 13 months.

To follow the certificate of a website, add it on the **Status** page as a service with its https address. You are reminded 14 days before it ends. Certificates that a device made for itself are listed, but give no reminder.

For a weekly summary as a message, set up alerts and set `CC_WEEKLY_SUMMARY` to a day such as `sunday`. It is sent after 9 in the morning, in the time zone of `TZ`.

## Drives

The **Drives** page needs no settings of its own. To list where your apps keep their files, the collector or agent needs `CC_DOCKER=1`, the Docker socket, and the NAS mounted at `/host`.

For an app on a spinning drive, **How to move it** shows the commands to copy its folder to an SSD, and the lines to change in its stack. You run them yourself. The page also shows how many apps are done.

Command Center does not read S.M.A.R.T. values, because that takes full control over the drives. Check the health of your drives in the settings of your NAS too.

## Move to a new machine

In the asset inventory, choose **Download backup** on the old machine. Install Command Center on the new one, then choose **Restore backup** there. Copy the settings of your stack by hand, because keys and passwords are not in a backup.

## Labels

In the asset inventory, choose **Print labels**. Open Command Center with the address of your NAS first, not `localhost`, because that address goes into the code. In the print window, set the scale to 100% and the margins to none. If the address of your NAS ever changes, the codes have to be printed again.

## Photos

With `CC_IMMICH_KEY`, the Home page shows a slideshow of 24 random photos that changes every hour. Archived, hidden and locked photos are never used. Set `CC_IMMICH_ALBUM` to the name of an album to show only that one. This is the better choice when other people can see the screen.

The key needs the permissions `asset.read`, `asset.view` and `asset.statistics`, and `album.read` for an album. An administrator's key with `server.statistics` counts the photos of everyone.

## Weather

Set `CC_TEMPEST=1` to show the weather from a Tempest station. Its hub announces every reading on the network, so this needs no account. The collector must be on the same network, with host networking, and a firewall must let UDP port 50222 in.

For the forecast, create a token at tempestwx.com under Settings > Data Authorizations, and set `CC_TEMPEST_TOKEN`. It uses your first station, or the one with the number in `CC_TEMPEST_STATION`.

## What is keeping a NAS busy

With `CC_DOCKER=1` and access to the Docker socket, the **Home** and **Status** pages list the containers that work hardest. To also name programs outside of containers, such as a VPN or an indexing job of the NAS, add `pid: host` to the collector or agent. It can then see the names of all programs on that machine.

## Alerts

The easiest way is [ntfy](https://ntfy.sh), a free phone app that needs no account:

1. Install the ntfy app and subscribe to a long topic name that nobody could guess.
2. Set `CC_ALERT_URL` to `https://ntfy.sh/` followed by that name, and restart.
3. Open **Status** and choose **Send test alert**.

You get one message when a service or watched device fails two checks in a row, one when a running container crashes or becomes unhealthy, and one when it recovers. You also hear when a disk passes `CC_DISK_ALERT_PERCENT`, a RAID loses a drive or a NAS stops reporting, when a download is stuck, and 30 days before a warranty ends. A container you stop cleanly (exit code 0) stays quiet. More than three new problems at once arrive as one message. Alerts contain service names and errors, and anyone who knows the topic name can read them.

## Configuration

| Variable | Purpose | Default |
|---|---|---|
| `CC_DB` | SQLite database path | `data/command-center.db` |
| `CC_HOST`, `CC_PORT` | Listen address and port for `serve` | `127.0.0.1`, `8080` |
| `CC_PASSWORD` | Required before listening on a network address. Enables login. | not set |
| `CC_USERNAME` | Login user name | `admin` |
| `CC_SERVICES` | `Name=URL` or `Name=host:port`, comma-separated | not set |
| `CC_SCAN_NETWORKS` | Your own private IPv4 ranges to scan. Public ranges are refused. | not set |
| `CC_SCAN_SWEEP` | `1` asks every address in those ranges, to find quiet devices | `0` |
| `CC_NEW_DEVICE_ALERTS` | `0` turns off alerts for devices never seen before | `1` |
| `CC_BACKUP_KEEP` | Daily backups to keep. `0` turns them off. | `14` |
| `CC_BACKUP_DIR` | Another folder for the backups | `backups` next to the database |
| `CC_NETWORK_LABEL` | Label for the scanned network | `lan` |
| `CC_OUI_FILE` | Your own `PREFIX,Vendor` CSV, shown as a vendor suggestion | not set |
| `CC_DATA_DIR`, `CC_BIND`, `CC_WEB_PORT` | Compose only: data folder, and the address and port the page is published on | `./data`, `127.0.0.1`, `8080` |
| `PUID`, `PGID` | Docker only: the user that owns the data folder | `1000`, `1000` |
| `CC_DOCKER` | `1` to enable the container snapshot | `0` |
| `CC_ALERT_URL` | Where to send alerts: an ntfy topic, a Discord webhook or another webhook | not set |
| `CC_ALERT_TOKEN` | Optional bearer token for the alert address | not set |
| `CC_ALERT_FORMAT` | `ntfy`, `discord` or `json`. Only needed when it is not recognized. | automatic |
| `CC_DISK_ALERT_PERCENT` | How full a disk may get before an alert | `95` |
| `CC_DOWNLOAD_FREE_GB` | Alert when a download or media drive has less free space than this | `50` |
| `CC_WEEKLY_SUMMARY` | Day for a weekly summary, such as `sunday`. Needs `CC_ALERT_URL`. | off |
| `TZ` | Your time zone, such as `America/New_York` | UTC |
| `CC_IMMICH_ALBUM` | Show only photos from this album | all photos |
| `CC_TEMPEST` | `1` shows the weather from a Tempest station on your network | `0` |
| `CC_TEMPEST_TOKEN` | Adds the forecast | not set |
| `CC_TEMPEST_STATION`, `CC_TEMPEST_SERIAL` | Which station, when you have more than one: its number for the forecast, and its serial number (`ST-…`) for the readings | the first |
| `CC_HOST_NAME` | Name shown for this machine | its host name |
| `CC_AGENT_TOKEN` | Lets other machines report their health here. At least 16 characters. | not set |
| `CC_SERVER_URL` | On another machine: the address of Command Center | not set |
| `CC_SOURCE_IP` | On another machine with two network ports: the address to report from | automatic |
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
| `agent` | Report the health of this machine to Command Center on another one |
| `watch` | Run checks, snapshots, scans and alerts on an interval. `serve --collect` does this together with the web page. |

## Limitations

- An outage shorter than two checks in a row is not recorded. With the default interval, that is about five minutes.
- IPv4 only for scanning.
- The Windows `arp -a` parser was tested against sample text, not a live Windows machine.
- No login accounts or roles yet. The password is one shared login.
- Login is HTTP Basic over plain HTTP. Use HTTPS in front of it on untrusted networks.

## Contributing and security

[CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [CHANGELOG.md](CHANGELOG.md) · [RELEASING.md](RELEASING.md) · [docs/ROADMAP.md](docs/ROADMAP.md)

## License

MIT. See [LICENSE](LICENSE).

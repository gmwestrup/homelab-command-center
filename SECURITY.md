# Security

## What this tool changes
- It writes only to its own SQLite database (`CC_DB`). That covers assets, observation imports, confirmed links, service check history and container snapshots.
- It reads the neighbor table of the machine it runs on, a CSV you upload, and optionally `docker ps`.
- It connects only to the service addresses you list in `CC_SERVICES` or add on the Status page, and to `CC_ALERT_URL` when you set it. Anyone who can sign in can add an address to check.
- Service checks accept self-signed certificates. They send no passwords, and only look at whether the service answers.
- It looks for watched devices at the addresses you recorded: one empty packet each, then a connection attempt to a few common ports if there is no answer. Nothing is sent over the connection.
- With `CC_SCAN_SWEEP=1`, it sends one empty packet to every address in `CC_SCAN_NETWORKS`, every few minutes. Without it, a scan sends nothing.
- It reads from the media apps you give it a key for, and sends them nothing but questions. Redirects are not followed, so a key cannot be passed on to another address.
- It opens the page of each service to find its icon. It sends no password or key with that, and asks only the same machine, never another one or the internet.
- With `CC_TEMPEST=1`, it listens on UDP port 50222. Anything on your network can send there, so a wrong reading is possible, but only numbers within a sensible range are kept. With `CC_TEMPEST_TOKEN`, it asks swd.weatherflow.com for a forecast every 15 minutes.
- It connects to each https service twice a day to read until when its certificate is valid. Nothing else is sent.
- It asks Docker for the processor, memory and disk use of each container, and for the folders it uses. Only reading requests are sent.
- It never changes a device, a network setting or a container.

## Risks and how to reduce them
- **Network exposure.** Keep the server on `127.0.0.1` when you can. It refuses to listen on a network address without `CC_PASSWORD`. Without a password, it answers only requests addressed to localhost.
- **Login is not encryption.** HTTP Basic over plain HTTP sends the password readable on the network. Put an HTTPS reverse proxy in front of it, or keep it on a network you trust.
- **Cross-site writes.** Writes must come from the same origin when an Origin header is sent.
- **Docker socket.** Mounting `/var/run/docker.sock` gives the container control over the Docker daemon, which is effectively root on the host. A read-only mount does not change that, because the Docker API accepts write requests. Enable it only if you accept that. For less exposure, use a Docker socket proxy that allows only the read calls this tool needs.
- **Mounting `/` at `/host`.** This is optional and read-only. Command Center uses it only to find volumes and ask for their size. It runs as an ordinary user, but any file that every user may read could be read through it. To avoid that, mount one folder from each volume instead, for example `/volume1/some-folder:/host/volume1:ro`.
- **Agent token.** `CC_AGENT_TOKEN` allows only sending health reports. It cannot read or change anything else. It travels unencrypted over plain HTTP, like the password, so do not use the same text for both.
- **Keys of other apps.** `CC_RADARR_KEY` and the others usually allow full control of that app, even though Command Center only reads. They stay in the collector's settings. They are not stored in the database, shown on a page or printed in the log. Anyone who can see the settings of your containers can read them. Titles of what you download are stored in the database and appear in alerts. Who is watching what in Plex is shown on the Home page to anyone who can sign in, and only the latest answer is stored.
- **Restore.** Anyone who can sign in can replace everything with a backup file. The file is checked first, and a copy of what was there is kept in the `backups` folder.
- **Labels.** A QR code holds the address of Command Center on your network and the number of the asset. Opening it still takes your password.
- **Photos.** Small versions of 24 photos are kept in the `slides` folder next to the database, readable by anyone who can sign in or open that folder. They are replaced every hour, deleted when you remove the Immich key, and not part of the backups.
- **`pid: host`.** Optional. It lets the collector see the names of all programs on the machine, and it weakens the separation between that container and the machine.
- **Alerts.** Alerts contain service and container names. On a public service such as ntfy.sh, anyone who knows the topic name can read them, so choose a long random one or run your own.
- **Backups.** They hold everything in the database, including addresses and serial numbers, and are not encrypted. Anyone who can sign in can download one.
- **Data.** The database holds asset details, serial numbers and device addresses. Keep `data/` out of Git, and out of backups you share.
- **Scope.** Scan only ranges you own or administer. Public address ranges are refused.

## Reporting a vulnerability
Open a private security advisory on GitHub for this repository, or contact the maintainer directly. Do not post exploit details in a public issue.

## Supported versions
Only the latest 0.x release receives fixes.

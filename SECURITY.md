# Security

## What this tool changes
- It writes to its own SQLite database in `data/` (or `CC_DB`).
- It reads the neighbor table of the machine it runs on, and optionally `docker ps`.
- It makes HTTP and TCP connections only to the service addresses you list in `CC_SERVICES`.
- It never changes a device, network setting, or container.

## Risks and how to reduce them
- **Network exposure.** Keep the server on `127.0.0.1` when you can. It refuses to listen on a network address without `CC_PASSWORD`.
- **Login is not encryption.** HTTP Basic over plain HTTP sends the password in readable form on the network. Put an HTTPS reverse proxy in front of it, or keep it on a network you trust.
- **Docker socket.** Mounting `/var/run/docker.sock` gives the container control over the Docker daemon, which is effectively root on the host. A read-only mount does not change that, because the Docker API accepts write requests. Enable it only if you accept that. For less exposure, use a Docker socket proxy that allows only the read calls this tool needs.
- **Data.** The database holds device addresses and names. Keep `data/` out of Git and backups you share.
- **Scope.** Only scan ranges you own or administer.

## Reporting a vulnerability
Open a private security advisory on GitHub for this repository, or contact the maintainer directly. Do not post exploit details in a public issue. Include the version, a description of the impact, and steps to reproduce on a test setup.

## Supported versions
Only the latest 0.x release receives fixes.

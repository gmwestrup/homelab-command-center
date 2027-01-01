# Contributing

Keep changes small and tested.

## Invariants (a change must never break these)
- A scan or import never creates an asset. Only a person links an observed device to an asset.
- An IP address is never used as a permanent identity.
- A confirmed fact or link is never overwritten by a later import or scan. Only a person can undo a link.
- Media apps are only read, with GET requests. Their keys never reach the database, a page, an alert or the log.
- Health reports ask volumes for their size only. They never list or open files.
- Scans only read the neighbor table or a file, unless `CC_SCAN_SWEEP=1`. Nothing outside `CC_SCAN_NETWORKS` is contacted, except assets and services that a person chose to watch.
- Container code only reads (`docker ps`). It never starts, stops or changes a container.
- The server never listens on a network address without a password.
- Demo data is always labeled as sample data.
- The tool stays on the Python standard library, unless a change is discussed first.

## Before you open a pull request
```bash
python tests/test_smoke.py
```

## Do not send
- Real IP addresses, MAC addresses, hostnames, serial numbers, or screenshots from your own network. Use `192.0.2.0/24` and `02:00:00:00:00:xx`.
- Passwords, API keys, or the contents of `data/`.
- Changes that scan or contact hosts outside an explicit range.

## Bug reports
Include the version, your platform (Windows, Linux, Docker), the command you ran, and a sanitized error message.

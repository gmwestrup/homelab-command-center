# Contributing

Thanks for looking. Keep changes small and tested.

## Invariants (a change must never break these)
- Scans only read the neighbor table or a dump. They never send packets to hosts outside the listed ranges.
- A user-confirmed fact is never overwritten by a scan.
- The container feature only reads (`docker ps`). It never starts, stops, or changes a container.
- The server never listens on a network address without a password.
- Demo data is always labeled as sample data.

## Before you open a pull request
```bash
python -m pytest -q
```

## Do not send
- Real IP addresses, MAC addresses, hostnames, or screenshots from your own network. Use `192.0.2.0/24` and `02:00:00:00:00:xx`.
- Passwords, API keys, or the contents of `data/`.
- Changes that scan or contact hosts outside an explicit range.

## Bug reports
Include the version, your platform (Linux, Windows, Docker), the command you ran, and a sanitized error message.

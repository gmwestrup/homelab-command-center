"""Command-line interface: serve, demo, scan, check, containers and watch."""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from . import __version__, identity, register
from .app import AppConfig, create_server
from .containers import ContainerError, parse_docker_ps, read_docker_ps
from .db import Database, utcnow
from .discovery import DiscoveryError, filter_scope, parse_ip_neigh, parse_live_arp, parse_networks, read_live_arp
from .oui import load_oui_csv
from .services import check_service, parse_service_list

LOOPBACK = ("127.0.0.1", "localhost", "::1")
DEMO_NEIGH = """\
192.0.2.10 dev eth0 lladdr 02:00:00:00:00:10 REACHABLE
192.0.2.20 dev eth0 lladdr 02:00:00:00:00:20 STALE
192.0.2.30 dev eth0 lladdr 02:00:00:00:00:30 REACHABLE
192.0.2.40 dev eth0 lladdr 02:00:00:00:00:40 FAILED
"""


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _load_oui(path: str | None) -> dict[str, str]:
    return load_oui_csv(path) if path else {}


def _observations_csv(observations) -> str:
    """Turn scanned observations into the mac,ip CSV the review queue accepts.

    Multicast and broadcast entries are skipped, because the queue only accepts unicast MACs.
    """
    lines = ["mac,ip"]
    for obs in observations:
        if not obs.mac or not obs.ip:
            continue
        if int(obs.mac.split(":")[0], 16) & 1:
            continue
        lines.append(f"{obs.mac},{obs.ip}")
    return "\n".join(lines) + "\n"


def _scan_once(db: Database, network: str, networks, observations=None) -> tuple[int, str]:
    if observations is None:
        observations = parse_live_arp(read_live_arp())
    observations = filter_scope(observations, networks)
    text = _observations_csv(observations)
    result = identity.import_observations(db, {"network": network, "source": "ARP scan", "csv": text})
    return result["added"], text


def _serve(args: argparse.Namespace) -> int:
    password = os.environ.get("CC_PASSWORD") or None
    if args.host not in LOOPBACK and not password:
        print("error: refusing to listen on a network address without CC_PASSWORD. "
              "Set CC_PASSWORD, or use --host 127.0.0.1.", file=sys.stderr)
        return 2
    try:
        services = parse_service_list(os.environ.get("CC_SERVICES"))
    except ValueError as exc:
        print(f"error: CC_SERVICES: {exc}", file=sys.stderr)
        return 2
    db = Database(args.db)
    config = AppConfig(
        db=db,
        password=password,
        username=os.environ.get("CC_USERNAME", "admin"),
        services=services,
        docker_enabled=_env_flag("CC_DOCKER"),
        oui_table=_load_oui(os.environ.get("CC_OUI_FILE")),
    )
    try:
        server = create_server(config, args.host, args.port)
    except OSError as exc:
        print(f"error: could not use port {args.port} ({exc.strerror or exc}). "
              "Another program may be using it. Set CC_PORT to a different number.", file=sys.stderr)
        return 1
    print(f"Homelab Command Center {__version__} listening on http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def _demo(args: argparse.Namespace) -> int:
    db = Database(args.db)
    register.seed_demo(db)
    observations = parse_ip_neigh(DEMO_NEIGH, source="demo")
    text = "mac,ip\n" + "".join(f"{o.mac},{o.ip}\n" for o in observations)
    result = identity.import_observations(db, {"network": "demo lan", "source": "Other", "csv": text})
    print(f"Loaded sample assets and {result['added']} DEMO observations into {args.db}. "
          "This is sample data, not your network.")
    return 0


def _scan(args: argparse.Namespace) -> int:
    try:
        networks = parse_networks(args.networks)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not networks:
        print("error: no scan range given. Use --networks or CC_SCAN_NETWORKS.", file=sys.stderr)
        return 2
    try:
        observations = parse_live_arp(Path(args.arp_file).read_text(encoding="utf-8")) if args.arp_file else None
        added, _ = _scan_once(Database(args.db), args.network, networks, observations)
    except (OSError, DiscoveryError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Queued {added} in-scope observation(s) for review in {args.db}.")
    return 0


def _run_checks(db: Database, specs) -> int:
    failures = 0
    for spec in specs:
        row = check_service(spec, utcnow())
        db.record_service_check(row["name"], row["status"], row["detail"], row["checked_at"])
        print(f"{row['status']:5} {row['name']}: {row['detail']}")
        failures += row["status"] != "up"
    return 1 if failures else 0


def _check(args: argparse.Namespace) -> int:
    try:
        specs = parse_service_list(args.services)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not specs:
        print("error: no services given. Use --services or CC_SERVICES.", file=sys.stderr)
        return 2
    return _run_checks(Database(args.db), specs)


def _containers(args: argparse.Namespace) -> int:
    try:
        rows = parse_docker_ps(read_docker_ps())
    except ContainerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    Database(args.db).replace_containers(rows, utcnow())
    print(f"Recorded {len(rows)} container(s) in {args.db}.")
    return 0


def _watch(args: argparse.Namespace) -> int:
    """Run checks, container snapshots and scans on an interval until stopped.

    A scan is recorded only when the set of devices changes, so unchanged networks
    do not grow the history on every cycle.
    """
    try:
        specs = parse_service_list(args.services)
        networks = parse_networks(args.networks)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    db = Database(args.db)
    last_seen: frozenset | None = None
    print(f"Watching every {args.interval}s. Press Ctrl+C to stop.", flush=True)
    try:
        while True:
            if specs:
                _run_checks(db, specs)
            if args.docker:
                try:
                    db.replace_containers(parse_docker_ps(read_docker_ps()), utcnow())
                except ContainerError as exc:
                    print(f"containers: {exc}", file=sys.stderr)
            if networks:
                try:
                    observations = filter_scope(parse_live_arp(read_live_arp()), networks)
                    key = frozenset((o.mac, o.ip) for o in observations if o.mac and o.ip)
                    if key != last_seen:
                        _scan_once(db, args.network, networks, observations)
                        last_seen = key
                except (DiscoveryError, ValueError) as exc:
                    print(f"scan: {exc}", file=sys.stderr)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="command-center", description="Homelab Command Center: register, review, checks and status"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    default_db = os.environ.get("CC_DB", "data/command-center.db")
    default_networks = os.environ.get("CC_SCAN_NETWORKS", "")
    default_network = os.environ.get("CC_NETWORK_LABEL", "lan")
    default_services = os.environ.get("CC_SERVICES", "")

    serve = sub.add_parser("serve", help="run the web interface and JSON API")
    serve.add_argument("--host", default=os.environ.get("CC_HOST", "127.0.0.1"))
    serve.add_argument("--port", type=int, default=int(os.environ.get("CC_PORT", "8080")))
    serve.add_argument("--db", default=default_db)
    serve.set_defaults(func=_serve)

    demo = sub.add_parser("demo", help="load clearly labeled sample data")
    demo.add_argument("--db", default=default_db)
    demo.set_defaults(func=_demo)

    scan = sub.add_parser("scan", help="queue devices from the neighbor table for review")
    scan.add_argument("--networks", default=default_networks, help="comma-separated IPv4 ranges you are authorized to scan")
    scan.add_argument("--network", default=default_network, help="label for this network, for example home-lan")
    scan.add_argument("--arp-file", help="read a saved neighbor dump instead of the live table")
    scan.add_argument("--db", default=default_db)
    scan.set_defaults(func=_scan)

    check = sub.add_parser("check", help="run service checks once")
    check.add_argument("--services", default=default_services, help="Name=URL or Name=host:port list")
    check.add_argument("--db", default=default_db)
    check.set_defaults(func=_check)

    containers = sub.add_parser("containers", help="snapshot Docker containers (read-only, needs CC_DOCKER=1)")
    containers.add_argument("--db", default=default_db)
    containers.set_defaults(func=_containers)

    watch = sub.add_parser("watch", help="run checks, snapshots and scans on an interval")
    watch.add_argument("--interval", type=int, default=int(os.environ.get("CC_WATCH_INTERVAL", "300")))
    watch.add_argument("--services", default=default_services)
    watch.add_argument("--networks", default=default_networks)
    watch.add_argument("--network", default=default_network)
    watch.add_argument("--docker", action="store_true", default=_env_flag("CC_DOCKER"))
    watch.add_argument("--db", default=default_db)
    watch.set_defaults(func=_watch)

    args = parser.parse_args(argv)
    return args.func(args)

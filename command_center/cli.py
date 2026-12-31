"""Command-line interface: scan, check, containers, watch, serve, and demo."""

from __future__ import annotations

import argparse
import os
import sys
import time
from dataclasses import replace
from pathlib import Path

from .containers import ContainerError, parse_docker_ps, read_docker_ps
from .db import Database, utcnow
from .discovery import (
    DiscoveryError,
    filter_scope,
    parse_live_arp,
    parse_networks,
    read_live_arp,
)
from .identity import process_observations
from .oui import load_oui_csv
from .services import check_service, parse_service_list

LOOPBACK = ("127.0.0.1", "localhost", "::1")

DEMO_NEIGH = """\
192.0.2.10 dev eth0 lladdr 02:00:00:00:00:10 REACHABLE
192.0.2.20 dev eth0 lladdr 02:00:00:00:00:20 STALE
192.0.2.30 dev eth0 lladdr 02:00:00:00:00:30 REACHABLE
192.0.2.40 dev eth0 lladdr 02:00:00:00:00:40 FAILED
"""
DEMO_HOSTNAMES = {"192.0.2.10": "demo-nas", "192.0.2.20": "demo-camera", "192.0.2.30": "demo-plug"}


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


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
        if args.arp_file:
            text = Path(args.arp_file).read_text(encoding="utf-8")
            observations = parse_live_arp(text)
        else:
            observations = parse_live_arp(read_live_arp())
    except (OSError, DiscoveryError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    observations = filter_scope(observations, networks)
    oui = load_oui_csv(args.oui_file) if args.oui_file else {}
    db = Database(args.db)
    try:
        ids = process_observations(db, observations, oui_table=oui)
    finally:
        db.close()
    print(f"Recorded {len(ids)} in-scope observation(s) in {args.db}.")
    return 0


def _check(args: argparse.Namespace) -> int:
    try:
        specs = parse_service_list(args.services)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not specs:
        print("error: no services given. Use --services or CC_SERVICES.", file=sys.stderr)
        return 2
    db = Database(args.db)
    try:
        return _run_checks(db, specs)
    finally:
        db.close()


def _run_checks(db: Database, specs) -> int:
    failures = 0
    for spec in specs:
        row = check_service(spec, utcnow())
        db.record_service_check(row["name"], row["status"], row["detail"], row["checked_at"])
        print(f"{row['status']:5} {row['name']}: {row['detail']}")
        failures += row["status"] != "up"
    return 1 if failures else 0


def _containers(args: argparse.Namespace) -> int:
    try:
        rows = parse_docker_ps(read_docker_ps())
    except ContainerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    db = Database(args.db)
    try:
        db.replace_containers(rows, utcnow())
    finally:
        db.close()
    print(f"Recorded {len(rows)} container(s) in {args.db}.")
    return 0


def _watch(args: argparse.Namespace) -> int:
    """Run checks, container snapshots and scans on a fixed interval until stopped."""
    specs = parse_service_list(args.services)
    networks = parse_networks(args.networks)
    oui = load_oui_csv(args.oui_file) if args.oui_file else {}
    db = Database(args.db)
    print(f"Watching every {args.interval}s. Press Ctrl+C to stop.")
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
                    process_observations(db, observations, oui_table=oui)
                except DiscoveryError as exc:
                    print(f"scan: {exc}", file=sys.stderr)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return 0
    finally:
        db.close()


def _serve(args: argparse.Namespace) -> int:
    from waitress import serve

    from .app import create_app

    password = os.environ.get("CC_PASSWORD") or None
    if args.host not in LOOPBACK and not password:
        print(
            "error: refusing to listen on a network address without CC_PASSWORD. "
            "Set CC_PASSWORD, or use --host 127.0.0.1.",
            file=sys.stderr,
        )
        return 2
    try:
        services = parse_service_list(os.environ.get("CC_SERVICES"))
    except ValueError as exc:
        print(f"error: CC_SERVICES: {exc}", file=sys.stderr)
        return 2
    app = create_app(
        db_path=args.db,
        services=services,
        docker_enabled=_env_flag("CC_DOCKER"),
        password=password,
        username=os.environ.get("CC_USERNAME", "admin"),
    )
    print(f"Homelab Command Center listening on http://{args.host}:{args.port}")
    serve(app, host=args.host, port=args.port)
    return 0


def _demo(args: argparse.Namespace) -> int:
    observations = [
        replace(o, hostname=DEMO_HOSTNAMES.get(o.ip or ""), source="demo")
        for o in parse_live_arp_demo()
    ]
    db = Database(args.db)
    try:
        ids = process_observations(db, observations)
    finally:
        db.close()
    print(f"Loaded {len(ids)} DEMO observations (sample data, not your network) into {args.db}.")
    return 0


def parse_live_arp_demo():
    from .discovery import parse_ip_neigh

    return parse_ip_neigh(DEMO_NEIGH, source="demo")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="command-center", description="Homelab Command Center: inventory, checks and status"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    default_db = os.environ.get("CC_DB", "data/command-center.db")
    default_services = os.environ.get("CC_SERVICES", "")
    default_networks = os.environ.get("CC_SCAN_NETWORKS", "")
    default_oui = os.environ.get("CC_OUI_FILE")

    scan = sub.add_parser("scan", help="record devices from the neighbor table")
    scan.add_argument("--networks", default=default_networks,
                      help="comma-separated IPv4 ranges you are authorized to scan")
    scan.add_argument("--arp-file", help="read a saved neighbor dump instead of the live table")
    scan.add_argument("--oui-file", default=default_oui, help="CSV of MAC prefixes to vendor names")
    scan.add_argument("--db", default=default_db)
    scan.set_defaults(func=_scan)

    check = sub.add_parser("check", help="run service checks once")
    check.add_argument("--services", default=default_services, help="Name=URL or Name=host:port list")
    check.add_argument("--db", default=default_db)
    check.set_defaults(func=_check)

    containers = sub.add_parser("containers", help="snapshot Docker containers (read-only)")
    containers.add_argument("--db", default=default_db)
    containers.set_defaults(func=_containers)

    watch = sub.add_parser("watch", help="run checks, snapshots and scans on an interval")
    watch.add_argument("--interval", type=int, default=int(os.environ.get("CC_WATCH_INTERVAL", "300")))
    watch.add_argument("--services", default=default_services)
    watch.add_argument("--networks", default=default_networks)
    watch.add_argument("--oui-file", default=default_oui)
    watch.add_argument("--docker", action="store_true", default=_env_flag("CC_DOCKER"))
    watch.add_argument("--db", default=default_db)
    watch.set_defaults(func=_watch)

    serve = sub.add_parser("serve", help="run the web interface")
    serve.add_argument("--host", default=os.environ.get("CC_HOST", "127.0.0.1"))
    serve.add_argument("--port", type=int, default=int(os.environ.get("CC_PORT", "8080")))
    serve.add_argument("--db", default=default_db)
    serve.set_defaults(func=_serve)

    demo = sub.add_parser("demo", help="load clearly marked sample data")
    demo.add_argument("--db", default=default_db)
    demo.set_defaults(func=_demo)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

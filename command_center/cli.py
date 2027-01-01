"""Command-line interface: serve, demo, scan, check, containers and watch."""

from __future__ import annotations

import argparse
import os
import sys
import threading
from pathlib import Path

from . import __version__, identity, register
from .alerts import make_alerter
from .app import AppConfig, create_server
from .collector import Collector, queue_observations, run_checks
from .containers import ContainerError, parse_docker_ps, read_docker_ps
from .db import Database, utcnow
from .devices import valid_ips
from .discovery import DiscoveryError, filter_scope, parse_ip_neigh, parse_live_arp, parse_networks, read_live_arp
from .health import host_name, run_agent
from .media import load_apps
from .network import sweep_targets
from .summary import parse_weekday
from .weather import Weather
from .oui import load_oui_csv
from .services import parse_service_list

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


def _disk_limit() -> float:
    text = os.environ.get("CC_DISK_ALERT_PERCENT", "").strip().rstrip("%") or "95"
    if not text.isdigit() or not 50 <= int(text) <= 100:
        raise ValueError("CC_DISK_ALERT_PERCENT must be a number from 50 to 100")
    return float(text)


def _free_limit() -> float:
    text = os.environ.get("CC_DOWNLOAD_FREE_GB", "").strip() or "50"
    if not text.isdigit() or int(text) > 1_000_000:
        raise ValueError("CC_DOWNLOAD_FREE_GB must be a whole number of gigabytes")
    return int(text) * 1e9


def _sweep(networks) -> bool:
    if not _env_flag("CC_SCAN_SWEEP"):
        return False
    sweep_targets(networks)  # refuses ranges that are too large
    return True


def _backup_keep() -> int:
    text = os.environ.get("CC_BACKUP_KEEP", "").strip() or "14"
    if not text.isdigit() or int(text) > 1000:
        raise ValueError("CC_BACKUP_KEEP must be a number from 0 to 1000. 0 turns backups off.")
    return int(text)


def _agent_token() -> str:
    token = os.environ.get("CC_AGENT_TOKEN", "").strip()
    if token and len(token) < 16:
        raise ValueError("CC_AGENT_TOKEN must have at least 16 characters")
    return token


def _agent(args: argparse.Namespace) -> int:
    """Report this machine's health to a Command Center on another machine."""
    try:
        token = _agent_token()
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not token or not args.server.startswith(("http://", "https://")):
        print("error: set CC_AGENT_TOKEN, and CC_SERVER_URL to the address of Command Center, "
              "for example http://192.168.x.10:8080", file=sys.stderr)
        return 2
    source_ip = os.environ.get("CC_SOURCE_IP", "").strip()
    if source_ip and valid_ips(source_ip) != [source_ip]:
        print(f"error: CC_SOURCE_IP must be one of this machine's IP addresses, not {source_ip!r}", file=sys.stderr)
        return 2
    if not sys.platform.startswith("linux"):
        print("error: the agent runs on Linux only", file=sys.stderr)
        return 2
    try:
        run_agent(args.server, token, host_name(), max(30, args.interval), _env_flag("CC_DOCKER"), source_ip)
    except KeyboardInterrupt:
        pass
    return 0


def _weather(db: Database) -> Weather | None:
    token = os.environ.get("CC_TEMPEST_TOKEN", "").strip()
    station = os.environ.get("CC_TEMPEST_STATION", "").strip()
    if not token.isascii() or not token.isprintable():
        raise ValueError("CC_TEMPEST_TOKEN contains characters that do not belong in a token")
    if station and not station.isdigit():
        raise ValueError("CC_TEMPEST_STATION must be the number of the station")
    if not token and not _env_flag("CC_TEMPEST"):
        return None
    return Weather(db, token, station, os.environ.get("CC_TEMPEST_SERIAL", "").strip())


def _collector(db: Database, args: argparse.Namespace) -> Collector:
    """Build the collector from the settings. Raises ValueError for a bad setting."""
    db.sync_settings_services({s.name: s.target for s in parse_service_list(args.services)})
    networks, sweep, scan_problem = [], False, ""
    try:
        networks = parse_networks(args.networks)
        sweep = _sweep(networks)
    except ValueError as exc:
        # A slip in the range must not stop everything else from being watched.
        networks, sweep, scan_problem = [], False, f"CC_SCAN_NETWORKS: {exc}"
        print(f"scan: switched off. {scan_problem}", file=sys.stderr, flush=True)
    return Collector(
        db=db,
        interval=max(30, args.interval),
        networks=networks,
        network_label=args.network,
        docker=args.docker,
        alerter=make_alerter(os.environ.get("CC_ALERT_URL"), os.environ.get("CC_ALERT_TOKEN"),
                             os.environ.get("CC_ALERT_FORMAT")),
        disk_limit=_disk_limit(),
        apps=load_apps(os.environ),
        free_limit=_free_limit(),
        sweep=sweep,
        scan_problem=scan_problem,
        new_device_alerts=os.environ.get("CC_NEW_DEVICE_ALERTS", "").strip() != "0",
        oui_table=_load_oui(os.environ.get("CC_OUI_FILE")),
        backup_dir=Path(folder) if (folder := os.environ.get("CC_BACKUP_DIR", "").strip()) else None,
        backup_keep=_backup_keep(),
        weather=_weather(db),
        summary_day=parse_weekday(os.environ.get("CC_WEEKLY_SUMMARY")),
        photo_album=os.environ.get("CC_IMMICH_ALBUM", "").strip(),
    )


def _serve(args: argparse.Namespace) -> int:
    password = os.environ.get("CC_PASSWORD") or None
    if args.host not in LOOPBACK and not password:
        print("error: refusing to listen on a network address without CC_PASSWORD. "
              "Set CC_PASSWORD, or use --host 127.0.0.1.", file=sys.stderr)
        return 2
    db = Database(args.db)
    collector = None
    try:
        agent_token = _agent_token()
        if args.collect:
            collector = _collector(db, args)
        elif args.services:
            db.sync_settings_services({s.name: s.target for s in parse_service_list(args.services)})
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    config = AppConfig(
        db=db,
        password=password,
        username=os.environ.get("CC_USERNAME", "admin"),
        docker_enabled=_env_flag("CC_DOCKER"),
        agent_token=agent_token,
        oui_table=_load_oui(os.environ.get("CC_OUI_FILE")),
    )
    try:
        server = create_server(config, args.host, args.port)
    except OSError as exc:
        print(f"error: could not use port {args.port} ({exc.strerror or exc}). "
              "Another program may be using it. Set CC_PORT to a different number.", file=sys.stderr)
        return 1
    print(f"Homelab Command Center {__version__} listening on http://{args.host}:{args.port}", flush=True)
    stop = threading.Event()
    if collector:
        threading.Thread(target=collector.run, args=(stop,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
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
        text = Path(args.arp_file).read_text(encoding="utf-8") if args.arp_file else read_live_arp()
        added = queue_observations(Database(args.db), args.network, filter_scope(parse_live_arp(text), networks))
    except (OSError, DiscoveryError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Queued {added} in-scope observation(s) for review in {args.db}.")
    return 0


def _check(args: argparse.Namespace) -> int:
    db = Database(args.db)
    try:
        if args.services:
            db.sync_settings_services({s.name: s.target for s in parse_service_list(args.services)})
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    rows = run_checks(db)
    if not rows:
        print("error: no services to check. Use --services or CC_SERVICES, or add one on the Status page.",
              file=sys.stderr)
        return 2
    for row in rows:
        print(f"{row['status']:5} {row['name']}: {row['detail']}")
    return 1 if any(row["status"] == "down" for row in rows) else 0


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
    """Run checks, container snapshots, scans and alerts on an interval until stopped."""
    try:
        collector = _collector(Database(args.db), args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"Watching every {collector.interval}s. Press Ctrl+C to stop.", flush=True)
    try:
        collector.run()
    except KeyboardInterrupt:
        pass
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

    def add_collector_options(command: argparse.ArgumentParser) -> None:
        command.add_argument("--interval", type=int, default=int(os.environ.get("CC_WATCH_INTERVAL") or 300),
                             help="seconds between checks (at least 30)")
        command.add_argument("--services", default=default_services, help="Name=URL or Name=host:port list")
        command.add_argument("--networks", default=default_networks)
        command.add_argument("--network", default=default_network)
        command.add_argument("--docker", action="store_true", default=_env_flag("CC_DOCKER"))

    serve = sub.add_parser("serve", help="run the web interface and JSON API")
    serve.add_argument("--host", default=os.environ.get("CC_HOST", "127.0.0.1"))
    serve.add_argument("--port", type=int, default=int(os.environ.get("CC_PORT", "8080")))
    serve.add_argument("--db", default=default_db)
    serve.add_argument("--collect", action="store_true",
                       help="also run checks, snapshots, scans and alerts in this program")
    add_collector_options(serve)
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
    add_collector_options(watch)
    watch.add_argument("--db", default=default_db)
    watch.set_defaults(func=_watch)

    agent = sub.add_parser("agent", help="report this machine's health to Command Center on another machine")
    agent.add_argument("--server", default=os.environ.get("CC_SERVER_URL", ""), help="address of Command Center")
    agent.add_argument("--interval", type=int, default=int(os.environ.get("CC_WATCH_INTERVAL") or 300))
    agent.set_defaults(func=_agent)

    args = parser.parse_args(argv)
    return args.func(args)

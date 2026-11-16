"""Explicit setup and foreground service; importing this module starts nothing."""

import argparse
import json
import os
from pathlib import Path
import signal
import threading

from psycopg.conninfo import make_conninfo
from railway_engine.jobs import Jobs
from .config import RefreshConfig, RefreshPaused, load


def main(argv=None):
    parser = argparse.ArgumentParser(prog="refresh")
    commands = parser.add_subparsers(dest="command", required=True)
    configure = commands.add_parser("configure")
    configure.add_argument("--workspace", required=True, help="Installed workspace slug")
    configure.add_argument("--revision", default="1")
    configure.add_argument("--output", type=Path, required=True)
    for name in ("setup", "run", "health", "status", "pause", "resume"):
        command = commands.add_parser(name)
        command.add_argument("--config", default=os.environ.get("RAIL_REFRESH_CONFIG"), required=not os.environ.get("RAIL_REFRESH_CONFIG"))
    args = parser.parse_args(argv)
    try:
        variable = ("RAIL_MIGRATOR_DATABASE_URL" if args.command in ("configure", "setup")
                    else "RAIL_ADMIN_RO_DATABASE_URL" if args.command == "status" else "RAIL_JOB_DATABASE_URL")
        jobs = Jobs(make_conninfo(os.environ[variable], connect_timeout=3))
        if args.command == "configure":
            from railway_engine.acquisition.stats.service import source_specs
            with jobs.connection() as db:
                workspace = db.execute("SELECT id FROM app.workspace WHERE slug=%s", (args.workspace,)).fetchone()
            if not workspace:
                raise ValueError("Unknown workspace")
            source = next(s for s in source_specs() if s["source_key"] == "eurostat-statistics")
            config = RefreshConfig.from_dict(dict(schema_version="rail-refresh/1", workspace_id=str(workspace["id"]),
                source_id=source["source_id"], flow_key="stats_refresh",
                job_key=f'{workspace["id"]}:eurostat:{args.revision}', config_revision=args.revision,
                timezone="Europe/Brussels", local_times=["11:30", "23:30"], catch_up="latest", freshness_s=86400))
            with args.output.open("x") as output:
                output.write(json.dumps(config.body(), indent=2) + "\n")
            result = {"config": str(args.output), "timer_started": False}
        else:
            config = load(args.config)
            if args.command == "setup":
                from .setup import install
                result = {"job_id": str(install(jobs, config)), "timer_started": False}
            elif args.command == "run":
                from .timer import Timer
                stop = threading.Event()
                for sig in (signal.SIGTERM, signal.SIGINT):
                    signal.signal(sig, lambda *_: stop.set())
                Timer(jobs, config, config_path=args.config).run(stop)
                return 0
            elif args.command in ("pause", "resume"):
                from .timer import set_pause
                set_pause(jobs, config, "operator" if args.command == "pause" else None)
                result = {"state": "paused" if args.command == "pause" else "resumed"}
            elif args.command == "health":
                from .status import health
                result = health(jobs, config)
                print(json.dumps(result, default=str))
                return 0 if result["status"] == "ready" else 1
            else:
                from .status import status
                result = status(jobs, config)
        print(json.dumps(result, default=str))
        return 0
    except RefreshPaused:
        print(json.dumps({"component": "refresh", "status": "paused", "error": "refresh_paused"}))
        return 2
    except Exception:
        # DSNs, publisher bodies and arbitrary dependency messages never escape.
        print(json.dumps({"component": "refresh", "status": "unhealthy", "error": "refresh_command_failed"}))
        return 1

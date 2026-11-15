"""Standalone command component for P's command discovery; never reads .env."""

import argparse
import json
import os
import signal
import sys
import threading
from uuid import UUID, uuid4

from .registry import load_manifests, run_conformance
from .runner import JobContext, Jobs
from .worker import Worker


def main(argv=None):
    parser = argparse.ArgumentParser(prog="jobs")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("install-transport")
    commands.add_parser("setup")
    commands.add_parser("health")
    register = commands.add_parser("register")
    register.add_argument("manifests", nargs="+")
    check = commands.add_parser("conformance")
    check.add_argument("manifests", nargs="+")
    check.add_argument("--root", default=".")
    launch = commands.add_parser("launch")
    launch.add_argument("flow")
    launch.add_argument("--job")
    launch.add_argument("--params", default="{}")
    launch.add_argument("--request-id", type=UUID, default=None)
    submit = commands.add_parser("submit")
    submit.add_argument("processor")
    submit.add_argument("payload")
    submit.add_argument("--priority", default="admin")
    submit.add_argument("--host")
    wait = commands.add_parser("wait")
    wait.add_argument("run", type=UUID)
    wait.add_argument("--timeout", type=float, default=20)
    for action in ("retry", "cancel"):
        p = commands.add_parser(action)
        p.add_argument("run", type=UUID)
        p.add_argument("--request-id", type=UUID, required=True)
    fetch = commands.add_parser("fetch")
    fetch.add_argument("--link", type=UUID, required=True)
    fetch.add_argument("--purpose", choices=("read_page", "store_document"), default="read_page")
    fetch.add_argument("--page", type=int)
    status = commands.add_parser("fetch-status")
    status.add_argument("request", type=UUID)
    worker = commands.add_parser("worker")
    worker.add_argument("--lanes", nargs="+", required=True)
    worker.add_argument("--queues", nargs="+", required=True)
    worker.add_argument("--min-priority", type=int, default=0)
    worker.add_argument("--once", action="store_true")
    reaper = commands.add_parser("reaper")
    reaper.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "conformance":
        from pathlib import Path

        manifests = []
        for path in args.manifests:
            value = json.loads(Path(path).read_text())
            manifests.extend(value if isinstance(value, list) else [value])
        result = run_conformance(manifests, root=args.root)
        print(result.stdout, end="")
        print(result.stderr, end="", file=sys.stderr)
        return result.returncode
    if args.command == "health":
        from .health import check
        result = check(Jobs(os.environ["RAIL_JOB_DATABASE_URL"])) if os.environ.get("RAIL_JOB_DATABASE_URL") else {"component": "jobs", "status": "unhealthy", "error": "missing_database"}
        print(json.dumps(result))
        return 0 if result["status"] == "ready" else 1
    if args.command == "setup":
        from .bootstrap import setup
        print(json.dumps({"registered": setup(Jobs(os.environ["RAIL_MIGRATOR_DATABASE_URL"]))}))
        return 0
    jobs = Jobs(os.environ["RAIL_JOB_DATABASE_URL"])
    if args.command == "install-transport":
        jobs.install_transport()
        return 0
    if args.command == "register":
        print(json.dumps({"registered": load_manifests(jobs, args.manifests)}))
        return 0
    if args.command in ("worker", "reaper"):
        stop = threading.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())
        if args.command == "worker":
            instance = Worker(
                jobs,
                lanes=args.lanes,
                queue_keys=args.queues,
                min_priority=args.min_priority,
                context_factory="railway_engine.jobs.components:handler_context",
                health_path=__import__('railway_engine.jobs.health', fromlist=['STAMP']).STAMP,
            )
            if args.once:
                instance.run_once()
            else:
                instance.run(stop)
        else:
            while not stop.is_set():
                from .health import write_stamp
                write_stamp("reaper", [])
                jobs.reap()
                jobs.release_held()
                if args.once:
                    break
                stop.wait(30)
        return 0
    context = JobContext(
        UUID(os.environ["RAIL_WORKSPACE_ID"]),
        getattr(args, "request_id", None) or uuid4(),
        UUID(os.environ["RAIL_USER_ID"]) if os.environ.get("RAIL_USER_ID") else None,
    )
    if args.command in ("fetch", "fetch-status"):
        from .bootstrap import verify_fetch
        from railway_engine.acquisition.requests import FetchService
        fetch_jobs = Jobs(os.environ["RAIL_FETCH_DATABASE_URL"])
        service = FetchService(fetch_jobs, runner_verified=verify_fetch(fetch_jobs))
        result = service.request_fetch(args.link, args.purpose, context=context, page_hint=args.page) if args.command == "fetch" else service.fetch_status(args.request, context=context)
    elif args.command == "launch":
        result = {
            "root_run_id": jobs.launch(
                args.flow, args.job, json.loads(args.params), context=context
            )
        }
    elif args.command == "submit":
        result = jobs.submit(
            args.processor,
            json.loads(args.payload),
            args.priority,
            context=context,
            host_key=args.host,
        )
    elif args.command == "wait":
        result = jobs.wait(args.run, args.timeout, context=context)
    elif args.command == "retry":
        result = {"run_id": jobs.retry(args.run, context=context)}
    else:
        jobs.cancel(args.run, context=context)
        result = {"cancel_requested": True}
    print(json.dumps(result, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())

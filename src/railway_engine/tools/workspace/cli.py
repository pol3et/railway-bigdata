"""P-compatible private server and real running-service health probe."""

import argparse
import os
import sys

import httpx
import uvicorn

from .http import PROTOCOL_VERSION, create_app, database_provider


def main(argv=None):
    parser = argparse.ArgumentParser(prog="railway-engine tools.workspace")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("serve", "health"):
        sub = commands.add_parser(command)
        sub.add_argument("--host", default="127.0.0.1")
        sub.add_argument("--port", type=int, default=8002)
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    if args.command == "health":
        try:
            host = "127.0.0.1" if args.host == "0.0.0.0" else args.host
            with httpx.Client(
                timeout=4, trust_env=False, follow_redirects=False
            ) as client:
                response = client.get(f"http://{host}:{args.port}/health")
                data = response.json()
                return (
                    0
                    if (
                        response.status_code == 200
                        and data.get("ok") is True
                        and data.get("server") == "rail-workspace"
                        and data.get("protocolVersion") == PROTOCOL_VERSION
                    )
                    else 1
                )
        except (httpx.HTTPError, ValueError, AttributeError):
            return 1
    database_url = os.environ.get("RAIL_WORKSPACE_DATABASE_URL")
    if not database_url:
        print(
            "RAIL_WORKSPACE_DATABASE_URL is required for the private workspace server.",
            file=sys.stderr,
        )
        return 78
    # No environment files, network providers, model clients or auto-retries.
    uvicorn.run(
        create_app(database_provider(database_url)),
        host=args.host,
        port=args.port,
        access_log=False,
    )
    return 0

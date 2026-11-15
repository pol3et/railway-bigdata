"""Private evidence service startup and dependency health."""
import argparse
import os
import httpx
import uvicorn

from .http import create_app, database_provider


def main(argv=None):
    parser=argparse.ArgumentParser()
    parser.add_argument("command",choices=["serve","health"])
    parser.add_argument("--host",default="127.0.0.1")
    parser.add_argument("--port",type=int,default=8001)
    args=parser.parse_args(argv)
    if args.command=="health":
        try:
            host="127.0.0.1" if args.host=="0.0.0.0" else args.host
            response=httpx.get(f"http://{host}:{args.port}/health",timeout=3,trust_env=False)
            return 0 if response.status_code==200 and response.json().get("ok") else 1
        except (httpx.HTTPError,ValueError):
            return 1
    url=os.environ.get("RAIL_EVIDENCE_DATABASE_URL")
    if not url:
        print("RAIL_EVIDENCE_DATABASE_URL is required")
        return 78
    uvicorn.run(create_app(database_provider(url)),host=args.host,port=args.port,access_log=False)
    return 0

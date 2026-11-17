"""Private web-search service command; never prints credentials."""
import argparse
import os

import uvicorn

from .http import create_app
from .ledger import Ledger
from .provider import TavilyProvider
from .service import WebSearch
from .settings import load_key


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['serve'])
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8003)
    args = parser.parse_args(argv)
    service = WebSearch(Ledger(os.environ['RAIL_WEB_SEARCH_DATABASE_URL']), TavilyProvider(load_key()))
    uvicorn.run(create_app(service), host=args.host, port=args.port, access_log=False)

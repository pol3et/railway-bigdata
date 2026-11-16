"""Retained document inventory; no implicit model/download or legacy publication."""
import argparse
import json
import os
import threading
import time

from .service import PublicationUnavailable, inventory, read_config, load


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('inventory', 'load'))
    parser.add_argument('--config', required=True)
    args = parser.parse_args(argv)
    try:
        config = read_config(args.config)
        if args.command == 'load':
            import psycopg
            from railway_engine.storage import Storage
            with psycopg.connect(os.environ['RAIL_DOCUMENT_LOAD_DATABASE_URL'],autocommit=True) as db:
                result=load(config,connection=db,storage=Storage(config['raw_root'],db),cancel=threading.Event(),deadline=time.monotonic()+900)
            print(json.dumps(result,ensure_ascii=False,indent=2))
            return 0 if all(i['published'] for i in result['items']) else 1
        result = inventory(config)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result['verified'] == len(result['items']) else 1
    except (PublicationUnavailable, OSError, ValueError, KeyError) as exc:
        print(json.dumps(dict(status='unavailable', reason=str(exc))))
        return 2

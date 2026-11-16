"""Retained document inventory; no implicit model/download or legacy publication."""
import argparse
import json

from .service import PublicationUnavailable, inventory, read_config


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('inventory', 'load'))
    parser.add_argument('--config', required=True)
    args = parser.parse_args(argv)
    try:
        config = read_config(args.config)
        if args.command == 'load':
            raise PublicationUnavailable('Blocked: waiting for evpub merge; inventory remains available')
        result = inventory(config)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result['verified'] == len(result['items']) else 1
    except (PublicationUnavailable, OSError, ValueError, KeyError) as exc:
        print(json.dumps(dict(status='unavailable', reason=str(exc))))
        return 2

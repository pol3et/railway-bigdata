"""Headless preparation gates. No live models or human decisions in stage one."""
import argparse
import json
from pathlib import Path
import sys
from .selection import BLOCKED, PrerequisiteMissing, inventory, read_config
from .packet import atomic_json


def main(argv=None):
    parser = argparse.ArgumentParser(prog='project_real')
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('inventory', 'publish', 'extract', 'worker', 'packet'):
        p = commands.add_parser(name)
        p.add_argument('--config', required=True)
        p.add_argument('--out', required=True)
        if name == 'worker':
            p.add_argument('--once', required=True, action='store_true')
    args = parser.parse_args(argv)
    try:
        config = read_config(args.config)
    except FileNotFoundError:
        print('Project configuration is missing', file=sys.stderr)
        return 78
    except (ValueError, OSError, KeyError, TypeError):
        print('Invalid project configuration', file=sys.stderr)
        return 78
    out = Path(args.out)
    if not out.is_absolute():
        print('Absolute output path required', file=sys.stderr)
        return 78
    try:
        out.mkdir(parents=True, exist_ok=True)
        if args.command != 'inventory':
            raise PrerequisiteMissing(BLOCKED)
        result = inventory(config)
        atomic_json(out/'source-inventory.json', result)
        return 0
    except PrerequisiteMissing as exc:
        state = dict(schema_version=1, status='blocked', reason=str(exc),
                     command=args.command, real_tasks_completed=0)
    except (ValueError, OSError, KeyError, TypeError):
        state = dict(schema_version=1, status='blocked', reason='Invalid or unavailable source',
                     command=args.command, real_tasks_completed=0)
    atomic_json(out/'status.json', state)
    print(json.dumps(state))
    return 2

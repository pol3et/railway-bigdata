"""Component entry point for P's command loader; runnable independently too."""
import argparse
import json
from pathlib import Path

from .qualification import qualify
from .settings import Profile


def main(argv=None, *, profiles=None, probes=None):
    parser = argparse.ArgumentParser(prog='railway_engine models')
    sub = parser.add_subparsers(dest='command',required=True)
    qualification = sub.add_parser('qualify')
    qualification.add_argument('--profiles',default='course,hosted')
    qualification.add_argument('--out',type=Path,required=True)
    args = parser.parse_args(argv)
    names = args.profiles.split(',')
    if any(name not in ('course','hosted') for name in names):
        parser.error('Only course and hosted are enabled')
    args.out.mkdir(parents=True,exist_ok=True)
    verified = True
    for name in names:
        profile = (profiles or {}).get(name,Profile(name,'unconfigured','unconfigured',None))
        record = qualify(profile,(probes or {}).get(name))
        (args.out/f'{name}.json').write_text(json.dumps(record,indent=2)+'\n')
        verified &= all(record['outcomes'].get(k) is True for k in ('named_tool_choice','forced_final','forced_route'))
    # Host composition supplies ledger-backed probes; absence is an explicit gap.
    return 0 if verified else 2


COMMANDS = {'models':main}

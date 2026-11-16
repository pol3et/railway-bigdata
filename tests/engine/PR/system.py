"""Staged system driver: authentic acceptance stays blocked at the approved gate."""
import argparse
import json
from pathlib import Path
from railway_engine.project_real.selection import BLOCKED
from railway_engine.project_real.packet import atomic_json


def main(argv=None):
    parser = argparse.ArgumentParser()
    subs = parser.add_subparsers(dest='action', required=True)
    p = subs.add_parser('prepare'); p.add_argument('--config', required=True)
    p = subs.add_parser('accept'); p.add_argument('--bundle', required=True); p.add_argument('--return', dest='returned', required=True)
    p = subs.add_parser('verify'); p.add_argument('--project', required=True)
    p.add_argument('--base-url', required=True); p.add_argument('--receipt', required=True); p.add_argument('--media', required=True)
    for p in subs.choices.values(): p.add_argument('--out', required=True)
    args = parser.parse_args(argv)
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    reason = BLOCKED
    if args.action == 'accept' and not Path(args.returned).is_file():
        reason = 'Actual assigned reviewer return is missing; '+BLOCKED
    report = dict(schema_version=1, stage=args.action, status='blocked', reason=reason,
                  behavior_checks_passed=0, evidence_paths_integrated=0, answerable_tasks_completed=0)
    atomic_json(out/'checks.json', report)
    print(json.dumps(report))
    return 2


if __name__ == '__main__':
    raise SystemExit(main())

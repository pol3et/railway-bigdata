"""Docker probes: real SQL and scripted/no-provider statistics ports."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--case', choices=['smoke','faults','system'], required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    selections = dict(smoke=['tests/engine/SS/test_ask_reads.py','tests/engine/AP/test_ports_reference.py'],
        faults=['tests/engine/AP/test_statistics_ports.py'],
        system=['tests/engine/AP/test_ports_system.py','tests/engine/AP/test_ports_followups.py'])
    environment = dict(os.environ)
    if args.case == 'system':
        environment.update(RAIL_PORTS_GROWTH='1', RAIL_PORTS_SYSTEM_OUTPUT=str(args.out))
    command = [sys.executable,'-m','pytest','-q',*selections[args.case]]
    with (args.out/'pytest.txt').open('w') as log:
        run = subprocess.run(command, env=environment, stdout=log, stderr=subprocess.STDOUT)
    (args.out/'receipt.json').write_text(json.dumps(dict(command=command, returncode=run.returncode,
        fixture='synthetic published statistics; no live model calls'),indent=2)+'\n')
    (args.out/'head.json').write_text(json.dumps({'head':os.environ.get('RAIL_PORTS_HEAD'),
        'case':args.case},indent=2)+'\n')
    if args.case == 'system':
        # Terminal observation production is owned by the planner. Do not invent
        # a turn record for this lower-level port probe.
        (args.out/'observations.jsonl').write_text('')
    print((args.out/'pytest.txt').read_text()[-4500:])
    return run.returncode


if __name__ == '__main__':
    raise SystemExit(main())

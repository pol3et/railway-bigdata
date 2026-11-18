"""Sequential scripted routing smoke against the lane's disposable PostgreSQL.

No provider credentials, live qualification, or evaluation labels are consumed.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
CASES = {
    'independent': ['tests/engine/RR/test_model_routing.py', 'tests/engine/RR/test_route_switch.py',
                    'tests/engine/RR/test_route_contract.py', 'tests/engine/RR/test_route_observation.py',
                    'tests/engine/RR/test_routing_cards.py', 'tests/engine/RR/test_routing_registry.py',
                    'tests/engine/RR/test_typed_routing.py', 'tests/engine/RR/test_refusal_skill.py',
                    'tests/engine/RL/test_routing_ports.py', 'tests/engine/G/test_routing.py'],
    'migration': ['tests/engine/RL/test_model_route_recording.py'],
    'scripted': ['tests/engine/RR/test_model_routing.py', 'tests/engine/RR/test_route_switch.py',
                 'tests/engine/RR/test_typed_routing.py', 'tests/engine/RL/test_routing_ports.py',
                 'tests/engine/RL/test_routed_turn.py', 'tests/engine/RL/test_route_switch_turn.py',
                 'tests/engine/RL/test_planner_runtime.py'],
    'outage': ['tests/engine/RL/test_route_outage.py'],
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--case', required=True, choices=CASES)
    parser.add_argument('--evidence', required=True, type=Path)
    args = parser.parse_args()
    out = args.evidence.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if not os.environ.get('RAIL_TEST_DATABASE_URL'):
        parser.error('Set RAIL_TEST_DATABASE_URL to the lane disposable server')
    head=os.environ.get('RAIL_ROUTE_HEAD') or subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    if not re.fullmatch('[0-9a-f]{40}',head):
        parser.error('A committed source identity is required')
    command = [sys.executable, '-m', 'pytest', *CASES[args.case], '-q']
    env = dict(os.environ, PYTHONPATH=str(ROOT/'src') + os.pathsep + str(ROOT))
    with (out / f'smoke-{args.case}.txt').open('w') as log:
        result = subprocess.run(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    record = dict(case=args.case, command=command, exit_code=result.returncode,
                  head=head,
                  live_model_calls=0, evidence_kind='scripted mechanics; no quality claim')
    (out / f'smoke-{args.case}.json').write_text(json.dumps(record, indent=2) + '\n')
    print(json.dumps(record))
    return result.returncode


if __name__ == '__main__':
    raise SystemExit(main())

"""Named, explicitly synthetic smoke cases using shared-server disposable databases."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

CASES = {
    'duplicate': ['tests/engine/PR/test_claims.py::test_real_gateway_scripted_claim_and_durable_resume',
                  'tests/engine/PR/test_packet.py::test_interrupted_html_export_recovers_original_bundle'],
    'concurrent': ['db/tests/AR/test_links.py::test_concurrent_preparation_and_return_have_one_effect'],
    'roles': ['db/tests/AR/test_permissions.py'],
    'stale': ['tests/engine/N/test_publication.py::test_wrong_input_digest_prevents_model_call',
              'tests/engine/N/test_publication.py::test_old_parse_cannot_replace_newer_claim_reading'],
    'review': ['tests/engine/PR/test_packet.py', 'tests/engine/AR/test_runtime.py'],
}


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('--cases', required=True); p.add_argument('--out', required=True)
    args = p.parse_args(argv); selected = args.cases.split(',')
    if any(c not in CASES for c in selected): p.error('unknown smoke case')
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    targets = list(dict.fromkeys(path for c in selected for path in CASES[c]))
    command = [sys.executable, '-m', 'pytest', '-q', *targets]
    result = subprocess.run(command, text=True, capture_output=True)
    (out/'pytest.txt').write_text(result.stdout+result.stderr)
    report = dict(cases=selected, command=command, exit_code=result.returncode,
                  synthetic=True, real_tasks_completed=0)
    (out/'checks.json').write_text(json.dumps(report, indent=2)+'\n')
    print(result.stdout, end=''); print(result.stderr, end='', file=sys.stderr)
    return result.returncode


if __name__ == '__main__':
    raise SystemExit(main())

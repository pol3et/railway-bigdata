"""Adversarial cases on disposable databases; never mutate live retained files."""
import argparse
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[3]
CASES={
 'foreign':['tests/engine/SV/test_http.py::test_required_ids_and_foreign_scope','db/tests/SV/test_scope.py::test_target_is_scoped_and_pinned'],
 'missing':['tests/engine/SV/test_windows.py::test_availability[missing-NOT_STORED]','tests/engine/SV/test_windows.py::test_availability[drive-DRIVE_UNAVAILABLE]'],
 'corrupt':['tests/engine/SV/test_windows.py::test_availability[corrupt-INTEGRITY_FAILED]','tests/engine/SV/test_windows.py::test_availability[symlink-INTEGRITY_FAILED]'],
 'timeout':['tests/engine/SV/test_windows.py::test_cancel_reaps_worker','tests/engine/SV/test_windows.py::test_timeout_and_admission_limit'],
 'partial':['tests/engine/SV/test_web.py::test_source_viewer_web'],
}


def main():
    p=argparse.ArgumentParser();p.add_argument('--cases',default=','.join(CASES));a=p.parse_args()
    cases=a.cases.split(',')
    if not set(cases)<=CASES.keys():p.error('Unknown smoke case')
    commands=[sys.executable,'-m','pytest','-q',*[test for c in cases for test in CASES[c]]]
    result=subprocess.run(commands,cwd=ROOT)
    if result.returncode:raise SystemExit(result.returncode)
    print('Smoke PASS: '+','.join(cases))

if __name__=='__main__':main()

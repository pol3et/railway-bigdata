"""D01-D03: scoped pytest cases against the shared Docker test database."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[3]
CASES={
    'normal':['tests/engine/EA/test_scope_routes.py','-k','u06 or u07 or partial'],
    'authority':['tests/engine/EA/test_scope_routes.py','db/tests/AR/test_permissions.py',
        'db/tests/TF/test_manifest.py','-k','u08 or u10 or permission or foreign or grants'],
    'freeze':['tests/engine/EA/test_scope.py','db/tests/EA/test_final.py'],
}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--case',choices=CASES,required=True)
    args=parser.parse_args()
    scratch=Path.home()/'.cache/agents/pytest/b-compare-scope';scratch.mkdir(parents=True,exist_ok=True)
    env=dict(os.environ,RAIL_TEST_POSTGRES_PORT='55430',RAIL_TEST_DATABASE_URL='postgresql://postgres@127.0.0.1:55430/postgres',RAIL_TEST_LANE='b-compare-scope')
    subprocess.run([sys.executable,'-m','pytest',*CASES[args.case],'-q',f'--basetemp={scratch/args.case}'],cwd=ROOT,env=env,check=True)
    print(f'{args.case}: shared Docker SQL checks passed; synthetic fixtures, zero hosted calls')
    return 0


if __name__=='__main__':raise SystemExit(main())

"""Admission smoke uses only a disposable database on the shared test server."""
import argparse
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from system import module
from infra.containers.test_support import migrated_test_database

def main():
    p=argparse.ArgumentParser();p.add_argument('--case',choices=['admission'],required=True);p.parse_args()
    tests=module('ea_admission','db/tests/EA/test_final.py')
    with migrated_test_database(None,'postgresql://postgres@127.0.0.1:55430/postgres') as url:
        tests.test_final_ports_and_roles(url);tests.test_freeze_activation_admission_concurrent(url)
        for damage in ('no_activation','actor','changed','exposure'):tests.test_activation_rejects_invalid_authority_or_pins(url,damage)
    print('admission: 6 passed; wrong role, duplicates, tamper and exposure checked')
    return 0

if __name__=='__main__':raise SystemExit(main())

"""Run production-port arithmetic evidence; never invent a real-loop receipt."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--mode',choices=['scripted'],required=True)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args(); args.out.mkdir(parents=True,exist_ok=True)
    environment=dict(os.environ,RAIL_ARITH_SYSTEM_OUT=str(args.out),RAIL_TEST_LANE='b-ag3-arith')
    command=[sys.executable,'-m','pytest','tests/engine/AP/test_arithmetic_system.py','-q']
    with (args.out/'system-pytest.txt').open('w') as log:
        result=subprocess.run(command,env=environment,stdout=log,stderr=subprocess.STDOUT)
    head=subprocess.run(['git','rev-parse','HEAD'],capture_output=True,text=True,check=True).stdout.strip()
    (args.out/'head.json').write_text(json.dumps(dict(head=head),indent=2)+'\n')
    (args.out/'command.json').write_text(json.dumps(dict(command=command,returncode=result.returncode,head=head,
        mode='scripted Asks through production scoped ports',live_calls=0,cost_micro_usd=0),indent=2)+'\n')
    print((args.out/'system-pytest.txt').read_text()[-3000:])
    cleanup_path=args.out/'cleanup.json'
    if result.returncode==0 and cleanup_path.exists():
        import psycopg
        from infra.containers.test_databases import maintenance_url
        cleanup=json.loads(cleanup_path.read_text())
        with psycopg.connect(maintenance_url(environment.get('RAIL_TEST_DATABASE_URL','postgresql://postgres@127.0.0.1:55430/postgres')),autocommit=True) as db:
            present=db.execute('SELECT EXISTS(SELECT 1 FROM pg_database WHERE datname=%s)',(cleanup['database'],)).fetchone()[0]
        cleanup['database_removed']=not present
        cleanup_path.write_text(json.dumps(cleanup,indent=2)+'\n')
        if present: return 1
    return result.returncode


if __name__=='__main__': raise SystemExit(main())

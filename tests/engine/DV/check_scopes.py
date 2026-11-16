"""Run required owner checks separately so legacy test basenames cannot collide."""
import json
import os
from pathlib import Path
import subprocess
import argparse

SCOPES=('DL','DT','DV','TE','TF','TW','W','RL','RR','ST','SV','P')


def main():
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,default=Path('/evidence'));p.add_argument('scopes',nargs='*')
    args=p.parse_args();out=args.output;results=[]
    for scope in args.scopes or SCOPES:
        with (out/f'check-{scope}.txt').open('w') as log:
            result=subprocess.run(['./scripts/check',scope],stdout=log,stderr=subprocess.STDOUT)
        results.append(dict(scope=scope,exit_code=result.returncode))
        print(json.dumps(results[-1]),flush=True)
    (out/'scoped-checks.json').write_text(json.dumps(results,indent=2)+'\n')
    return int(any(r['exit_code'] for r in results))


if __name__=='__main__':raise SystemExit(main())

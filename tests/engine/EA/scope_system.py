"""Private scope rehearsal; reuse EA preparation and replay, never its lifecycle."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from tests.engine.EA.system import prepare,rehearsal


def compose(env,*args,capture=False):
    result=subprocess.run(['docker','compose','--env-file',os.devnull,'-f',str(ROOT/'tests/engine/EA/compose.scope.yaml'),
        '-p','b-compare-scope',*args],env=env,check=True,text=True,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL)
    return result.stdout.strip() if capture else None


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--project',required=True);parser.add_argument('--port',type=int,required=True)
    parser.add_argument('--transport',choices=['scripted'],required=True)
    parser.add_argument('--case',choices=['normal','interrupted'],required=True)
    args=parser.parse_args()
    if (args.project,args.port)!=('b-compare-scope',55487):raise ValueError('assigned project/port required')
    marker=Path.home()/'t9/README.md'
    if not marker.is_file():raise RuntimeError('T9 missing')
    root=ROOT/'output/evaluation/compare-scope';root.mkdir(parents=True,exist_ok=True)
    for scenario in (['normal'] if args.case=='normal' else ['crash','timeout','cancel','committed_crash','committed_timeout','committed_cancel']):
        ident=scenario+'-'+uuid4().hex[:8]
        data=Path.home()/'t9/<user>/data/RAILWAY/b-compare-scope'/ident;data.mkdir(parents=True)
        out=root/ident;out.mkdir()
        env=dict(os.environ,RAIL_EVAL_ROOT=str(ROOT),RAIL_EVAL_OUT=str(out),RAIL_EVAL_DATA=str(data),RAIL_EVAL_T9_MARKER=str(marker))
        try:
            compose(env,'up','-d','--wait','--pull','never','database')
            url='postgresql://postgres@127.0.0.1:55487/rail_eval_three_arms'
            prepared=prepare(url,data)
            compose(env,'up','-d','--wait','--pull','never','rail-evidence','rail-workspace')
            for service,port,variable in [('rail-evidence',8001,'RAIL_EVIDENCE_URL'),('rail-workspace',8002,'RAIL_WORKSPACE_URL')]:
                address=compose(env,'port',service,str(port),capture=True)
                assert address.startswith('127.0.0.1:')
                os.environ[variable]='http://'+address
            rehearsal(url,data,out,scenario,prepared)
            result=json.loads((out/'result.json').read_text())
            directory=Path(result['directory'])
            for name in ('freeze.json','schedule.json','events.jsonl','outcomes.jsonl','scores.json','pairwise.json','implementation.json','manifest.json'):
                assert (directory/name).is_file(),name
            (directory/'result.json').write_text(json.dumps(result,indent=2)+'\n')
            print(json.dumps(result))
        finally:
            compose(env,'down','--volumes','--remove-orphans')
            shutil.rmtree(data)
    return 0


if __name__=='__main__':raise SystemExit(main())

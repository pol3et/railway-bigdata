"""Offline checkpoint commands. Configuration is read only from named environment variables."""
import argparse
import asyncio
from contextlib import ExitStack
from datetime import UTC,datetime
import json
import os
from pathlib import Path
import sys
from uuid import uuid4
import psycopg
from .contracts import load_json
from .corpus import export_bundle
from .intake import import_truth,validate_return
from .oracle import generate
from .runner import atomic,run_suite,replay,validate_suite

def env(name):
    value=os.environ.get(name)
    if not value:raise RuntimeError('missing '+name)
    return value

def dated(root):
    p=Path(root)/(datetime.now(UTC).strftime('%Y%m%dT%H%M%S.%fZ')+'-'+uuid4().hex[:8]);p.mkdir(parents=True,mode=0o700)
    return p

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest='command',required=True)
    p=sub.add_parser('bundle');p.add_argument('--selection',type=Path,required=True);p.add_argument('--assignee',required=True);p.add_argument('--out',type=Path,required=True)
    p=sub.add_parser('import');p.add_argument('--return',dest='returned',type=Path,required=True)
    p=sub.add_parser('generate');p.add_argument('--corpus',type=Path,required=True);p.add_argument('--seed',type=int,default=1);p.add_argument('--out',type=Path,required=True)
    p=sub.add_parser('run');p.add_argument('--suite',type=Path,required=True);p.add_argument('--runtime',choices=['engine'],default='engine');p.add_argument('--out',type=Path,required=True)
    p=sub.add_parser('score');p.add_argument('--run',type=Path,required=True)
    args=parser.parse_args(argv)
    try:
        if args.command=='import':
            data=load_json(args.returned);validate_return(data)
            with psycopg.connect(env('RAIL_DATABASE_URL')) as db:
                result=import_truth(db,data,actor_id=env('RAIL_USER_ID'),workspace_id=env('RAIL_WORKSPACE_ID'))
        elif args.command=='bundle':
            selection=load_json(args.selection)
            with psycopg.connect(env('RAIL_DATABASE_URL')) as db:
                selection.update(actor_id=env('RAIL_USER_ID'),workspace_id=env('RAIL_WORKSPACE_ID'))
                result=export_bundle(db,selection=selection,assignee=args.assignee)
            out=dated(args.out);atomic(out/'bundle.json',result)
            from labelling.build_pages import build_golden_page
            build_golden_page(out/'golden.html');result=dict(directory=str(out),drafts=len(result['review_bundle']['items']))
        elif args.command=='generate':
            result=generate(load_json(args.corpus),seed=args.seed);out=dated(args.out);atomic(out/'oracle-proposals.json',result)
            result=dict(directory=str(out),proposals=len(result['proposals']),sample_status='pending')
        elif args.command=='score':
            suite=load_json(args.run/'suite.json')
            # Aggregate disclosure is audited before an operator sees the result.
            with psycopg.connect(env('RAIL_EVAL_DATABASE_URL')) as db:
                result=replay(args.run)
                from .runtime_adapter import log_report
                log_report(db,suite,result,actor_id=env('RAIL_USER_ID'))
        else:
            suite=load_json(args.suite);validate_suite(suite)
            if any(arm.get('config',{}).get('live',False) for arm in suite['arms']):
                raise RuntimeError('live baseline awaits orchestrator authorization and evaluation-budget runtime configuration')
            # Offline runs deliberately require missing provider configuration.
            if os.environ.get('RAIL_API_DATABASE_URL'):
                raise RuntimeError('offline run requires an environment without runtime provider configuration')
            from .runtime_adapter import EngineStore,run_turn,log_report
            with ExitStack() as stack:
                api=stack.enter_context(psycopg.connect(env('RAIL_EVAL_API_DATABASE_URL'),autocommit=True))
                ev=stack.enter_context(psycopg.connect(env('RAIL_EVAL_DATABASE_URL'),autocommit=True))
                evidence=stack.enter_context(psycopg.connect(env('RAIL_EVAL_EVIDENCE_DATABASE_URL'),autocommit=True))
                store=EngineStore(args.out,api_db=api,eval_db=ev,evidence_db=evidence,actor_id=env('RAIL_USER_ID'),workspace_id=env('RAIL_WORKSPACE_ID'))
                asyncio.run(run_suite(suite,runtime=run_turn,store=store,deadline_s=45))
                result=replay(store.directory);log_report(ev,suite,result,actor_id=env('RAIL_USER_ID'))
                result=dict(directory=str(store.directory),scheduled=result['scheduled'],complete=result['complete'])
        print(json.dumps(result,ensure_ascii=False))
        return 0
    except (ValueError,KeyError,TypeError,OSError) as exc:
        print('Invalid/incomplete input: '+str(exc),file=sys.stderr);return 2
    except RuntimeError as exc:
        print('Unavailable configuration: '+str(exc),file=sys.stderr);return 78
    except psycopg.Error:
        print('Database rejected the operation; no return was partially imported.',file=sys.stderr);return 2

if __name__=='__main__':raise SystemExit(main())

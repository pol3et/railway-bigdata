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
    p=sub.add_parser('redo');p.add_argument('--bundle',type=Path,required=True);p.add_argument('--context',type=Path,required=True);p.add_argument('--completed',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    p=sub.add_parser('redo-projects');p.add_argument('--bundle',type=Path,required=True);p.add_argument('--previous-bundle',type=Path,required=True);p.add_argument('--context',type=Path,required=True);p.add_argument('--completed',type=Path,required=True);p.add_argument('--raw-root',type=Path,action='append',required=True);p.add_argument('--out',type=Path,required=True)
    p=sub.add_parser('import');p.add_argument('--return',dest='returned',type=Path,required=True)
    p=sub.add_parser('generate');p.add_argument('--corpus',type=Path,required=True);p.add_argument('--seed',type=int,default=1);p.add_argument('--out',type=Path,required=True)
    p=sub.add_parser('run');p.add_argument('--suite',type=Path,required=True);p.add_argument('--runtime',choices=['engine','lexical','suite'],default='engine');p.add_argument('--out',type=Path,required=True)
    p.add_argument('--live',action='store_true');p.add_argument('--model-profile',choices=['hosted','course','openai-compatible']);p.add_argument('--budget-micro-usd',type=int);p.add_argument('--run-budget-micro-usd',type=int);p.add_argument('--qualification',type=Path);p.add_argument('--deadline-s',type=float,default=45)
    p=sub.add_parser('score');p.add_argument('--run',type=Path,required=True);p.add_argument('--judgments',type=Path)
    p=sub.add_parser('freeze');p.add_argument('--manifest',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    p=sub.add_parser('activate-final');p.add_argument('--freeze',type=Path,required=True)
    p=sub.add_parser('compare');p.add_argument('--freeze',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--live',action='store_true');p.add_argument('--model-profile',choices=['hosted','course','openai-compatible'])
    p.add_argument('--qualification',type=Path);p.add_argument('--budget-micro-usd',type=int);p.add_argument('--run-budget-micro-usd',type=int)
    args=parser.parse_args(argv)
    try:
        if args.command in ('freeze','activate-final','compare'):
            result=campaign(args)
        elif args.command in ('redo','redo-projects'):
            from .redo import issue_redo, issue_project_redo, write_pages
            original, context, completed = load_json(args.bundle), load_json(args.context), load_json(args.completed)
            previous = load_json(args.previous_bundle) if args.command == 'redo-projects' else None
            out=dated(args.out)
            with psycopg.connect(env('RAIL_DATABASE_URL')) as db:
                with db.transaction():
                    kwargs=dict(bundle=original,context=context,completed=completed,
                        actor_id=env('RAIL_USER_ID'),workspace_id=env('RAIL_WORKSPACE_ID'))
                    resolutions = None
                    if previous:
                        replacement,pending,full,resolutions=issue_project_redo(db,previous=previous,raw_roots=args.raw_root,**kwargs)
                    else:
                        replacement,pending,full=issue_redo(db,**kwargs)
                    write_pages(out,original=original,replacement=replacement,context=context,pending_ids=pending,full_ids=full,
                                previous=previous,resolutions=resolutions)
            result=dict(directory=str(out),pending=len(pending),new_versions=len(replacement['review_bundle']['items']),full=len(full))
        elif args.command=='import':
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
            build_golden_page(out/'golden.html', bundle=result);result=dict(directory=str(out),drafts=len(result['review_bundle']['items']))
        elif args.command=='generate':
            result=generate(load_json(args.corpus),seed=args.seed);out=dated(args.out);atomic(out/'oracle-proposals.json',result)
            result=dict(directory=str(out),proposals=len(result['proposals']),sample_status='pending')
        elif args.command=='score':
            suite=load_json(args.run/'suite.json')
            # Aggregate disclosure is audited before an operator sees the result.
            with psycopg.connect(env('RAIL_EVAL_DATABASE_URL')) as db:
                gate=None
                if (args.run/'freeze.json').exists():
                    from .freeze import final_gate
                    gate=final_gate(db,load_json(args.run/'freeze.json'),context=actor_context())
                result=replay(args.run,judgments=load_json(args.judgments) if args.judgments else None,final_gate=gate,publish=False)
                from .runtime_adapter import log_report
                log_report(db,suite,result,actor_id=env('RAIL_USER_ID'))
            atomic(args.run/'scores.json',result)
        else:
            suite=load_json(args.suite);validate_suite(suite)
            if args.runtime!='suite' and [a['id'] for a in suite['arms']]!=[args.runtime]:
                raise ValueError('runtime must exactly match a single-arm suite; use --runtime suite for dispatch')
            config=None
            if args.live:
                from .live import preflight,require_dependencies
                config=preflight(suite,profile=args.model_profile,budget=args.budget_micro_usd,run_budget=args.run_budget_micro_usd,qualification=args.qualification)
                require_dependencies(suite)
                for arm in suite['arms']:
                    arm.setdefault('config',{}).update(live=True,profile=config.profile,budget_micro_usd=config.budget,run_budget_micro_usd=config.run_budget,qualification_sha256=__import__('railway_engine.review',fromlist=['digest']).digest(load_json(config.qualification)))
            else:
                if any(arm.get('config',{}).get('live',False) for arm in suite['arms']):
                    raise RuntimeError('live suite requires explicit --live and budgets')
                if os.environ.get('RAIL_API_DATABASE_URL'):
                    raise RuntimeError('offline run requires an environment without runtime provider configuration')
                if any(a['id']!='engine' for a in suite['arms']):raise RuntimeError('lexical requires explicit live composition')
            from .runtime_adapter import EngineStore,run_turn,log_report,make_live_factory
            with ExitStack() as stack:
                api=stack.enter_context(psycopg.connect(env('RAIL_EVAL_API_DATABASE_URL'),autocommit=True))
                ev=stack.enter_context(psycopg.connect(env('RAIL_EVAL_DATABASE_URL'),autocommit=True))
                evidence=stack.enter_context(psycopg.connect(env('RAIL_EVAL_EVIDENCE_DATABASE_URL'),autocommit=True))
                store=EngineStore(args.out,api_db=api,eval_db=ev,evidence_db=evidence,actor_id=env('RAIL_USER_ID'),workspace_id=env('RAIL_WORKSPACE_ID'))
                asyncio.run(run_suite(suite,store=store,deadline_s=args.deadline_s,**({'arm_factory':make_live_factory(config,store)} if config else {'runtime':run_turn})))
                result=replay(store.directory,publish=False)
                with ev.transaction():log_report(ev,suite,result,actor_id=env('RAIL_USER_ID'))
                atomic(store.directory/'scores.json',result)
                result=dict(directory=str(store.directory),scheduled=result['scheduled'],complete=result['complete'])
        print(json.dumps(result,ensure_ascii=False))
        return 3 if args.command in ('compare','score') and result.get('complete') is False else 0
    except (ValueError,KeyError,TypeError,OSError) as exc:
        print('Invalid/incomplete input: '+str(exc),file=sys.stderr);return 2
    except RuntimeError as exc:
        print('Unavailable configuration: '+str(exc),file=sys.stderr);return 78
    except psycopg.Error:
        print('Database rejected the operation; no return was partially imported.',file=sys.stderr);return 2

def actor_context():
    return dict(workspace_id=env('RAIL_WORKSPACE_ID'),user_id=env('RAIL_USER_ID'))

def campaign(args):
    from .freeze import verify_implementation,freeze_experiment,activate_final,final_gate
    from .contracts import validate
    from railway_engine.review import digest
    from psycopg.types.json import Jsonb
    path=args.manifest if args.command=='freeze' else args.freeze
    manifest=load_json(path);verify_implementation(manifest)
    if args.command=='compare' and (not args.live or args.model_profile not in ('course','hosted','openai-compatible')):
        raise RuntimeError('comparison requires --live and an explicit live model profile; no fallback')
    context=actor_context()
    if args.command in ('freeze','activate-final'):
        if args.command=='freeze':
            corpus=load_json(path.with_name('corpus.json'))
            qualification=load_json(path.with_name('qualification.json'))
            if digest(corpus)!=manifest['corpus_sha256'] or digest(qualification)!=manifest['qualification_sha256']:
                raise ValueError('corpus or qualification differs from freeze')
            if qualification.get('model_id')!=manifest['model_identity']['model_id'] or qualification.get('profile')!=('course' if manifest['model_identity']['profile']=='openai-compatible' else manifest['model_identity']['profile']):
                raise ValueError('freeze requires the explicitly pinned qualified model')
            if any(qualification.get('outcomes',{}).get(k) is not True for k in ('tool_calling','named_tool_choice','forced_final','forced_route')):
                raise ValueError('freeze qualification lacks required tool checks')
        with psycopg.connect(env('RAIL_EVAL_ADMIN_DATABASE_URL')) as db:
            receipt=(freeze_experiment(db,manifest,context=context) if args.command=='freeze' else activate_final(db,manifest,context=context))
        if args.command=='freeze':
            args.out.mkdir(parents=True,exist_ok=True)
            atomic(args.out/'freeze.json',manifest);atomic(args.out/'corpus.json',corpus)
            atomic(args.out/'qualification.json',qualification);atomic(args.out/'freeze-receipt.json',receipt)
        else:atomic(path.with_name('activation.json'),receipt)
        return receipt
    from .runtime_adapter import EngineStore,make_live_factory,log_report
    from .live import preflight,require_dependencies
    with ExitStack() as stack:
        ev=stack.enter_context(psycopg.connect(env('RAIL_EVAL_DATABASE_URL'),autocommit=True))
        gate=final_gate(ev,manifest,context=context)
        corpus=load_json(path.with_name('corpus.json'))
        if digest(corpus)!=manifest['corpus_sha256']:raise ValueError('corpus differs from freeze')
        cases=[]
        for pin in manifest['cases']:
            # Commit disclosure before materializing protected truth in the host.
            with ev.transaction():
                ev.execute("SELECT eval.log_exposure(%s,%s,'selection',%s,%s)",(pin['case_id'],pin['case_version'],manifest['experiment_id'],
                    Jsonb(dict(actor_id=context['user_id'],config_sha256=digest(manifest),report_sha256=None))))
            found=ev.execute('SELECT payload FROM eval.case_pool WHERE case_id=%s AND case_version=%s',(pin['case_id'],pin['case_version'])).fetchone()
            if not found or digest(found[0])!=pin['case_sha256']:raise ValueError('frozen case unavailable')
            cases.append(found[0])
        suite=dict(experiment_id=manifest['experiment_id'],cases=cases,corpus=corpus,start_states=manifest['start_states'],
            arms=[load_json(a['definition_json']) for a in manifest['arms']],repeats=manifest['repeats'],seed=manifest['seed'])
        if 'corpora_json' in manifest:suite['corpora']=load_json(manifest['corpora_json'])
        gate.check_suite(suite)
        config=preflight(suite,profile=args.model_profile,budget=args.budget_micro_usd,run_budget=args.run_budget_micro_usd,
            qualification=args.qualification,final_gate=gate)
        require_dependencies(suite)
        api=stack.enter_context(psycopg.connect(env('RAIL_EVAL_API_DATABASE_URL'),autocommit=True))
        evidence=stack.enter_context(psycopg.connect(env('RAIL_EVAL_EVIDENCE_DATABASE_URL'),autocommit=True))
        store=EngineStore(args.out,api_db=api,eval_db=ev,evidence_db=evidence,actor_id=context['user_id'],workspace_id=context['workspace_id'])
        asyncio.run(run_suite(suite,arm_factory=make_live_factory(config,store),store=store,final_gate=gate,deadline_s=manifest['limits']['deadline_s']))
        gate=final_gate(ev,manifest,context=context)
        report=replay(store.directory,final_gate=gate,publish=False)
        with ev.transaction():log_report(ev,suite,report,actor_id=context['user_id'])
        atomic(store.directory/'scores.json',report);atomic(store.directory/'capabilities.json',manifest['capabilities']);atomic(store.directory/'pairwise.json',report['pairwise'])
        return dict(directory=str(store.directory),scheduled=report['scheduled'],complete=report['complete'])

if __name__=='__main__':raise SystemExit(main())

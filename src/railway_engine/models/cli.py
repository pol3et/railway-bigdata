"""Component entry point for P's command loader; runnable independently too."""
import argparse
import json
import os
import time
from contextlib import ExitStack
from pathlib import Path

from .qualification import qualify, GatewayProbe, CASES
from .composition import resolve_profile, CRITICAL
from uuid import uuid4
from .settings import Profile, ModelUnavailable, load_settings, budget_limits_from_environment


def require_live_configuration(profile, environ=None):
    env=os.environ if environ is None else environ
    required=('RAIL_MODEL_BUDGET_SCOPE','RAIL_MODEL_SCOPE_CAP_MICRO_USD','RAIL_MODEL_RUN_CAP_MICRO_USD','RAIL_MODEL_RATE_CARD')
    if any(not env.get(key) for key in required):
        raise ModelUnavailable('Live profiles require explicit scope, scope/run caps and reviewed rate card')
    from .settings import rate_card_from_config
    budget_limits_from_environment(env)
    return rate_card_from_config(env['RAIL_MODEL_RATE_CARD'],profile=profile)


def main(argv=None, *, profiles=None, probes=None):
    parser = argparse.ArgumentParser(prog='railway_engine models')
    sub = parser.add_subparsers(dest='command',required=True)
    qualification = sub.add_parser('qualify')
    qualification.add_argument('--profiles',default='course,hosted')
    qualification.add_argument('--out',type=Path,required=True)
    qualification.add_argument('--checks',default=','.join(CASES))
    qualification.add_argument('--live',action='store_true')
    qualification.add_argument('--workspace-id')
    qualification.add_argument('--agent-run-id')
    from .completion import add_commands, maintenance
    add_commands(sub)
    args = parser.parse_args(argv)
    if args.command in ('pending','reconcile'):
        return maintenance(args)
    names = args.profiles.split(',')
    if any(name not in ('course','hosted') for name in names):
        parser.error('Only course and hosted are enabled')
    cases=args.checks.split(',')
    if any(case not in CASES for case in cases) or len(cases)!=len(set(cases)):
        parser.error('Invalid qualification checks')
    if args.live and (len(names)!=1 or not args.workspace_id or not args.agent_run_id):
        parser.error('Live qualification requires one profile, workspace and admitted agent run')
    if args.live and not set((*CRITICAL,'repeat_prefix')).issubset(cases):
        parser.error('Live qualification requires named/forced tools, usage and repeated-prefix probes')
    args.out.mkdir(parents=True,exist_ok=True)
    verified = True
    with ExitStack() as stack:
        for name in names:
            profile = (profiles or {}).get(name,Profile(name,'unconfigured','unconfigured',None))
            probe=(probes or {}).get(name)
            if args.live:
                import psycopg
                from .gateway import Gateway
                from .ledger import PostgresLedger
                from railway_engine.runtime.loop.host import ModelStorage
                settings=load_settings()
                profile=resolve_profile(profile_name=name)
                if not profile.api_key or not profile.base_url or not profile.model_id:
                    raise ModelUnavailable('Selected profile is not configured')
                db=stack.enter_context(psycopg.connect(os.environ['RAIL_API_DATABASE_URL'],autocommit=True,
                    connect_timeout=3,options='-c statement_timeout=3000 -c lock_timeout=3000'))
                if db.execute('SELECT rolsuper FROM pg_roles WHERE rolname=current_user').fetchone()[0]:
                    raise ModelUnavailable('Qualification requires a non-superuser connection')
                require_live_configuration(profile)
                gateway=Gateway(PostgresLedger(os.environ['RAIL_API_DATABASE_URL']),ModelStorage(os.environ['RAIL_RAW_ROOT'],db,mount_marker=os.environ.get('RAIL_EXTERNAL_DRIVE_MARKER')),
                    settings,profile,workspace_id=args.workspace_id,source_id=os.environ['RAIL_MODEL_SOURCE_ID'],
                    budget_limits=budget_limits_from_environment())
                probe=GatewayProbe(gateway,{'kind':'agent','agent_run_id':args.agent_run_id},deadline=time.monotonic()+120,max_output_tokens=1024)
            record = qualify(profile,probe,cases=cases,fail_fast=args.live)
            ok = all(record['outcomes'].get(k) is True for k in ('named_tool_choice','forced_final','forced_route'))
            if args.live:
                ok &= all(record['outcomes'].get(k) is True for k in cases)
                record.update(workspace_id=args.workspace_id,budget_scope=os.environ['RAIL_MODEL_BUDGET_SCOPE'])
            target=args.out/f'{name}.json'
            if not ok and (args.live or target.exists()):
                target=args.out/f'{name}.failed-{uuid4().hex}.json'
            temporary=target.with_name(target.name+'.'+uuid4().hex+'.tmp')
            try:
                temporary.write_text(json.dumps(record,indent=2)+'\n')
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)
            verified &= ok
    # Host composition supplies ledger-backed probes; absence is an explicit gap.
    return 0 if verified else 2


COMMANDS = {'models':main}

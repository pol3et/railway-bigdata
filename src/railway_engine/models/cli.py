"""Component entry point for P's command loader; runnable independently too."""
import argparse
import json
import os
import time
from contextlib import ExitStack
from pathlib import Path

from .qualification import qualify, GatewayProbe, CASES
from .settings import Profile, ModelUnavailable, profile_from_environment, load_settings, budget_limits_from_environment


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
    if args.live and (names!=['hosted'] or not args.workspace_id or not args.agent_run_id):
        parser.error('Live qualification requires hosted profile, workspace and admitted agent run')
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
                profile=profile_from_environment('hosted',settings=settings)
                if not profile.api_key or not profile.base_url or not profile.model_id:
                    raise ModelUnavailable('Hosted profile is not configured')
                db=stack.enter_context(psycopg.connect(os.environ['RAIL_API_DATABASE_URL'],autocommit=True,
                    connect_timeout=3,options='-c statement_timeout=3000 -c lock_timeout=3000'))
                if db.execute('SELECT rolsuper FROM pg_roles WHERE rolname=current_user').fetchone()[0]:
                    raise ModelUnavailable('Qualification requires a non-superuser connection')
                # Conservative byte limit below Luna's 272K short-context threshold;
                # concurrency 1 is a local limit, never an account-capacity claim.
                profile.capabilities.update(input_token_upper_bound=262144,concurrency=1)
                gateway=Gateway(PostgresLedger(os.environ['RAIL_API_DATABASE_URL']),ModelStorage(os.environ['RAIL_RAW_ROOT'],db),
                    settings,profile,workspace_id=args.workspace_id,source_id=os.environ['RAIL_MODEL_SOURCE_ID'],
                    budget_limits=budget_limits_from_environment())
                probe=GatewayProbe(gateway,{'kind':'agent','agent_run_id':args.agent_run_id},deadline=time.monotonic()+120,max_output_tokens=1024)
            record = qualify(profile,probe,cases=cases,fail_fast=args.live)
            if args.live:
                record['outcomes'].update(input_token_upper_bound=262144,concurrency=1)
            (args.out/f'{name}.json').write_text(json.dumps(record,indent=2)+'\n')
            verified &= all(record['outcomes'].get(k) is True for k in ('named_tool_choice','forced_final','forced_route'))
            if args.live:
                verified &= all(record['outcomes'].get(k) is True for k in cases)
    # Host composition supplies ledger-backed probes; absence is an explicit gap.
    return 0 if verified else 2


COMMANDS = {'models':main}

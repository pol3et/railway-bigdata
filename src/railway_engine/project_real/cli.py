"""Resumable preparation; issuance never imports a person's decision."""
import argparse
import json
from pathlib import Path
import sys
import os
import time
from uuid import UUID, uuid4
import psycopg
from railway_engine.models.settings import ModelUnavailable
from .selection import PrerequisiteMissing, inventory, read_config
from .packet import atomic_json


def execute(command, config, out):
    from railway_engine.storage import Storage
    from .selection import select
    from .identity import publish_identity
    required = ('RAIL_USER_ID', 'RAIL_WORKSPACE_ID', 'RAIL_RAW_ROOT',
                'RAIL_MIGRATOR_DATABASE_URL' if command == 'publish' else 'RAIL_DATABASE_URL')
    if any(not os.environ.get(k) for k in required):
        raise PrerequisiteMissing('Required runtime environment: '+', '.join(required))
    actor, workspace = os.environ['RAIL_USER_ID'], os.environ['RAIL_WORKSPACE_ID']
    if command == 'publish':
        with psycopg.connect(os.environ['RAIL_MIGRATOR_DATABASE_URL'], autocommit=True) as db:
            storage = Storage(os.environ['RAIL_RAW_ROOT'], db)
            selected = select(config, connection=db, storage=storage, cancel=None, deadline=time.monotonic()+900)
            identity = publish_identity(selected, connection=db, storage=storage, actor_id=actor,
                                        workspace_id=workspace, cancel=None, deadline=time.monotonic()+60)
            atomic_json(out/'selection.json', selected)
            atomic_json(out/'publication.json', identity)
        return
    selected = json.loads((out/'selection.json').read_text())
    identity = json.loads((out/'publication.json').read_text())
    if selected['assignee'] != config['assignee'] or identity['workspace_id'] != workspace or identity['actor_id'] != actor:
        raise ValueError('Preparation context differs')
    if command in ('extract', 'worker'):
        from .claims import extract
        from .worker import configured_worker
        from railway_engine.jobs.runner import Jobs, JobContext
        from railway_engine.models.composition import resolve_profile, selected_profile_name
        from railway_engine.models.settings import budget_limits_from_environment
        if selected_profile_name() != 'hosted':
            raise PrerequisiteMissing('Course qualification is outside this lane; hosted luna low required')
        profile = resolve_profile(profile_name='hosted')
        limits = budget_limits_from_environment()
        if profile.model_id != 'gpt-6-luna' or profile.reasoning_effort != 'low' or limits['budget_scope'] != 'b-project-real':
            raise PrerequisiteMissing('Lane requires luna low and the cumulative b-project-real budget scope')
        news = json.loads(Path(os.environ['RAIL_NEWS_CONFIG']).read_text())
        context = JobContext(UUID(workspace), uuid4(), UUID(actor))
        dsn = os.environ['RAIL_JOB_DATABASE_URL']
        if command == 'worker':
            with configured_worker(dsn, context=context, model=profile.model_id) as worker:
                atomic_json(out/'worker.json', dict(worked=worker.run_once(), budget=limits))
        with psycopg.connect(os.environ['RAIL_ADMIN_RO_DATABASE_URL'], autocommit=True) as reader, psycopg.connect(os.environ['RAIL_DATABASE_URL'], autocommit=True) as db:
            result = extract(selected, jobs=Jobs(dsn), reader=reader, storage=Storage(os.environ['RAIL_RAW_ROOT'], db),
                context=context, model=profile.model_id, prompt_version=news['prompt_version'], cancel=None, deadline=time.monotonic()+60)
            atomic_json(out/'claim-job.json', result)
        if command == 'worker' and result['status'] != 'succeeded':
            raise PrerequisiteMissing('Claim job did not succeed; inspect durable job and model ledgers before retry')
        return
    from railway_engine.review import Review
    from railway_engine.db.time import CanonicalWriter
    from .packet import packet
    from railway_engine.models import Gateway, PostgresLedger, load_settings
    from railway_engine.models.composition import resolve_profile, selected_profile_name
    from railway_engine.models.settings import budget_limits_from_environment
    with psycopg.connect(os.environ['RAIL_DATABASE_URL'], autocommit=True) as db, psycopg.connect(os.environ['RAIL_PROJECT_WRITER_DATABASE_URL'], autocommit=True) as writer:
        news = json.loads(Path(os.environ['RAIL_NEWS_CONFIG']).read_text())
        gateway = Gateway(PostgresLedger(os.environ['RAIL_DATABASE_URL']),
            Storage(os.environ['RAIL_RAW_ROOT'], db), load_settings(),
            resolve_profile(profile_name=selected_profile_name()), workspace_id=workspace,
            source_id=news['model_source_id'], budget_limits=budget_limits_from_environment())
        result = packet(selected, identity, json.loads((out/'claim-job.json').read_text()),
            review=Review(db, actor_id=actor, workspace_id=workspace), writer=CanonicalWriter(writer),
            storage=Storage(os.environ['RAIL_RAW_ROOT'], writer), out=Path(config['output_dir']),
            translation_gateway=gateway)
        atomic_json(out/'packet.json', result)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='project_real')
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('inventory', 'publish', 'extract', 'worker', 'packet'):
        p = commands.add_parser(name)
        p.add_argument('--config', required=True)
        p.add_argument('--out', required=True)
        if name == 'worker':
            p.add_argument('--once', required=True, action='store_true')
    args = parser.parse_args(argv)
    try:
        config = read_config(args.config)
    except FileNotFoundError:
        print('Project configuration is missing', file=sys.stderr)
        return 78
    except (ValueError, OSError, KeyError, TypeError):
        print('Invalid project configuration', file=sys.stderr)
        return 78
    out = Path(args.out)
    if not out.is_absolute():
        print('Absolute output path required', file=sys.stderr)
        return 78
    try:
        out.mkdir(parents=True, exist_ok=True)
        if args.command == 'inventory':
            atomic_json(out/'source-inventory.json', inventory(config))
        else:
            execute(args.command, config, out)
        atomic_json(out/'status.json', dict(schema_version=1, status='succeeded', command=args.command, real_tasks_completed=0))
        return 0
    except (PrerequisiteMissing, ModelUnavailable) as exc:
        state = dict(schema_version=1, status='blocked', reason=str(exc),
                     command=args.command, real_tasks_completed=0)
    except (ValueError, OSError, KeyError, TypeError, psycopg.Error):
        state = dict(schema_version=1, status='blocked', reason='Invalid or unavailable source',
                     command=args.command, real_tasks_completed=0)
    atomic_json(out/'status.json', state)
    print(json.dumps(state))
    return 2

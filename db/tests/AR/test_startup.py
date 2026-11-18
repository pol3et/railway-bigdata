"""Offline startup-to-project proof; real admission, gateway, ledger and SQL.

Only provider responses and the private tool HTTP hop are replaced. Hosted
identity here is synthetic and is never evidence of live model quality.
"""
import asyncio
import json
import os
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

from railway_engine.api.stream import bootstrap
from railway_engine.api.stream.store import Store
from railway_engine.models.composition import identity_sha256, resolve_profile, scripted_profile
from railway_engine.models.transport import HTTPTransport
from railway_engine.review.project.service import prepare
from railway_engine.runtime.loop import ports
from railway_engine.runtime.loop.host import ask
from tests.engine.AR.fixtures import project_fixture, accept_bundle
from tests.engine.AR.system import ProjectModel
from tests.engine.RL.support import LocalPorts


class ProjectProvider:
    """Explicit project scenario, including the real startup's probe responses."""
    def __init__(self, project):
        self.model = ProjectModel(project)
        self.routes = 0

    def __call__(self, profile, payload, **bounds):
        tools = payload.get('tools', [])
        choice = payload.get('tool_choice', {})
        name = choice.get('name') if isinstance(choice, dict) else None
        if name == 'route_decision':
            ids = tools[0]['parameters']['properties']['skill_id']['enum']
            skill = 'project-finding' if 'project-finding' in ids else 'statistics'
            self.routes += skill == 'project-finding'
            arguments = dict(skill_id=skill, second_choice=None, lookups=[])
        elif name == 'summary_draft':
            from railway_engine.runtime.loop.summary import qualification_draft
            arguments = qualification_draft()
        elif tools and tools[0]['parameters'].get('required') == ['ok']:
            arguments = {'ok': True}
        elif any(tool['name'] == 'submit_plan' for tool in tools):
            # The startup now qualifies planning as well as routing (#136).
            # Supply a real strict Ask through the same offline provider seam.
            from railway_engine.ask.wire import encode_ask
            from tests.engine.AP.fixtures import ask
            value = ask()
            value.update(geos=[{'id': 'HU', 'from': {'heard': 'Hungary'}}], steps=[],
                         period={'from': '2010', 'to': '2014', 'origin': {'heard': '2010 to 2014'}},
                         outputs=[{'show': 'series'}])
            name, arguments = 'submit_plan', dict(ask=encode_ask(value), patch=None, base_ref=None)
        elif not tools:
            name, arguments = None, None
        else:
            messages = [dict(role='tool', content=item['output'])
                        for item in payload['input'] if item.get('type') == 'function_call_output']
            return self.receipt(self.model.complete('analyst', messages))
        reply = dict(tool_call=dict(name=name, arguments=arguments, call_id=str(uuid4()))) if name else {}
        return self.receipt(reply)

    @staticmethod
    def receipt(reply):
        return reply | dict(output='ok', usage=dict(input=3, output=2, cached=0, cache_write=0, reasoning=0),
                            provider_request_id='synthetic-' + uuid4().hex, ttft=None)


@pytest.fixture
def project_runtime(db, tmp_path, monkeypatch):
    f = project_fixture(db, tmp_path)
    bundle = prepare(f['review'], f['spec'])
    accept_bundle(f, bundle['bundle'])
    db.commit()
    raw = os.environ['RAIL_RAW_ROOT']
    for key in tuple(os.environ):
        if key.startswith('RAIL_') and key not in ('RAIL_TEST_DATABASE_URL', 'RAIL_TEST_LANE'):
            monkeypatch.delenv(key)
    # Separate inherited capability sets, exactly as the startup provisions.
    capabilities = {
        'API': ('app_rw', 'rail_agent_writer', 'rail_result_reader'),
        'EVIDENCE': ('rail_stats_reader', 'rail_catalog_reader', 'rail_record_reader', 'rail_document_reader',
                     'rail_result_reader', 'rail_result_writer', 'rail_step_runner'),
        'WORKSPACE': ('rail_widget_writer', 'rail_result_reader', 'rail_step_runner'),
    }
    roles, dsns = [], {}
    try:
        for kind, grants in capabilities.items():
            role = 'ar_start_' + uuid4().hex
            db.execute(sql.SQL('CREATE ROLE {} NOLOGIN INHERIT').format(sql.Identifier(role)))
            roles.append(role)
            for grant in grants:
                db.execute(sql.SQL('GRANT {} TO {}').format(sql.Identifier(grant), sql.Identifier(role)))
            dsns[kind] = make_conninfo(db.info.dsn, options='-c role=' + role)
        db.commit()
        original_connect = psycopg.connect
        def connect(dsn='', **kwargs):
            if dsn in dsns.values():
                role_options = psycopg.conninfo.conninfo_to_dict(dsn)['options']
                kwargs['options'] = kwargs.get('options', '') + ' ' + role_options
            return original_connect(dsn, **kwargs)
        monkeypatch.setattr(psycopg, 'connect', connect)
        workspace = str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0])
        user = str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0])
        source = str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
        db.commit()
        env = {f'RAIL_{kind}_DATABASE_URL': dsn for kind, dsn in dsns.items()}
        env.update(RAIL_RAW_ROOT=raw, RAIL_MODEL_SOURCE_ID=source,
                   RAIL_DEMO_WORKSPACE_ID=workspace, RAIL_DEMO_USER_ID=user,
                   RAIL_MODEL_BUDGET_SCOPE='ar-start-' + uuid4().hex,
                   RAIL_MODEL_SCOPE_CAP_MICRO_USD='20000', RAIL_MODEL_RUN_CAP_MICRO_USD='10000')
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        provider = ProjectProvider(f['project'])
        monkeypatch.setattr(HTTPTransport, '__call__', lambda self, *a, **kw: provider(*a, **kw))
        monkeypatch.setattr(ports, 'Ports', LocalPorts)
        yield f, provider, dsns, workspace, user
    finally:
        db.rollback()
        for role in reversed(roles):
            db.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(role)))
        db.commit()


@pytest.mark.parametrize('profile_name', ['scripted', 'hosted'])
@pytest.mark.parametrize('stale', [False, True], ids=['current', 'stale-route-schema'])
def test_startup_qualification_and_project_dispatch(project_runtime, db, tmp_path, monkeypatch, profile_name, stale):
    f, provider, dsns, workspace, user = project_runtime
    monkeypatch.setenv('RAIL_MODEL_PROFILE', profile_name)
    if profile_name == 'hosted':
        monkeypatch.setenv('RAIL_HOSTED_API_KEY', 'synthetic-no-network')
        monkeypatch.setenv('RAIL_HOSTED_SERVER_REVISION', 'synthetic/1')
        monkeypatch.setenv('RAIL_HOSTED_TEMPLATE_REVISION', 'synthetic/1')
    profile = scripted_profile() if profile_name == 'scripted' else resolve_profile()
    rate = dict(provider_profile=profile.name, model_id=profile.model_id, version='ar-' + uuid4().hex,
                input_micro_usd_per_million=1000, cached_micro_usd_per_million=1000,
                cache_write_micro_usd_per_million=1000, output_micro_usd_per_million=1000,
                source_note='Synthetic AR wire; no external provider', valid_from='2026-01-01')
    keys = list(rate)
    db.execute(sql.SQL('INSERT INTO ops.rate_card({}) VALUES({})').format(
        sql.SQL(',').join(map(sql.Identifier, keys)), sql.SQL(',').join(sql.Placeholder() for _ in keys)), list(rate.values()))
    db.commit()
    ratefile = tmp_path / 'rate.json'
    ratefile.write_text(json.dumps(rate | {'verified_on': '2026-11-18'}))
    monkeypatch.setenv('RAIL_MODEL_RATE_CARD', str(ratefile))
    qualification = tmp_path / 'hosted.json'
    monkeypatch.setenv('RAIL_MODEL_QUALIFICATION', str(qualification))
    if profile_name == 'scripted':
        qualification.write_text(json.dumps(bootstrap.scripted_qualification()))
    else:
        # Execute the actual dev-startup qualification and its ledger settlement.
        monkeypatch.setenv('RAIL_QUALIFICATION_PREFLIGHT', identity_sha256(profile))
        bootstrap.qualify_model()
    record = json.loads(qualification.read_text())
    assert record['outcomes']['forced_plan'] is True
    assert record['outcomes']['forced_summary'] is True
    if stale:
        record['routing_schema_sha256'] = '0' * 64
        qualification.write_text(json.dumps(record))

    store = Store(dsns['API'], dsns['API'], workspace, user)
    boot = store.bootstrap(dict(client_request_id=str(uuid4()), title='Synthetic project startup proof'))
    ctx = dict(workspace_id=workspace, user_id=user, conversation_id=boot['conversation_id'])
    question = "What do accepted sources report about " + f['name'] + "'s cost?"
    with psycopg.connect(dsns['API'], autocommit=True) as api:
        result = asyncio.run(ask(api, ctx, question, str(uuid4())))
    terminal = result['events'][-1]['data']
    calls = db.execute('SELECT role_label FROM ops.model_call WHERE agent_run_id=%s ORDER BY created_at',
                       (result['run_id'],)).fetchall()
    if stale:
        assert terminal['finish_reason'] == 'MODEL_UNQUALIFIED', result['events']
        assert calls == [] and provider.routes == provider.model.calls == 0
        assert not any(e['type'] == 'data-widget' for e in result['events'])
    else:
        assert terminal['status'] == 'completed', result['events']
        assert provider.routes == 1 and provider.model.calls == 4
        assert calls == [('router',)] + [('analyst',)] * 4
        selected = db.execute('SELECT route_plans FROM conv.agent_run WHERE id=%s', (result['run_id'],)).fetchone()[0]
        assert selected[0]['skill_id'] == 'project-finding'
        assert selected[0]['selected_by'] == 'model'
        answer = next(e['data'] for e in result['events'] if e['type'] == 'data-answer')
        assert answer['claims'] and any(e['type'] == 'data-widget' for e in result['events'])

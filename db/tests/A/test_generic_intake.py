"""PR3 release gate: synthetic config through real capture, jobs and publication."""
from copy import deepcopy
from io import BytesIO
from uuid import uuid4
from datetime import datetime, UTC, timedelta

import pytest
from psycopg.types.json import Jsonb

from tests.engine.A.test_recipes import package, FIXTURE


def setup(db, tmp_path, p=None):
    from railway_engine.acquisition.stats.intake import prepare_recipe
    from railway_engine.acquisition.stats.recipes import validate_package
    from railway_engine.acquisition.stats.service import register_processor
    from railway_engine.storage import Storage
    recipe, profile, _ = validate_package(p or package())
    prepare_recipe(db, recipe)
    register_processor(db)
    marker = tmp_path / 'README.md'
    marker.write_text('Synthetic fixture drive')
    root = tmp_path / 'raw'
    root.mkdir()
    store = Storage(root, db, mount_marker=marker)
    actor = dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0]), user_id=None)
    return store, recipe, profile, actor


def snapshot(db):
    return {table: db.execute('SELECT to_jsonb(t) FROM ' + table + ' t ORDER BY to_jsonb(t)::text').fetchall()
            for table in ('core.dataset', 'stats.series', 'core.edition', 'core.reading', 'core.record',
                          'stats.observation', 'stats.edition_observation', 'raw.evidence')}


def saved_targets(db):
    """Persist real run evidence so the SQL authorization path supplies bindings."""
    from tests.engine.SV.conftest import sql_call
    c = dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),
             user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]))
    boot = sql_call(db, 'stream_bootstrap', c, dict(client_request_id=str(uuid4()), title='PR3 synthetic evidence'))
    c['conversation_id'] = boot['conversation_id']
    req = dict(conversation_id=c['conversation_id'], client_request_id=str(uuid4()),
               message=dict(id=str(uuid4()), text='PR3 fixture'), selection=[], answer_to=None, report_id=boot['report_id'])
    c = sql_call(db, 'stream_admit', c, req, datetime.now(UTC) + timedelta(seconds=45))['context']
    ids = [row[0] for row in db.execute("SELECT id FROM core.record WHERE kind='observation'")]
    captures = db.execute('SELECT agent_v.record_captures(%s::uuid[])', (ids,)).fetchone()[0]
    db.execute("""INSERT INTO serve.derived_result(workspace_id,handle,conversation_id,agent_run_id,kind,normalised_args,
        source_asof,source_time_basis,system_asof,engine,engine_version,status,output,render_tables,row_count,input_manifest_digest,output_digest)
        VALUES(%s,%s,%s,%s,'stats_query','{}',now(),'captured_at',now(),'postgres','pr3-fixture','success','{}',%s,%s,%s,%s)""",
        (c['workspace_id'], 'h_' + uuid4().hex, c['conversation_id'], c['agent_run_id'],
         Jsonb(dict(captures=captures)), len(captures), '0' * 64, '1' * 64))
    sql_call(db, 'stream_finish', c, dict(data=dict(status='completed', finish_reason='test', widget_ids=[],
             latency_ms=0, first_widget_ms=None, spend_micros=0, budget='settled')))
    return c, [sql_call(db, 'stream_source_target', c, c['agent_run_id'],
                      *(cap[k] for k in ('evidence_id', 'edition_id', 'reading_id', 'fetch_id'))) for cap in captures]


def test_config_only_capture_job_publish_window_and_replay(db, database, tmp_path, monkeypatch):
    from railway_engine.acquisition.stats.intake import acquire_recipe, import_manifest
    from railway_engine.acquisition.stats.recipes import media_policy
    from railway_engine.acquisition.gateway import FetchGateway
    from db.tests.R.test_gateway import Transport
    from railway_engine.acquisition.stats.jobs import stats_parse
    from railway_engine.jobs import Jobs, JobContext
    from railway_engine.jobs.worker import HandlerContext
    from railway_engine.storage import Storage
    from railway_engine.api.evidence.statistics import decode_resolved

    store, recipe, profile, actor = setup(db, tmp_path)
    db.commit()
    transport = Transport([
        ('https://statistics.example.invalid/robots.txt', 200, {'content-type': 'text/plain'}, b'User-agent: *\nAllow: /\n'),
        (recipe.discover()[0]['url'], 200, {'content-type': 'application/octet-stream'}, (FIXTURE / 'data.csv').read_bytes()),
    ])
    gateway = FetchGateway(store, transport=transport, resolver=lambda *_: ['93.184.216.34'], media_policy=media_policy([recipe]))
    result = acquire_recipe(db, store, gateway, recipe, profile, actor_context=actor)
    assert result['record_count'] == 2
    assert len(transport.requests) == 2
    assert db.execute('SELECT completeness FROM core.edition').fetchone()[0] == 'partial'
    before = snapshot(db)
    db.commit()
    monkeypatch.setattr('railway_engine.acquisition.stats.jobs.open_store',
                        lambda c: Storage(store.root, c, mount_marker=tmp_path / 'README.md'))
    # A restarted worker needs only the retained manifest, not today's profile files.
    from railway_engine.acquisition.stats import registry
    monkeypatch.setattr(registry, 'PROFILES', registry.ProfileRegistry([]))
    jobs = Jobs(database, backend='thin-ledger')
    request = JobContext(actor['workspace_id'], uuid4())
    payload = result['continuation']['payload']
    run = jobs.submit('acq.stats_parse@1', payload, 'scheduled', context=request)
    claim = jobs.claim('generic-statistics-test', lanes=['cpu'], queue_keys=['cpu'])
    replay = stats_parse(HandlerContext(jobs, claim), payload)
    assert replay['reading_id'] == result['reading_id']
    assert jobs.wait(run['run_id'], 0, context=request)['status'] == 'succeeded'
    assert snapshot(db) == before

    context, targets = saved_targets(db)
    assert len(targets) == 2
    for resolved in targets:
        assert resolved['statistics_binding']['manifest']['recipe']['settings']['profile_digest'] == profile.full_digest
        with db.transaction(force_rollback=True):
            db.execute('SET LOCAL ROLE rail_record_reader')
            window = decode_resolved(resolved, dict(rows_before=0, rows_after=0, columns=[]), db, str(store.root),
                                     str(tmp_path / 'README.md'), context)['window']
            assert window['rows'][0][window['focus']['c']] in ('1 234,500', ':')
    # Generic local import does not accept catalogue proposals. A new capture may
    # have a new clock; unchanged reading and facts must retain theirs.
    imported = import_manifest(db, store, result['manifest'], actor_context=actor)
    assert imported['reading_id'] == result['reading_id']
    assert snapshot(db) == before
    assert import_manifest(db, store, result['manifest'], actor_context=actor)['reading_id'] == result['reading_id']
    assert snapshot(db) == before


def test_import_drift_pauses_source_without_partial_publication(db, tmp_path):
    from railway_engine.acquisition.stats.intake import import_manifest
    import hashlib
    p = package()
    p['recipe']['source']['home_url'] = 'https://publisher.example.invalid/'
    store, recipe, profile, actor = setup(db, tmp_path, p)
    data = (FIXTURE / 'data.csv').read_bytes().replace(b'Count;', b'Changed;')
    p['captures'][0].update(sha256=hashlib.sha256(data).hexdigest(), byte_count=len(data))
    store.put(BytesIO(data), dict(source_id=recipe.config['source']['source_id'], artifact_class='publisher_response',
              durability='original', retention_class='original', run_id=None, media_type='text/csv'))
    with pytest.raises(ValueError, match='schema changed'):
        import_manifest(db, store, p, actor_context=actor)
    assert db.execute('SELECT count(*) FROM core.reading').fetchone()[0] == 0
    assert db.execute('SELECT count(*) FROM raw.fetch').fetchone()[0] == 0
    assert db.execute("SELECT pause_reason FROM ops.host_budget WHERE host_key='statistics.example.invalid'").fetchone()[0] == 'SOURCE_SCHEMA_CHANGED'


def test_shared_bytes_resolve_for_each_authorized_source(db, tmp_path):
    from railway_engine.acquisition.stats.intake import import_manifest, prepare_recipe
    from railway_engine.acquisition.stats.recipes import validate_package
    from railway_engine.api.evidence.statistics import decode_resolved
    store, recipe, profile, actor = setup(db, tmp_path)
    p = package()
    store.put(BytesIO((FIXTURE / 'data.csv').read_bytes()), dict(source_id=recipe.config['source']['source_id'],
              artifact_class='publisher_response', durability='original', retention_class='original', run_id=None, media_type='text/csv'))
    # The real acquisition writer role can import, without source-admin powers.
    with db.transaction():
        db.execute('SET LOCAL ROLE acq_writer')
        import_manifest(db, store, p, actor_context=actor)
        db.execute('RESET ROLE')
    p['recipe']['source'].update(source_id=str(uuid4()), source_key='second-synthetic-stations')
    second, _, _ = validate_package(p)
    prepare_recipe(db, second)
    import_manifest(db, store, p, actor_context=actor)
    context, targets = saved_targets(db)
    assert len(targets) == 4
    assert len({r['statistics_binding']['source_id'] for r in targets}) == 2
    assert len({r['artifact']['source_id'] for r in targets}) == 1
    for resolved in targets:
        assert decode_resolved(resolved, dict(rows_before=0, rows_after=0, columns=[]), db, str(store.root),
                               str(tmp_path / 'README.md'), context)['window'] is not None


def test_locked_sdmx_recipe_job_replay_uses_declared_metadata_roles(db, database, tmp_path, monkeypatch):
    import hashlib
    from railway_engine.acquisition.stats.registry import get_profile
    from railway_engine.acquisition.stats.intake import import_manifest
    from railway_engine.acquisition.stats.jobs import stats_parse
    from railway_engine.jobs import Jobs, JobContext
    from railway_engine.jobs.worker import HandlerContext
    from railway_engine.storage import Storage
    from tests.engine.A.oracle import MANIFEST, metadata
    p = package()
    profile = get_profile('rail_pa_total')
    p['profile'] = profile.config
    p['recipe'].update(dataset='rail_pa_total', profile_digest=profile.full_digest, completeness='global-period-axis',
                       sdmx=dict(dataflow=dict(agency='ESTAT', id='RAIL_PA_TOTAL', version='1.0'),
                                 structure=dict(agency='ESTAT', id='RAIL_PA_TOTAL', version='60.0')))
    p['recipe']['requests'][0]['item_key'] = 'rail_pa_total:data'
    raw = metadata(next(e for e in MANIFEST['metadata'] if e['item_key'] == 'rail_pa_total:structure'))
    sha = hashlib.sha256(raw).hexdigest()
    p['recipe']['requests'].append(dict(item_key='rail_pa_total:structure', role='structure',
        url='https://statistics.example.invalid/structure.xml', params={}, media_types=['application/xml'], sha256=sha))
    contents = {'rail_pa_total:data': (FIXTURE.parent / 'annual.csv').read_bytes(), 'rail_pa_total:structure': raw}
    p['captures'] = [dict(item_key=key, sha256=hashlib.sha256(data).hexdigest(), byte_count=len(data),
                         media_type='text/csv' if key.endswith(':data') else 'application/xml') for key, data in contents.items()]
    store, recipe, _, actor = setup(db, tmp_path, p)
    for c in p['captures']:
        store.put(BytesIO(contents[c['item_key']]), dict(source_id=recipe.config['source']['source_id'],
                  artifact_class='publisher_response', durability='original', retention_class='original', run_id=None, media_type=c['media_type']))
    result = import_manifest(db, store, p, actor_context=actor)
    before = snapshot(db)
    db.commit()
    monkeypatch.setattr('railway_engine.acquisition.stats.jobs.open_store', lambda c: Storage(store.root, c, mount_marker=tmp_path / 'README.md'))
    jobs = Jobs(database, backend='thin-ledger')
    request = JobContext(actor['workspace_id'], uuid4())
    payload = result['continuation']['payload']
    jobs.submit('acq.stats_parse@1', payload, 'scheduled', context=request)
    claim = jobs.claim('locked-recipe-replay', lanes=['cpu'], queue_keys=['cpu'])
    assert stats_parse(HandlerContext(jobs, claim), payload)['reading_id'] == result['reading_id']
    assert snapshot(db) == before


def test_import_preflight_and_revised_profile_publication(db, tmp_path):
    from railway_engine.acquisition.stats.intake import import_manifest
    from railway_engine.acquisition.stats.registry import Profile
    store, recipe, profile, actor = setup(db, tmp_path)
    p = package()
    store.put(BytesIO((FIXTURE / 'data.csv').read_bytes()), dict(source_id=recipe.config['source']['source_id'],
              artifact_class='publisher_response', durability='original', retention_class='original', run_id=None, media_type='text/csv'))
    first = import_manifest(db, store, p, actor_context=actor)
    before = snapshot(db)
    invalid = deepcopy(p)
    invalid['captures'][0]['sha256'] = 'f' * 64
    with pytest.raises((ValueError, OSError)): import_manifest(db, store, invalid, actor_context=actor)
    assert snapshot(db) == before
    revised = deepcopy(p)
    revised['profile']['numeric_locale'] = 'decimal-comma'
    revised['profile']['population_note'] = 'Revised reporting population'
    revised['recipe']['profile_digest'] = Profile.from_config(revised['profile']).full_digest
    second = import_manifest(db, store, revised, actor_context=actor)
    assert second['reading_id'] != first['reading_id']
    assert db.execute('SELECT count(*) FROM core.reading WHERE processor_version=%s', ('2',)).fetchone()[0] == 2
    assert db.execute('SELECT count(DISTINCT population_note) FROM stats.series').fetchone()[0] == 2
    # Old publication stays replayable after the revision.
    count = db.execute('SELECT count(*) FROM core.record').fetchone()[0]
    assert import_manifest(db, store, p, actor_context=actor)['reading_id'] == first['reading_id']
    assert db.execute('SELECT count(*) FROM core.record').fetchone()[0] == count

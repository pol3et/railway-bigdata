"""Admission must validate submitted identities without global discovery."""
from copy import deepcopy
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

from db.tests.TC.test_manifests import register
from railway_engine.runtime.routing.statistics import resolve_request
from railway_engine.tools.evidence.scoped import read_statistics, routing_candidates
from railway_engine.runtime.loop.statistics_snapshot import freeze_statistics
from railway_engine.tools.evidence.snapshot import load
from tests.engine.SS.fixtures import QUESTION, expiry


def prepared(db, ctx, question=QUESTION):
    return read_statistics(db, ctx, resolve_request(question, candidates=routing_candidates(db, ctx)))


def forbid_global_collectors(db):
    db.execute("""CREATE OR REPLACE FUNCTION serve._manifest_candidates(family text,source_asof timestamptz,system_asof timestamptz)
      RETURNS jsonb LANGUAGE plpgsql STABLE SET search_path=pg_catalog,pg_temp AS $$
      BEGIN RAISE EXCEPTION 'global collector was called'; END $$""")


def test_admission_never_calls_global_collectors(db, ctx):
    body = prepared(db, ctx)['manifest']
    forbid_global_collectors(db)
    assert len(register(db, ctx, body)) == 64


def test_preparation_pins_registered_inputs(db, ctx):
    body = prepared(db, ctx)['manifest']
    inputs = db.execute('SELECT DISTINCT input_manifest_sha FROM core.reading WHERE id=ANY(%s::uuid[])',
                        (body['readings'],)).fetchall()
    assert inputs and all(x[0] for x in inputs)
    assert set(body['representations']['input_manifests']) == {x[0] for x in inputs}
    assert body['representations']['document_manifests'] == []


def test_lookup_freezes_one_period(db, ctx):
    handle, scope = freeze_statistics(db, ctx, 'Passenger kilometres in Austria in 2014', expires_at=expiry())
    assert scope.recipe == 'lookup' and scope.period_from == scope.period_to == '2014'
    assert load(db, ctx, handle)['identity_manifest']['representations']['input_manifests']


@pytest.mark.parametrize('missing', ['readings', 'records', 'evidence', 'input_manifests'])
def test_incomplete_statistics_closure_is_refused(db, ctx, missing):
    body = prepared(db, ctx)['manifest']
    target = body if missing == 'readings' else body['representations']
    target[missing] = []
    with pytest.raises(psycopg.Error), db.transaction():
        register(db, ctx, body)
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0] == 0


@pytest.mark.parametrize('section', ['captures', 'readings', 'records', 'evidence', 'input_manifests', 'series'])
def test_forged_identity_is_refused(db, ctx, section):
    body = prepared(db, ctx)['manifest']
    if section == 'captures':
        body[section][0]['fetch_id'] = str(uuid4())
    elif section == 'readings':
        body[section].append(str(uuid4()))
    elif section == 'series':
        body['catalogue'][section].append(str(uuid4()))
    else:
        body['representations'].setdefault(section, []).append('f'*64 if section == 'input_manifests' else str(uuid4()))
    with pytest.raises(psycopg.Error), db.transaction():
        register(db, ctx, body)


def test_repeat_registration_and_conflicting_body(db, ctx):
    body = prepared(db, ctx)['manifest']
    sha = register(db, ctx, body)
    assert register(db, ctx, body) == sha
    changed = deepcopy(body)
    changed['captures'] = []
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        register(db, ctx, changed)


@pytest.mark.parametrize('role', ['rail_stats_reader', 'rail_document_reader', 'rail_result_reader'])
def test_reader_cannot_register_or_call_private_helpers(db, ctx, role):
    body = prepared(db, ctx)['manifest']
    with db.transaction():
        db.execute('SET LOCAL ROLE ' + role)
        for query, args in [
            ('SELECT serve.register_manifest(%s,%s)', (Jsonb(ctx), Jsonb(body))),
            ('SELECT serve._manifest_selected_candidates(%s,now(),now())', (Jsonb(body),)),
            ('SELECT serve._manifest_closure(%s)', (Jsonb(body),)),
        ]:
            with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                db.execute(query, args)


@pytest.mark.parametrize('identity', [dict(document_id=str(uuid4()), sha=None), {}])
def test_invented_document_manifest_is_refused(db, ctx, identity):
    body = prepared(db, ctx)['manifest']
    body['representations']['document_manifests'] = [identity]
    with pytest.raises(psycopg.Error), db.transaction():
        register(db, ctx, body)


@pytest.mark.parametrize('identical', [True, False])
def test_concurrent_registration_has_one_task_digest(db, ctx, identical):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    body = prepared(db, ctx)['manifest']
    other = deepcopy(body)
    if not identical:
        other['catalogue']['terms'] = other['catalogue']['terms'][1:]
    barrier = Barrier(2)
    def attempt(candidate):
        with psycopg.connect(db.info.dsn, autocommit=True) as conn:
            barrier.wait(timeout=10)
            try:
                return register(conn, ctx, candidate)
            except psycopg.Error as exc:
                return exc.sqlstate
    with ThreadPoolExecutor(2) as workers:
        results = list(workers.map(attempt, [body, other]))
    digests = {r for r in results if len(r) == 64}
    assert len(digests) == 1
    assert results[0] == results[1] if identical else '42501' in results
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest WHERE task_id=%s', (ctx['task_id'],)).fetchone()[0] == 1


def test_registration_inclusive_identity_and_utf8_byte_guards(db, ctx):
    body = prepared(db, ctx)['manifest']
    # At the cap admission reaches semantic validation (duplicate identities /
    # invalid selection keys); only cap+1 must fail at the 54000 bound guard.
    entries = db.execute('SELECT serve._manifest_entries(%s)', (Jsonb(body),)).fetchone()[0]
    for extra, code in [(0, '42501'), (1, '54000')]:
        candidate = deepcopy(body)
        candidate['catalogue']['series'] += [candidate['catalogue']['series'][0]] * (100000-entries+extra)
        with pytest.raises(psycopg.Error) as exc, db.transaction():
            register(db, ctx, candidate)
        assert exc.value.sqlstate == code
    candidate = body | {'selected_results': [dict(padding='')]}
    size = db.execute('SELECT octet_length(%s::jsonb::text)', (Jsonb(candidate),)).fetchone()[0]
    padding = 8388608-size
    candidate['selected_results'][0]['padding'] = 'é' * (padding//2) + 'x' * (padding%2)
    assert db.execute('SELECT octet_length(%s::jsonb::text)', (Jsonb(candidate),)).fetchone()[0] == 8388608
    for extra, code in [('', '22023'), ('x', '54000')]:
        candidate['selected_results'][0]['padding'] += extra
        with pytest.raises(psycopg.Error) as exc, db.transaction():
            register(db, ctx, candidate)
        assert exc.value.sqlstate == code


def test_empty_document_closure_does_not_scan_document_tables(db, ctx):
    body = prepared(db, ctx)['manifest']
    query = "SELECT relname,seq_scan,idx_scan FROM pg_stat_xact_user_tables WHERE schemaname='doc' ORDER BY relname"
    with db.transaction():
        before = db.execute(query).fetchall()
        db.execute('SELECT serve._manifest_closure(%s)', (Jsonb(body),))
        assert db.execute(query).fetchall() == before


@pytest.mark.parametrize('missing', [None, 'document_manifests', 'generation_input'])
def test_new_document_requires_publication_and_generation_inputs(db, missing):
    from db.tests.TC.conftest import Factory
    from db.tests.TC.test_manifests import body as all_candidates, document
    from tests.engine.TF.fixtures import context

    item = document(Factory(db))
    ctx = context(db)
    body = all_candidates(db, ctx)
    if missing is None:
        assert len(register(db, ctx, body)) == 64
        return
    if missing == 'document_manifests':
        body['representations'][missing] = []
    else:
        pin = db.execute("""SELECT g.body->>'input_manifest_sha' FROM doc.document d
          JOIN raw.manifest m ON m.sha256=d.generation_manifest_sha
          JOIN raw.manifest g ON g.sha256=m.body#>>'{families,chunks_embeddings}' WHERE d.id=%s""",
          (item['document_id'],)).fetchone()[0]
        assert pin in body['representations']['input_manifests']
        body['representations']['input_manifests'].remove(pin)
    with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
        register(db, ctx, body)

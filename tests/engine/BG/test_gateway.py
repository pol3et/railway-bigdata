"""Database guards first, then complete queued journeys."""
from copy import deepcopy
import pytest
from psycopg import errors
from railway_engine.jobs.worker import HandlerContext
from railway_engine.acquisition.stats.grouping import StatisticsGrouping
from .support import discovery


def test_u06_open_duplicate_is_same_receipt(setup, db):
    jobs, context, spec = setup
    claim, payload = discovery(setup)
    g = StatisticsGrouping(spec, spec['source_id'])
    with jobs.publication(claim) as connection:
        with HandlerContext(jobs, claim).writer(connection):
            args = (claim.run['id'], claim.worker, 'rail_pa_total', g.spec_digest)
            a = connection.execute('SELECT acq.open_stats_group(%s,%s,%s,%s) AS id', args).fetchone()['id']
            b = connection.execute('SELECT acq.open_stats_group(%s,%s,%s,%s) AS id', args).fetchone()['id']
            assert a == b
        jobs.complete(claim, {'discovered': 0}, connection=connection)
    assert db.execute('SELECT count(*) AS n FROM acq.stats_input_group').fetchone()['n'] == 1


@pytest.mark.parametrize('mode', ['digest', 'worker', 'expired', 'cancelled', 'dataset'])
def test_u09_u10_u11_u12_sql_guards(setup, db, mode):
    jobs, context, spec = setup
    claim, payload = discovery(setup)
    g = StatisticsGrouping(spec, spec['source_id'])
    with jobs.publication(claim) as connection:
        with HandlerContext(jobs, claim).writer(connection):
            args = [claim.run['id'], claim.worker, 'rail_pa_total', g.spec_digest]
            connection.execute('SELECT acq.open_stats_group(%s,%s,%s,%s)', args)
            if mode == 'digest': args[-1] = 'a' * 64
            if mode == 'worker': args[1] = 'other-worker'
            if mode == 'dataset': args[2] = 'wrong'
            if mode in ('expired', 'cancelled'):
                connection.execute('SET LOCAL ROLE job_runner')
                clause = "lease_expires_at=clock_timestamp()-interval '1 second'" if mode == 'expired' else 'cancel_requested=true'
                with connection.transaction(force_rollback=True):
                    connection.execute('UPDATE ops.run SET ' + clause + ' WHERE id=%s', (claim.run['id'],))
                    connection.execute('SET LOCAL ROLE acq_writer')
                    with pytest.raises(errors.CheckViolation, match='GROUP_LEASE_LOST'), connection.transaction():
                        connection.execute('SELECT acq.open_stats_group(%s,%s,%s,%s)', args)
                connection.execute('SET LOCAL ROLE acq_writer')
            else:
                with pytest.raises(errors.CheckViolation), connection.transaction():
                    connection.execute('SELECT acq.open_stats_group(%s,%s,%s,%s)', args)
        jobs.complete(claim, {'discovered': 0}, connection=connection)


def test_u16_no_direct_writes_or_reader_calls(db):
    with db.transaction(force_rollback=True):
        db.execute('SET LOCAL ROLE rail_stats_reader')
        with pytest.raises(errors.InsufficientPrivilege), db.transaction():
            db.execute("SELECT acq.open_stats_group(NULL,'worker','rail_pa_total',%s)", ('a' * 64,))
    with db.transaction(force_rollback=True):
        db.execute('SET LOCAL ROLE acq_writer')
        with pytest.raises(errors.InsufficientPrivilege), db.transaction():
            db.execute('DELETE FROM acq.stats_input_group')


def test_u25_manifest_prefix_and_repeat_migration(database_url, db):
    import json, subprocess
    from .support import ROOT
    from infra.containers.platform_ops import migrate
    old = json.loads(subprocess.check_output(['git', 'show', '8b1ed6d:contracts/migrations.json'], cwd=ROOT))['migrations']
    current = json.loads((ROOT / 'contracts/migrations.json').read_text())['migrations']
    assert current[:len(old)] == old
    assert [r['file'] for r in current[-2:]] == ['0043a_stats_input_groups.sql', '0043b_stats_group_visibility.sql']
    migrate(ROOT, database_url)
    assert db.execute("SELECT to_regclass('acq.stats_input_group') AS name").fetchone()['name']


from itertools import permutations
from railway_engine.jobs.worker import JobError
from .support import fixture_inputs


@pytest.mark.parametrize('order', list(permutations(('data','toc','structure'))))
def test_u01_u02_arrival_order_exact_data_handoff(chain, db, order):
    chain.start('arrival')
    results = chain.finish(order=order)
    group = chain.group()
    child = db.execute("SELECT payload FROM ops.run WHERE processor_key='acq.stats_parse@1'").fetchone()['payload']
    assert child['fetch_id'] == results['data']['fetch_id']
    assert child['input_manifest_sha'] == group['input_manifest_sha']
    assert group['sealed_at']
    assert 'fetch_id' not in results[order[-1]]['handoff']
    assert db.execute('SELECT count(*) AS n FROM core.reading').fetchone()['n'] == 1


@pytest.mark.parametrize('mode', ['omit', 'duplicate', 'url', 'window'])
def test_u27_discovery_graph_refused_atomically(chain, db, monkeypatch, mode):
    original = chain.adapter.discover
    def bad(*args):
        items = list(original(*args))
        if mode == 'omit': items.pop()
        if mode == 'duplicate': items.append(items[0])
        if mode == 'url': items[0] = items[0] | {'url':'https://example.org/wrong'}
        if mode == 'window': items[0] = items[0] | {'upstream_version':'different'}
        yield from items
    monkeypatch.setattr(chain.adapter, 'discover', bad)
    with pytest.raises(JobError, match='GROUP_SPEC_INVALID'):
        chain.start('bad-discovery')
    assert db.execute('SELECT count(*) AS n FROM acq.stats_input_group').fetchone()['n'] == 0
    assert db.execute("SELECT count(*) AS n FROM ops.run WHERE processor_key='acq.fetch@1'").fetchone()['n'] == 0


@pytest.mark.parametrize('status', [404, 410])
def test_u14_required_input_missing_fails(chain, db, status):
    chain.start('missing')
    with pytest.raises(JobError, match='GROUP_INPUT_MISSING'):
        chain.fetch('eurostat:toc', status=status)
    assert chain.group()['input_manifest_sha'] is None


def test_u26_shared_toc_last_pairs_two_datasets(chain, db):
    from .support import Chain
    from railway_engine.acquisition.stats.service import source_specs
    chain = Chain(db, chain.raw, chain.marker, source_specs()[0])
    chain.start('shared-toc')
    inputs = {d:fixture_inputs(d) for d in chain.spec['datasets']}
    data = {}
    for dataset, values in inputs.items():
        data[dataset] = chain.fetch(dataset + ':data', values['data'])['fetch_id']
        chain.fetch(dataset + ':structure', values['structure'])
    assert db.execute("SELECT count(*) AS n FROM ops.run WHERE processor_key='acq.stats_parse@1'").fetchone()['n'] == 0
    chain.fetch('eurostat:toc', b'<root>' + b''.join(v['toc'] for v in inputs.values()) + b'</root>')
    chain.settle()
    children = db.execute("SELECT payload FROM ops.run WHERE processor_key='acq.stats_parse@1'").fetchall()
    assert {r['payload']['parser_id']:r['payload']['fetch_id'] for r in children} == data

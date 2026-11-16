"""The frozen legacy batch and independently decoded candidate share identities."""
import io
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from uuid import NAMESPACE_URL, uuid5

import psycopg
import pytest
from psycopg import sql

from railway_engine.acquisition.stats import prepare_sources, register_processor, parse_bytes, publish_batch
from railway_engine.acquisition.stats.parser import VERSION
from railway_engine.db.time import CanonicalWriter
from railway_engine.documents.publication.lineage import register_capture_inputs
from railway_engine.storage import Storage
from tests.engine.A.oracle import MANIFEST, baseline, batch_bytes, canonical, capture, expected_bytes
from tests.engine.A.drift import CASES, changed_inputs

TABLES = ('core.dataset', 'stats.series', 'core.edition', 'core.edition_capture',
          'core.reading', 'raw.evidence', 'core.record', 'stats.observation',
          'stats.edition_observation')


def snapshot(db):
    # PostgreSQL JSON text retains numeric lexical scale; sort complete rows, including clocks/IDs.
    return canonical({table: sorted(r[0] for r in db.execute(sql.SQL(
        'SELECT row_to_json(t)::text FROM {} t').format(sql.Identifier(*table.split('.')))))
        for table in TABLES})


def store_for(db, tmp_path):
    prepare_sources(db)
    register_processor(db)
    marker = tmp_path / 'README.md'; marker.write_text('Synthetic test drive')
    root = tmp_path / 'raw'; root.mkdir(exist_ok=True)
    return Storage(root, db, mount_marker=marker)


def register_capture(db, store, entry, data):
    artifact = store.put(io.BytesIO(data), dict(source_id=entry['source_id'],
        artifact_class='publisher_response', durability='original', retention_class='original',
        run_id=None, media_type='text/csv'))
    fetch_id = uuid5(NAMESPACE_URL, 'sg-oracle:fetch:' + entry['item_key'] + ':' + artifact['sha256'])
    db.execute("""INSERT INTO raw.fetch(id,source_id,request_key,requested_uri,request,trigger,
        capture_kind,outcome,artifact_sha,captured_at) VALUES (%s,%s,%s,%s,'{}','manual','http',
        'new_bytes',%s,'2026-11-15T18:30:00Z') ON CONFLICT(id) DO NOTHING""",
        (fetch_id, entry['source_id'], entry['item_key'], entry['url'], artifact['sha256']))
    return str(fetch_id), artifact


def fixed_series(db, entry, batch):
    writer = CanonicalWriter(db)
    existing = db.execute(
        "SELECT id FROM core.dataset WHERE source_id=%s AND publisher_code=%s AND release_lineage='1'",
        (entry['source_id'], entry['dataset']),
    ).fetchone()
    if existing:
        dataset_id = str(existing[0])
    else:
        dataset_id = str(uuid5(NAMESPACE_URL, 'sg-oracle:dataset:' + entry['dataset']))
        writer.create_dataset(dict(id=dataset_id, source_id=entry['source_id'],
            publisher_code=entry['dataset'], release_lineage='1', title=entry['dataset'], domain='stats'))
    for cell in {c.series_key: c for c in batch.cells}.values():
        writer.create_series(dict(id=str(uuid5(NAMESPACE_URL, dataset_id + ':' + cell.series_key)),
            dataset_id=dataset_id, series_key=cell.series_key, dimensions=cell.dimensions,
            unit_code=cell.dimensions['unit'], unit_multiplier=entry['unit_multipliers'][cell.dimensions['unit']],
            geography_classification='ISO3166-1+Eurostat aggregates', population_note=cell.population_note))


def test_published_equality_retry_and_concurrent_replay(database, tmp_path):
    entries = MANIFEST['datasets']
    fetches, pins, first = {}, {}, {}
    with psycopg.connect(database, autocommit=True) as db:
        store = store_for(db, tmp_path)
        for entry in entries:
            dataset = entry['dataset']
            frozen = baseline(entry)
            fetches[dataset], artifact = register_capture(db, store, entry, capture(entry))
            pins[dataset] = register_capture_inputs(
                db, store, source_id=entry['source_id'], sha=artifact['sha256'],
                processor_key='acq.stats_parse@1', processor_version=VERSION,
                settings={'dataset': dataset, 'fixture': 'A-oracle'}, code_path=__file__,
            )
            db.execute('SET ROLE acq_writer')
            fixed_series(db, entry, frozen)
            first[dataset] = publish_batch(db, frozen, source_id=entry['source_id'],
                                          fetch_id=fetches[dataset], input_manifest_sha=pins[dataset])
            db.execute('RESET ROLE')
        before = snapshot(db)
        count = db.execute('SELECT count(*) FROM stats.observation').fetchone()[0]
        assert count == sum(e['cells'] for e in entries)

    def replay():
        result = {}
        with psycopg.connect(database, autocommit=True) as db:
            db.execute('SET ROLE acq_writer')
            for entry in entries:
                candidate = parse_bytes(capture(entry), entry['dataset'])
                # Essential: a published reading short-circuits, so compare BEFORE calling writer.
                assert batch_bytes(candidate) == expected_bytes(entry)
                result[entry['dataset']] = publish_batch(db, candidate, source_id=entry['source_id'],
                                                         fetch_id=fetches[entry['dataset']],
                                                         input_manifest_sha=pins[entry['dataset']])
        return result

    assert replay() == first
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(lambda _: replay(), range(2))) == [first, first]
    with psycopg.connect(database) as db:
        assert snapshot(db) == before
        assert db.execute('SELECT count(*) FROM stats.observation').fetchone()[0] - count == 0


@pytest.mark.parametrize('case', ('clean', *CASES))
def test_full_collection_drift_pauses_without_partial_publication(db, tmp_path, monkeypatch, case):
    collect = import_module('railway_engine.acquisition.stats.collect')
    store = store_for(db, tmp_path)
    inputs = changed_inputs(case)
    # Replay this frozen inventory. Newly registered datasets have separate
    # acquisition tests; they are not responses in the immutable legacy oracle.
    specs = [dict(spec, datasets=[code for code in spec['datasets'] if code+':data' in inputs])
             if 'datasets' in spec else spec for spec in collect.source_specs()]
    monkeypatch.setattr(collect, 'source_specs', lambda: specs)
    entries = {e['item_key']: e for e in MANIFEST['verified_originals']}
    refs = {}
    for key, data in inputs.items():
        fetch_id, artifact = register_capture(db, store, entries[key], data)
        refs[key] = dict(kind='new_bytes', artifact_sha=artifact['sha256'],
                         fetch_id=fetch_id, byte_count=len(data))

    class Gateway:
        def fetch(self, ref, **kwargs):
            return refs[ref['item_key']]

    # A schema failure after the first publication must roll back the entire source.
    if case == 'publication_conflict':
        def conflict(db, batch, **kwargs):
            if batch.dataset == 'rail_pa_quartal':
                from railway_engine.acquisition.stats import SchemaDrift
                raise SchemaDrift('Synthetic immutable series conflict')
            return publish_batch(db, batch, **kwargs)
        monkeypatch.setattr(collect, 'publish_batch', conflict)
    actor = dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0]), user_id=None)
    result = collect.collect_slice(db, store, Gateway(), actor_context=actor)
    if case == 'clean':
        assert result['ok'], result['failures']
        assert result['drift'] == []  # 5742 publisher rows, not stale 5741
        assert sum(x['record_count'] for x in result['datasets'].values()) == sum(e['cells'] for e in MANIFEST['datasets'])
        return
    assert not result['ok']
    assert result['failures'][0]['code'] == 'SOURCE_SCHEMA_CHANGED'
    host = 'www.ksh.hu' if case == 'title' else 'ec.europa.eu'
    assert db.execute('SELECT paused_until>now(),pause_reason FROM ops.host_budget WHERE host_key=%s',
                      (host,)).fetchone() == (True, 'SOURCE_SCHEMA_CHANGED')
    failed_source = next(s['source_id'] for s in entries.values() if host in s['url'])
    for table, join in [('core.reading', 'JOIN core.edition e ON e.id=t.edition_id JOIN core.dataset d ON d.id=e.dataset_id'),
                        ('stats.observation', 'JOIN stats.series s ON s.id=t.series_id JOIN core.dataset d ON d.id=s.dataset_id')]:
        assert db.execute(f'SELECT count(*) FROM {table} t {join} WHERE d.source_id=%s',
                          (failed_source,)).fetchone()[0] == 0

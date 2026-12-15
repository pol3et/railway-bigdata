"""Data-only national metrics: reviewed admission, retries and native scales."""
from copy import deepcopy
from uuid import uuid4

import pytest

from db.tests.K.helpers import actor, publish_sources
from railway_engine.catalogue import Catalogue, accept_reference, validate_reference
from railway_engine.catalogue.reference import import_reference, reference_config


def test_import_is_proposed_idempotent_and_acceptance_preserves_old_versions(db, tmp_path):
    publish_sources(db, tmp_path)
    before = db.execute("SELECT id FROM catalog.metric_binding ORDER BY id").fetchall()
    request = actor(db)
    imported = import_reference(db, **request)
    assert imported['imported_rows'] == 9
    assert imported['validated_bindings'] == 14
    assert import_reference(db, **request) == imported
    assert import_reference(db, **actor(db))['imported_rows'] == 0
    assert not Catalogue.from_connection(db).bindings
    with pytest.raises(ValueError, match='payload mismatch'):
        import_reference(db, **(request | {'reason': 'changed'}))
    accepted = accept_reference(db, **actor(db))
    assert accepted['accepted_bindings'] == 14
    assert accept_reference(db, **actor(db))['appended'] is False
    assert validate_reference(db)['ok']
    assert all(db.execute('SELECT 1 FROM catalog.metric_binding WHERE id=%s', row).fetchone() for row in before)
    cat = Catalogue.from_connection(db)
    for metric, unit in [('rail.interurban_passenger_km', 'MIO_PKM'), ('rail.interurban_passengers', 'MIO_PAS')]:
        selected = cat.select_binding(metric, ['HU'], 'A', '2010', '2020')
        assert selected['unit'] == unit
        assert selected['conversion_scale'] == '1'
        assert selected['population_note'] == 'Interurban passenger transport'
    original = cat.select_binding('rail.passengers', ['HU'], 'A', '2010', '2020', binding_id='ksh.sza0016.mio_pas')
    assert original['unit'] == 'THS_PAS' and original['conversion_scale'] == '1000'
    assert cat.select_binding('rail.passenger_km', ['HU', 'AT'], 'A', '2010', '2014')['binding_id'] == 'eurostat.rail_pa_total.mio_pkm'


def test_failed_import_rolls_back_graph_and_audit(db):
    before = db.execute('SELECT count(*) FROM catalog.metric').fetchone()[0]
    with pytest.raises(ValueError, match='validation failed'):
        import_reference(db, **actor(db))
    assert db.execute('SELECT count(*) FROM catalog.metric').fetchone()[0] == before
    assert db.execute("SELECT count(*) FROM ops.admin_action WHERE action='catalogue.import'").fetchone()[0] == 0


def test_only_active_admin_can_import(db, tmp_path):
    publish_sources(db, tmp_path)
    reviewer = str(db.execute("SELECT id FROM app.user_account WHERE platform_role='reviewer'").fetchone()[0])
    with pytest.raises(ValueError, match='active project admin'):
        import_reference(db, **(actor(db) | {'actor_id': reviewer}))


def test_extension_resolves_live_accepted_ids_and_preserves_saved_source_window(db, tmp_path, monkeypatch):
    publish_sources(db, tmp_path)
    complete = reference_config()
    original = deepcopy(complete)
    excluded = {
        'column_semantics': lambda r: r['unit_code'] == 'MIO_PAS',
        'metric': lambda r: r['metric_key'].startswith('rail.interurban_'),
        'metric_binding': lambda r: '.interurban_' in r['binding_key'],
        'preference_policy': lambda r: r['policy_key'].startswith('interurban_'),
        'preference_rule': lambda r: r['policy_id'] in {
            p['id'] for p in complete['tables']['preference_policy'] if p['policy_key'].startswith('interurban_')},
    }
    for table, exclude in excluded.items():
        original['tables'][table] = [r for r in original['tables'][table] if not exclude(r)]
    monkeypatch.setattr('railway_engine.catalogue.reference.reference_config', lambda: original)
    accept_reference(db, **actor(db))
    saved_at = db.execute('SELECT clock_timestamp()').fetchone()[0]
    saved = Catalogue.from_connection(db)
    old_binding = saved.bindings['eurostat.rail_pa_total.mio_pkm']['id']
    old_series = db.execute('SELECT id,dataset_id FROM stats.series ORDER BY id').fetchall()
    old_cells = db.execute('SELECT to_jsonb(o) FROM stats.edition_observation o ORDER BY series_id,period_key').fetchall()
    monkeypatch.setattr('railway_engine.catalogue.reference.reference_config', lambda: complete)
    assert import_reference(db, **actor(db))['imported_rows'] == 9
    accept_reference(db, **actor(db))
    assert validate_reference(db)['ok']
    historical = Catalogue.from_connection(db, system_asof=saved_at)
    assert historical.bindings['eurostat.rail_pa_total.mio_pkm']['id'] == old_binding
    assert 'ksh.sza0016.interurban_passenger_km' not in historical.bindings
    assert historical.coverage('eurostat.rail_pa_total.mio_pkm', ['HU'], '2010', '2020') == saved.coverage(
        'eurostat.rail_pa_total.mio_pkm', ['HU'], '2010', '2020')
    assert db.execute('SELECT id,dataset_id FROM stats.series ORDER BY id').fetchall() == old_series
    assert db.execute('SELECT to_jsonb(o) FROM stats.edition_observation o ORDER BY series_id,period_key').fetchall() == old_cells


@pytest.mark.parametrize('mutation', ['field', 'table', 'scale', 'reference'])
def test_import_rejects_unreviewed_graph_or_invalid_unit(db, tmp_path, monkeypatch, mutation):
    publish_sources(db, tmp_path)
    graph = deepcopy(reference_config())
    if mutation == 'field':
        graph['tables']['metric'][-1]['unreviewed'] = True
    elif mutation == 'table':
        graph['tables']['unreviewed'] = []
    elif mutation == 'scale':
        next(row for row in graph['tables']['column_semantics'] if row['unit_code'] == 'MIO_PAS')['scale_to_base'] = '1000'
    else:
        graph['tables']['metric'][-1]['semantics_id'] = str(uuid4())
    monkeypatch.setattr('railway_engine.catalogue.reference.reference_config', lambda: graph)
    with pytest.raises(ValueError):
        import_reference(db, **actor(db))
    assert db.execute("SELECT count(*) FROM catalog.metric WHERE metric_key='rail.interurban_passengers'").fetchone()[0] == 0

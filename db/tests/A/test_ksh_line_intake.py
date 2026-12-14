"""Original-byte publication keeps KSH units, missing cells and old source evidence."""
from copy import deepcopy
from decimal import Decimal
import gzip
from io import BytesIO
import json
from pathlib import Path

import pytest

from db.tests.A.test_generic_intake import setup, snapshot, saved_targets

FIXTURE = Path(__file__).resolve().parents[3] / 'tests/fixtures/A/sza0030'


def test_ksh_import_is_atomic_idempotent_and_replays_every_source_cell(db, tmp_path):
    from railway_engine.acquisition.stats.intake import import_manifest
    from railway_engine.api.evidence.statistics import decode_resolved

    package = json.loads((FIXTURE / 'manifest.json').read_text())
    raw = gzip.decompress((FIXTURE / 'data.csv.gz').read_bytes())
    store, recipe, profile, actor = setup(db, tmp_path, package)
    store.put(BytesIO(raw), dict(source_id=recipe.config['source']['source_id'],
        artifact_class='publisher_response', durability='original', retention_class='original',
        run_id=None, media_type='application/octet-stream'))
    before = snapshot(db)
    with pytest.raises(RuntimeError, match='rollback'), db.transaction():
        assert import_manifest(db, store, package, actor_context=actor)['record_count'] == 25
        raise RuntimeError('rollback before commit')
    assert snapshot(db) == before
    result = import_manifest(db, store, package, actor_context=actor)
    assert result['record_count'] == 25
    published = snapshot(db)
    assert import_manifest(db, store, package, actor_context=actor)['reading_id'] == result['reading_id']
    assert snapshot(db) == published
    assert db.execute('SELECT unit_code,unit_multiplier FROM stats.series').fetchall() == [('KM', Decimal('1000'))]
    assert db.execute('SELECT count(*) FROM stats.observation WHERE value_num IS NULL').fetchone()[0] == 6
    assert db.execute("SELECT value_num,value_raw FROM stats.observation WHERE period_key='2025'").fetchone() == (Decimal('7353'), '7 353')
    damaged = deepcopy(package)
    damaged['captures'][0]['sha256'] = 'f' * 64
    with pytest.raises((OSError, ValueError)):
        import_manifest(db, store, damaged, actor_context=actor)
    assert snapshot(db) == published
    context, targets = saved_targets(db)
    assert len(targets) == 25
    expected = {c['period']: c['value_raw'] for c in json.loads((FIXTURE / 'oracle.json').read_text())['cells']}
    for target in targets:
        period = target['capture']['selector']['key']['Period, year']
        window = decode_resolved(target, dict(rows_before=0, rows_after=0, columns=[]), db,
            str(store.root), str(tmp_path / 'README.md'), context)['window']
        assert window['rows'][0][window['focus']['c']] == expected[period]

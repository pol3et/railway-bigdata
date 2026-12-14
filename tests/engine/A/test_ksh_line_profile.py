"""Retained national operated-line cells, including early missing observations."""
import gzip
import hashlib
import json
from pathlib import Path

from railway_engine.acquisition.stats.recipes import validate_package, decode_recipe
from railway_engine.acquisition.stats.registry import resolve

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / 'tests/fixtures/A/sza0030'


def retained():
    package = json.loads((FIXTURE / 'manifest.json').read_text())
    recipe, profile, captures = validate_package(package)
    raw = gzip.decompress((FIXTURE / 'data.csv.gz').read_bytes())
    capture = captures['sza0030:data']
    assert hashlib.sha256(raw).hexdigest() == capture['sha256']
    assert len(raw) == capture['byte_count']
    return raw, recipe, profile


def test_every_ksh_operated_cell_matches_independent_oracle_and_source_window():
    raw, recipe, profile = retained()
    batch = decode_recipe(raw, {}, profile, recipe)
    oracle = json.loads((FIXTURE / 'oracle.json').read_text())
    assert len(batch.cells) == 25
    assert len({cell.series_key for cell in batch.cells}) == 1
    for cell, expected in zip(batch.cells, oracle['cells']):
        assert cell.period == expected['period']
        assert cell.value_raw == expected['value_raw']
        assert cell.value_num == expected['value_num']
        assert (cell.value_num is not None) == (expected['value_num'] is not None)
        assert cell.flags == [] and cell.cell_flags == []
        assert cell.dimensions == {'freq': 'A', 'unit': 'KM', 'geo': 'HU'}
        window = resolve(raw, profile, cell.locator, dict(rows_before=0, rows_after=0, columns=[]))
        r, c = window['focus']['r'], window['focus']['c']
        assert window['rows'][r][c] == expected['value_raw']
    assert [c.period for c in batch.cells if c.value_num is None] == [str(y) for y in range(2001, 2007)]
    assert batch.cells[6].value_num == '7577'
    assert batch.cells[-1].value_num == '7353'
    assert profile.config['unit_multipliers'] == {'KM': '1000'}


def test_ksh_bootstrap_uses_explicit_import_and_separate_scoped_metric():
    manifest = json.loads((ROOT / 'src/railway_engine/bootstrap/demo-captures.json').read_text())
    package = next(p for p in manifest['statistics_imports'] if p['recipe']['dataset'] == 'sza0030')
    assert package == json.loads((FIXTURE / 'manifest.json').read_text())
    assert 'sza0030' not in manifest['datasets']
    tables = json.loads((ROOT / 'config/catalogue/reference.json').read_text())['tables']
    binding = next(b for b in tables['metric_binding'] if b['binding_key'] == 'ksh.sza0030.operated_route_km')
    metric = next(m for m in tables['metric'] if m['id'] == binding['metric_id'])
    assert metric['metric_key'] == 'rail.operated_standard_gauge_route_km'
    assert binding['conversion_scale'] == '1' and binding['default_codes'] == {'geo': ['HU']}
    assert '2016' in binding['definition_note'] and 'MÁV' in binding['definition_note']
    assert binding['comparability_class'] != 'rail.route_km.annual.eurostat'

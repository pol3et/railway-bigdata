import json
from test_catalogue_service import catalogue
from railway_engine.catalogue.cli import main


def test_lookup_cli_uses_snapshot(catalogue, tmp_path, capsys):
    path = tmp_path / 'snapshot.json'
    path.write_text(json.dumps(catalogue.snapshot))
    assert main(['lookup', '--snapshot', str(path), '--tool', 'catalogue_search',
        '--arguments', '{"lookups":[{"text":"australia","kind":"geo"}]}']) == 0
    result = json.loads(capsys.readouterr().out)
    assert result['results'][0]['candidates'][0]['id'] == 'AU'
    assert main(['lookup', '--snapshot', str(path), '--tool', 'catalogue_coverage',
        '--arguments', json.dumps(dict(metric='rail.passenger_km', geos=['AT'], geo_set=None,
            period_from='2010', period_to='2011', frequency='A'))]) == 0
    assert json.loads(capsys.readouterr().out)['cells_observed'] == 2

import json
from pathlib import Path

from railway_engine.data_root import data_root, default_marker, expand
from railway_engine.documents.load.service import read_config

ROOT = Path(__file__).resolve().parents[3]


def test_data_root_defaults_and_override(monkeypatch):
    monkeypatch.delenv('RAIL_DATA_ROOT', raising=False)
    assert data_root() == Path('~/railway-data').expanduser()
    assert default_marker() == str(Path('~/railway-data').expanduser() / 'README.md')
    monkeypatch.setenv('RAIL_DATA_ROOT', '/data/railway')
    assert default_marker() == '/data/railway/README.md'
    assert expand('${RAIL_DATA_ROOT}/raw') == '/data/railway/raw'
    assert expand('$RAIL_DATA_ROOT/raw') == '/data/railway/raw'


def test_expand_resolves_unset_data_root_to_default(monkeypatch):
    monkeypatch.delenv('RAIL_DATA_ROOT', raising=False)
    assert expand('${RAIL_DATA_ROOT}/raw') == str(Path('~/railway-data').expanduser() / 'raw')


def test_demo_config_paths_follow_data_root(monkeypatch):
    monkeypatch.setenv('RAIL_DATA_ROOT', '/data/railway')
    config = read_config(ROOT / 'config/documents/demo.json')
    assert config['raw_root'] == '/data/railway/raw'
    assert config['source_root'] == '/data/railway/eng-b/raw'
    assert config['output_dir'] == '/data/railway/b-docs'


def test_relative_paths_are_still_refused(tmp_path):
    path = tmp_path / 'config.json'
    path.write_text(json.dumps(dict(capture_manifest='m.json', source_root='/a', raw_root='/b',
                                    capture_ids=['x'], output_dir='/c')))
    try:
        read_config(path)
    except ValueError as exc:
        assert 'absolute' in str(exc)
    else:
        raise AssertionError('relative path accepted')

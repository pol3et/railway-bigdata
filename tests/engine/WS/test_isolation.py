from pathlib import Path
import yaml

ROOT=Path(__file__).resolve().parents[3]


def test_compose_web_has_only_search_mount_and_private_network():
    compose=yaml.safe_load((ROOT/'compose.yaml').read_text())
    assert 'rail-web' in compose['services'],'isolated service absent'
    web=compose['services']['rail-web']
    assert not web.get('ports')
    env=web['environment']
    assert not any('MODEL' in name or 'HOSTED' in name or 'RAW' in name for name in env)
    mounts=[v['target'] for v in web['volumes']]
    assert '/run/railway/search.env' in mounts
    assert not any('hosted.env' in p or 'raw' in p or 'output' in p for p in mounts)
    for name,service in compose['services'].items():
        if name=='rail-web':continue
        assert not any(isinstance(v,dict) and v.get('target')=='/run/railway/search.env' for v in service.get('volumes',[]))
    assert compose['networks']['web-internal']['internal'] is True


def test_key_has_no_environment_value_or_alias_fallback(monkeypatch,tmp_path):
    from railway_engine.tools.web.settings import load_key
    monkeypatch.setenv('TAVILY_KEY','must-not-use');monkeypatch.delenv('RAIL_WEB_ENV_FILE',raising=False)
    assert load_key() is None
    file=tmp_path/'synthetic-key.txt';file.write_text('TAVILY_API_KEY=wrong\nTAVILY_KEY=synthetic\n')
    monkeypatch.setenv('RAIL_WEB_ENV_FILE',str(file));assert load_key()=='synthetic'


def test_bootstrap_refuses_sharing_search_file_with_model_services():
    import pytest
    from railway_engine.api.stream.bootstrap import model_environment
    with pytest.raises(ValueError,match='dedicated'):
        model_environment(dict(RAIL_MODEL_PROFILE='scripted',RAIL_TAVILY_ENV_FILE='/synthetic/shared',RAIL_HOSTED_ENV_FILE='/synthetic/shared'),ROOT)

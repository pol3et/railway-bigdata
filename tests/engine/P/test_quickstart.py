"""Quickstart uses verified small images and a bundle, without offline weights."""
import json
import os
from pathlib import Path
import subprocess

from infra.containers import quickstart

ROOT = Path(__file__).resolve().parents[3]


def test_keyword_compose_has_no_model_mounts(tmp_path):
    env = {'PATH': os.environ['PATH'], 'HOME': os.environ['HOME'],
           'RAIL_DATA_ROOT': str(tmp_path), 'RAIL_RUNTIME_IMAGE': 'sha256:' + 'a'*64,
           'RAIL_WEB_IMAGE': 'sha256:' + 'b'*64}
    result = subprocess.run(['docker','compose','--env-file',os.devnull,'--profile','system',
        '-f',str(ROOT/'compose.yaml'),'-f',str(ROOT/'infra/containers/quickstart.compose.yaml'),
        'config','--format','json'],env=env,text=True,capture_output=True,check=True)
    services = json.loads(result.stdout)['services']
    assert services['rail-evidence']['image'] == env['RAIL_RUNTIME_IMAGE']
    assert services['rail-evidence']['environment']['RAIL_MODEL_CACHE_ROOT'] == ''
    assert 'worker-doc-express' not in quickstart.SERVICES
    assert int(services['database']['mem_limit']) == 4 * 1024**3
    for name in (*quickstart.SERVICES, 'database', 'keyword-loader', 'migrate', 'extension-probe'):
        assert services[name]['labels']['org.halo.scope'] == 'fixture'
        assert not any('model' in v['target'] for v in services[name].get('volumes', []))


def test_images_are_checked_against_current_inputs(tmp_path, monkeypatch):
    manifest = tmp_path/'images.json'
    data = {'platform':'linux/arm64','images':{
        k: {'ref':'test-'+k,'id':'sha256:'+'a'*64,'input_sha256':'b'*64}
        for k in ('keyword','web')}}
    manifest.write_text(json.dumps(data))
    from infra.containers import image_sets
    monkeypatch.setattr(image_sets,'host_platform',lambda:'linux/arm64')
    monkeypatch.setattr(image_sets,'fingerprints',lambda *a,**kw:{'keyword':'c'*64,'web':'b'*64})
    import pytest
    with pytest.raises(ValueError, match='changed'):
        quickstart.image_environment(ROOT, manifest)

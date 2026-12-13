"""Quickstart uses verified small images and a bundle, without offline weights."""
import json
import os
from pathlib import Path
import subprocess
from copy import deepcopy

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
    assert int(services['keyword-loader']['mem_limit']) == 4 * 1024**3
    for name in (*quickstart.SERVICES, 'database', 'keyword-loader', 'migrate', 'extension-probe'):
        assert services[name]['labels']['railway.fixture.scope'] == 'fixture'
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


def test_document_loader_options_are_accepted_by_compose(monkeypatch):
    """Validate the actual launcher flags without creating a loader container."""
    from railway_engine.api.stream import bootstrap
    monkeypatch.setattr(quickstart.sys, 'argv', ['quickstart', 'load-documents', '--lane', 'd-quick'])
    monkeypatch.setattr(quickstart, 'prepare', lambda *_: {})
    monkeypatch.setattr(bootstrap, 'local_environment', lambda env: env)
    run = subprocess.run

    def validate_command(command, **kwargs):
        # The real Compose parser must accept every emitted flag. Help exits
        # before Docker creates resources or resolves any service credentials.
        return run(command[:-1] + ['--help'], capture_output=True, text=True, **kwargs)

    monkeypatch.setattr(quickstart.subprocess, 'run', validate_command)
    quickstart.main()


def test_retained_document_handoffs_pass_the_parser_contract():
    """Reject capture metadata that would prevent publication of bundled PDFs."""
    from railway_engine.documents.parse.contracts import validate
    manifest = json.loads((ROOT/'src/railway_engine/bootstrap/quickstart-documents.json').read_text())
    for item in manifest['items']:
        handoff = deepcopy(item['handoff'])
        # The loader supplies the job context at runtime; retained metadata
        # must already satisfy the parser's remaining handoff requirements.
        handoff['context'] = dict(workspace_id='00000000-0000-0000-0000-000000000001',
            user_id=None, conversation_id=None, agent_run_id=None, turn_id=None,
            root_run_id=None, request_id='00000000-0000-0000-0000-000000000002')
        validate('handoff', handoff)

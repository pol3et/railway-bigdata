from pathlib import Path
import yaml


def test_answer_stack_has_fetch_consumers_and_reaper():
    from railway_engine.api.stream.bootstrap import SERVICES
    assert {'worker-net-express','worker-doc-express','reaper'} <= set(SERVICES)
    assert not {'worker-model','worker-claims','worker-embed'} & set(SERVICES)


def test_express_document_worker_drains_images_without_batch_priority():
    root=Path(__file__).resolve().parents[3]
    command=yaml.safe_load((root/'compose.yaml').read_text())['services']['worker-doc-express']['command']
    assert 'documents-express' in command and 'documents' in command
    assert command[-2:]==['--min-priority','100']


def test_local_stack_supplies_fetch_worker_roles_and_preserves_backend(tmp_path):
    from railway_engine.api.stream.bootstrap import local_environment
    state=tmp_path/'synthetic-state'
    value=local_environment({},state)
    assert value['RAIL_JOB_BACKEND']=='thin-ledger'
    for key in ('FETCH','JOB','ACQ_WORKER','DOC_WORKER','ADMIN_RO'):
        assert value.get('RAIL_'+key+'_DATABASE_URL')
    assert local_environment({'RAIL_JOB_BACKEND':'pgqueuer'},state)['RAIL_JOB_BACKEND']=='pgqueuer'


def test_api_submissions_use_the_selected_job_backend():
    root=Path(__file__).resolve().parents[3]
    services=yaml.safe_load((root/'compose.yaml').read_text())['services']
    assert services['api']['environment']['RAIL_JOB_BACKEND']==services['jobs-setup']['environment']['RAIL_JOB_BACKEND']


def test_fetch_proof_stack_configures_the_web_search_service(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from tests.engine.JS.fetch_system import configuration
    monkeypatch.setattr(Path,'home',lambda:tmp_path)
    (tmp_path/'railway-data').mkdir();(tmp_path/'railway-data/README.md').touch()
    images=tmp_path/'images.json'
    images.write_text('{"runtime":{"ref":"runtime"},"document":{"ref":"document"},"web":{"ref":"web"}}')
    args=SimpleNamespace(project='b-fetch',db_port=55502,web_port=3502,evidence=tmp_path/'evidence',images=images)
    env,_=configuration(args)
    assert env['RAIL_WEB_SEARCH_DATABASE_URL']=='postgresql://lane_web@database:5432/railway'

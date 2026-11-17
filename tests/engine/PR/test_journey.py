"""Stage boundary checks. No test result here counts as a real completed task."""
import json
import pytest


def test_cli_missing_configuration_returns_78(tmp_path, capsys):
    from railway_engine.project_real.cli import main
    assert main(['publish','--config',str(tmp_path/'missing.json'),'--out',str(tmp_path/'out')]) == 78


@pytest.mark.parametrize('command', ['publish','extract','packet','worker'])
def test_public_cli_requires_runtime_configuration(command, config, tmp_path, monkeypatch):
    from railway_engine.project_real.cli import main
    for name in ('RAIL_MIGRATOR_DATABASE_URL', 'RAIL_DATABASE_URL', 'RAIL_USER_ID', 'RAIL_WORKSPACE_ID', 'RAIL_RAW_ROOT'):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path/'project.json'; path.write_text(json.dumps(config))
    args = [command,'--config',str(path),'--out',str(tmp_path/'out')]
    if command == 'worker': args += ['--once']
    assert main(args) == 2
    state = json.loads((tmp_path/'out/status.json').read_text())
    assert state['real_tasks_completed'] == 0 and state['status'] == 'blocked'
    assert 'required' in state['reason'].lower()


def test_public_publish_exports_audited_identity(db, published_pdf, tmp_path, monkeypatch):
    from railway_engine.project_real.cli import main
    f = published_pdf
    for name, value in dict(RAIL_MIGRATOR_DATABASE_URL=db.info.dsn, RAIL_DATABASE_URL=db.info.dsn,
                            RAIL_USER_ID=f['owner'], RAIL_WORKSPACE_ID=f['workspace'], RAIL_RAW_ROOT=str(f['storage'].root)).items():
        monkeypatch.setenv(name, value)
    config = tmp_path/'project.json'; config.write_text(json.dumps(f['config']))
    out = tmp_path/'preparation'
    assert main(['publish', '--config', str(config), '--out', str(out)]) == 0
    assert json.loads((out/'selection.json').read_text())['page_status'] == 'needs_review'
    identity = json.loads((out/'publication.json').read_text())
    assert identity['admin_action_id']
    assert main(['publish', '--config', str(config), '--out', str(out)]) == 0
    assert json.loads((out/'publication.json').read_text()) == identity
    assert json.loads((out/'status.json').read_text())['status'] == 'succeeded'


def test_no_human_return_never_defaults_to_acceptance(tmp_path):
    from tests.engine.PR.system import main
    assert main(['accept','--bundle',str(tmp_path/'bundle.json'),
                 '--return',str(tmp_path/'missing-return.json'),'--out',str(tmp_path/'out')]) == 2
    state = json.loads((tmp_path/'out/checks.json').read_text())
    assert state['answerable_tasks_completed'] == 0

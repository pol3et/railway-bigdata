"""Stage boundary checks. No test result here counts as a real completed task."""
import json
import pytest


def test_cli_missing_configuration_returns_78(tmp_path, capsys):
    from railway_engine.project_real.cli import main
    assert main(['publish','--config',str(tmp_path/'missing.json'),'--out',str(tmp_path/'out')]) == 78


@pytest.mark.parametrize('command', ['publish','extract','packet','worker'])
def test_public_cli_never_crosses_stage_one(command, config, tmp_path):
    from railway_engine.project_real.cli import main
    path = tmp_path/'project.json'; path.write_text(json.dumps(config))
    args = [command,'--config',str(path),'--out',str(tmp_path/'out')]
    if command == 'worker': args += ['--once']
    assert main(args) == 2
    state = json.loads((tmp_path/'out/status.json').read_text())
    assert state['real_tasks_completed'] == 0 and state['status'] == 'blocked'
    assert 'evpub' in state['reason']


def test_no_human_return_never_defaults_to_acceptance(tmp_path):
    from tests.engine.PR.system import main
    assert main(['accept','--bundle',str(tmp_path/'bundle.json'),
                 '--return',str(tmp_path/'missing-return.json'),'--out',str(tmp_path/'out')]) == 2
    state = json.loads((tmp_path/'out/checks.json').read_text())
    assert state['answerable_tasks_completed'] == 0

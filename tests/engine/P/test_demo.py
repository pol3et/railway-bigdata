"""Demo entry point's public configuration and ownership boundary."""
import importlib
import pytest


def demo():
    return importlib.import_module('infra.containers.demo')


def test_missing_key_path_refuses_before_start():
    with pytest.raises(ValueError, match='RAIL_HOSTED_ENV_FILE'):
        demo().configuration({})


def test_demo_preserves_key_path_without_opening_and_sets_hosted_defaults():
    env = demo().configuration({'RAIL_HOSTED_ENV_FILE': '/not-readable/owner.env'})
    assert env['RAIL_HOSTED_ENV_FILE'] == '/not-readable/owner.env'
    assert env['RAIL_MODEL_PROFILE'] == 'hosted'
    assert env['RAIL_HOSTED_MODEL'] == 'gpt-6-luna'
    assert env['RAIL_HOSTED_REASONING_EFFORT'] == 'low'
    assert env['RAIL_MODEL_BUDGET_SCOPE'] == 'demo-2026-11-16'
    assert env['RAIL_MODEL_SCOPE_CAP_MICRO_USD'] == '500000'
    assert env['RAIL_MODEL_RUN_CAP_MICRO_USD'] == '40000'
    assert env['RAIL_WEB_PORT'] == '3000'


def test_demo_budget_scope_and_caps_can_be_set_for_a_new_session_but_model_stays_fixed():
    env = demo().configuration({'RAIL_HOSTED_ENV_FILE': '/not-readable/owner.env',
                                'RAIL_MODEL_BUDGET_SCOPE': 'demo-2026-11-18',
                                'RAIL_MODEL_SCOPE_CAP_MICRO_USD': '1200000',
                                'RAIL_MODEL_RUN_CAP_MICRO_USD': '30000',
                                'RAIL_HOSTED_MODEL': 'something-else'})
    assert env['RAIL_MODEL_BUDGET_SCOPE'] == 'demo-2026-11-18'
    assert env['RAIL_MODEL_SCOPE_CAP_MICRO_USD'] == '1200000'
    assert env['RAIL_MODEL_RUN_CAP_MICRO_USD'] == '30000'
    assert env['RAIL_HOSTED_MODEL'] == 'gpt-6-luna'


def test_stop_refuses_foreign_container_before_mutation(monkeypatch):
    mod = demo()
    monkeypatch.setattr(mod, 'project_containers', lambda _: [
        {'id': 'foreign', 'labels': {'com.docker.compose.project': 'b-demo'}}])
    with pytest.raises(ValueError, match='ownership'):
        mod.stop()


def test_stop_targets_owned_ids_and_preserves_volume(monkeypatch):
    mod = demo()
    labels = {'com.docker.compose.project': 'b-demo', 'io.railway.repo': 'railway-bigdata',
              'io.railway.lifecycle': 'lane', 'io.railway.lane': 'b-demo'}
    monkeypatch.setattr(mod, 'project_containers', lambda _: [{'id': 'owned', 'labels': labels}])
    calls = []
    monkeypatch.setattr(mod, 'docker', lambda *args: calls.append(args))
    mod.stop()
    assert calls == [('stop', 'owned')]


def test_missing_manifest_refuses_with_preparation_command(tmp_path):
    with pytest.raises(ValueError, match='scripts/images build'):
        demo().verified_images({'RAIL_IMAGES_MANIFEST': str(tmp_path / 'missing.json')})


def test_stale_manifest_is_not_used(tmp_path, monkeypatch):
    import json
    from infra.containers import image_sets
    path = tmp_path / 'images.json'
    path.write_text('{}')
    monkeypatch.setattr(image_sets, '_load_manifest', lambda _: {
        'platform': 'linux/arm64', 'images': {'runtime': {'input_sha256': 'old'}}})
    monkeypatch.setattr(image_sets, 'host_platform', lambda: 'linux/arm64')
    monkeypatch.setattr(image_sets, 'fingerprints', lambda *args, **kwargs: {'runtime': 'current'})
    with pytest.raises(ValueError, match='stale'):
        demo().verified_images({'RAIL_IMAGES_MANIFEST': str(path), 'RAIL_MODEL_CACHE_ROOT': str(tmp_path)})


def test_every_compose_image_kind_is_verified_and_selected(tmp_path, monkeypatch):
    from infra.containers import image_sets
    path = tmp_path / 'images.json'
    path.write_text('{}')
    images = {kind: {'input_sha256': 'd-' + kind, 'ref': 'ref-' + kind, 'id': 'id-' + kind} for kind in image_sets.KINDS}
    monkeypatch.setattr(image_sets, '_load_manifest', lambda _: {'platform': 'linux/arm64', 'images': images})
    monkeypatch.setattr(image_sets, 'host_platform', lambda: 'linux/arm64')
    monkeypatch.setattr(image_sets, 'fingerprints', lambda *args, kinds, **kwargs: {kind: 'd-' + kind for kind in kinds})
    monkeypatch.setattr(image_sets, 'inspect_image', lambda ref: ref)
    checked = []
    monkeypatch.setattr(image_sets, '_verify', lambda image, kind, *args, **kwargs: checked.append(kind))
    selected = demo().verified_images({'RAIL_IMAGES_MANIFEST': str(path), 'RAIL_MODEL_CACHE_ROOT': str(tmp_path)})
    assert selected == {'RAIL_RUNTIME_IMAGE': 'ref-runtime', 'RAIL_DOCUMENT_IMAGE': 'ref-document', 'RAIL_WEB_IMAGE': 'ref-web'}
    assert sorted(checked) == sorted(image_sets.KINDS)

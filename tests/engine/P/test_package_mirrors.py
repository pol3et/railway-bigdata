"""Mirrors change transport, never package identity or image provenance."""
from pathlib import Path

import pytest

from infra.containers import image_sets

ROOT = Path(__file__).resolve().parents[3]


def test_mirror_args_are_optional_and_scoped():
    assert image_sets.package_build_args('keyword', {}) == []
    env = dict(RAIL_PYPI_INDEX_URL='https://mirror.example/simple',
               RAIL_NPM_REGISTRY='https://npm.example/')
    assert image_sets.package_build_args('keyword', env) == ['--build-arg','RAIL_PYPI_INDEX_URL=https://mirror.example/simple']
    assert image_sets.package_build_args('web', env) == ['--build-arg','RAIL_NPM_REGISTRY=https://npm.example/']


@pytest.mark.parametrize('url', ['http://mirror.example', 'https://user:secret@mirror.example', 'https://mirror.example/?token=value'])
def test_build_args_never_transport_credentials_or_disable_tls(url):
    with pytest.raises(ValueError,match='public HTTPS'):
        image_sets.package_build_args('keyword',dict(RAIL_PYPI_INDEX_URL=url))


def test_mirror_choice_does_not_change_fingerprints(monkeypatch):
    before=image_sets.fingerprints(ROOT,'linux/arm64',None,kinds=('keyword','web'))
    monkeypatch.setenv('RAIL_PYPI_INDEX_URL','https://mirror.example/simple')
    monkeypatch.setenv('RAIL_NPM_REGISTRY','https://npm.example/')
    assert image_sets.fingerprints(ROOT,'linux/arm64',None,kinds=('keyword','web'))==before


def test_python_recipes_enforce_exported_hashes_and_web_keeps_npm_ci():
    for kind in ('runtime','keyword'):
        recipe=(ROOT/f'infra/containers/{kind}.Dockerfile').read_text()
        assert 'uv export --frozen' in recipe and '--no-hashes' not in recipe
        assert 'uv pip sync' in recipe and '--require-hashes' in recipe
        assert 'ARG RAIL_PYPI_INDEX_URL=https://pypi.org/simple' in recipe
    web=(ROOT/'infra/containers/web.Dockerfile').read_text()
    assert 'npm ci' in web and '--registry "$RAIL_NPM_REGISTRY"' in web

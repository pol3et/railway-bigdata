import importlib.util
from pathlib import Path

import pytest


@pytest.mark.parametrize('language,expected', [('python','Union[str, type(None)]'), ('web','(string | null)')])
def test_generator_accepts_strict_nullable_scalar_type(language, expected):
    path = Path(__file__).resolve().parents[3] / 'contracts/generate.py'
    spec = importlib.util.spec_from_file_location('route_generator', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    generator = module.Generator()
    assert generator.type_expr({'type':['string','null']}, 'Choice', language) == expected

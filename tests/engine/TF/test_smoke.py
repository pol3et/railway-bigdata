import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("tf_smoke", Path(__file__).with_name("smoke.py"))
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


@pytest.mark.parametrize("args", [["--project", "rail-shared"], ["--postgres-port", "55430"]])
def test_runner_cannot_operate_shared_compose(args):
    with pytest.raises(SystemExit):
        smoke.main([*args, "--out", "/unused"])

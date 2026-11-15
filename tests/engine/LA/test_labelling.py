"""LA's scoped acceptance entry point; cases stay with the offline compiler."""

import pytest

pytest_plugins = ("labelling.tests.conftest",)
pytest.register_assert_rewrite(
    "labelling.tests.test_offline",
    "labelling.tests.test_integrity",
    "labelling.tests.test_provider",
)

from labelling.tests.test_offline import *  # noqa: E402,F403
from labelling.tests.test_integrity import *  # noqa: E402,F403
from labelling.tests.test_provider import *  # noqa: E402,F403

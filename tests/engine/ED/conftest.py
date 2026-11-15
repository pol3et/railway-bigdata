"""Small synthetic inputs; never independent human qualification evidence."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tests.engine.Q.conftest import make_draft  # noqa: F401

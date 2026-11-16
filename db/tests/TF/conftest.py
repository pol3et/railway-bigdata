"""Reuse the established publisher fixture, in a uniquely named test database."""
import runpy
from pathlib import Path

_fixtures = runpy.run_path(str(Path(__file__).resolve().parents[3] / "tests/engine/TE/conftest.py"))
db, ctx = _fixtures["db"], _fixtures["ctx"]

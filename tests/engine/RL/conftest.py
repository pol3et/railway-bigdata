import importlib.util
from pathlib import Path

path=Path(__file__).parents[1]/"TE/conftest.py"
spec=importlib.util.spec_from_file_location("rl_database_fixtures",path)
fixtures=importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)
db=fixtures.db
ctx=fixtures.ctx

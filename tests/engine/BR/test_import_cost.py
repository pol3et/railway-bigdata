"""Spawned I/O workers must not import provider/schema stacks before ready."""
import subprocess
import sys


def test_io_import_does_not_load_unrelated_runtime():
    subprocess.run([sys.executable, '-c', '''
import sys
import railway_engine.models.bounded_io
assert 'jsonschema' not in sys.modules
assert 'railway_engine.models.gateway' not in sys.modules
'''], check=True)


def test_model_byte_storage_does_not_load_turn_validators():
    subprocess.run([sys.executable, '-c', '''
import sys
from railway_engine.runtime.loop.host import ModelStorage
assert 'jsonschema' not in sys.modules
assert 'railway_engine.runtime.loop.service' not in sys.modules
'''], check=True)

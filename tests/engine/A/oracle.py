"""Read-only legacy fixtures. Never regenerate expected output during a test."""
import gzip
import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from railway_engine.acquisition.stats.parser import Batch, Cell

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / 'tests/fixtures/A/oracles'
INPUTS = ROOT / 'tests/fixtures/TF/statistics'
MANIFEST = json.loads((FIXTURES / 'manifest.json').read_text())


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()


def batch_bytes(batch):
    value = asdict(batch)
    value['cells'] = [asdict(c) | {'series_key': c.series_key, 'valid_period': c.valid_period}
                      for c in batch.cells]
    return canonical(value)


def verified(data, sha, size=None):
    assert hashlib.sha256(data).hexdigest() == sha
    if size is not None:
        assert len(data) == size
    return data


def capture(entry):
    return verified(gzip.decompress((INPUTS / entry['file']).read_bytes()),
                    entry['sha256'], entry['byte_count'])


def expected_bytes(entry):
    return verified(gzip.decompress((FIXTURES / entry['oracle']).read_bytes()),
                    entry['oracle_sha256'])


def baseline(entry):
    value = json.loads(expected_bytes(entry))
    value['cells'] = [Cell(**{k: v for k, v in c.items()
                             if k not in ('series_key', 'valid_period')}) for c in value['cells']]
    return Batch(**value)


def metadata(entry):
    return verified(gzip.decompress((FIXTURES / entry['file']).read_bytes()),
                    entry['fixture_sha256'])

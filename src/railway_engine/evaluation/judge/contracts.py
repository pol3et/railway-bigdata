"""Local schemas and output isolation. No evaluation keys are shipped here."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from jsonschema import Draft202012Validator

REPO = Path(__file__).resolve().parents[4]
HERE = Path(__file__).resolve().parent
A5 = REPO / 'tasks' / 'andrey' / 'A5-judge-check'
LABELS = {'correctness': ['correct', 'partly', 'wrong'],
          'behaviour': ['answered', 'not_held', 'refused', 'other'],
          'support': ['yes', 'partly', 'no']}
VERDICT_SCHEMA = json.loads((HERE / 'verdict.schema.json').read_text())


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    from hashlib import sha256
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def validate_verdict(value):
    Draft202012Validator(VERDICT_SCHEMA).validate(value)


def validate_a5(value, kind):
    Draft202012Validator(read_json(A5 / f'{kind}.schema.json')).validate(value)


def external_path(path):
    path = Path(path).expanduser().resolve()
    if path == REPO or REPO in path.parents or any((p / '.git').exists() for p in (path, *path.parents)):
        raise ValueError('private judging output must stay outside a repository')
    return path


def lane_path(path):
    path = external_path(path)
    root = (Path(os.environ.get('RAIL_DATA_ROOT', '~/railway-data')).expanduser() / 'defense' / 'j-judge').resolve()
    if path != root and root not in path.parents:
        raise ValueError('bundle and page must be under RAIL_DATA_ROOT/defense/j-judge')
    return path


def write_json(path, value):
    path = external_path(path)
    # Refuse replacement: existing data in the data root is immutable.
    with path.open('x', encoding='utf-8') as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write('\n')


def unique_index(rows, key):
    out = {}
    for row in rows:
        ident = row[key]
        if ident in out:
            raise ValueError(f'duplicate {key}: {ident}')
        out[ident] = row
    return out

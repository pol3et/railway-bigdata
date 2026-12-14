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


def a5_projection(value):
    if value.get('schema_version') != 'railway-judge-check-bundle/2':
        return value
    return dict(value, schema_version='railway-judge-check-bundle/1',
                items=[{k: v for k, v in item.items() if k not in {'translated', 'translation'}} for item in value['items']])


def validate_a5(value, kind):
    schema = read_json(A5 / f'{kind}.schema.json')
    extended = kind == 'bundle' and value.get('schema_version') == 'railway-judge-check-bundle/2'
    if extended:
        schema['properties']['schema_version']['const'] = 'railway-judge-check-bundle/2'
        item = schema['$defs']['item']
        item['required'] += ['translated', 'translation']
        item['properties'].update(translated={'type': 'boolean'}, translation={
            'oneOf': [{'type': 'null'}, read_json(HERE / 'translation.schema.json')]})
    Draft202012Validator(schema).validate(value)
    if extended:
        from .rendering import display_texts, validate_texts, protected_literals
        for item in value['items']:
            record = item['translation']
            if item['translated'] != (record is not None):
                raise ValueError('translated flag disagrees with rendering')
            if record is not None:
                if digest(record['original']) != record['input_sha256']:
                    raise ValueError('original rendering digest differs')
                if display_texts(item) != record['texts']:
                    raise ValueError('displayed text differs from rendering')
                if item['question_original'] != dict(lang=record['language'], text=record['original']['question_en']):
                    raise ValueError('original question differs from rendering')
                validate_texts(record['original'], record['texts'], protected_literals(item))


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

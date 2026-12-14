"""Grade blinded items first; join private arm and family information afterwards."""
from __future__ import annotations

import random
import time
from collections import Counter
from hashlib import sha256

from jsonschema import ValidationError

from .contracts import LABELS, read_json, unique_index, validate_verdict, now
from .prompt import make_prompt
from .model import BothModelsUnavailable


def family_of(case):
    return case.get('family') or case['category']


def load_run(directory):
    blinded = read_json(directory / 'judge-blinded.json')
    if blinded.get('schema_version') != 'railway-defense-judge-v1':
        raise ValueError('unsupported blinded schema')
    items = blinded['items']
    index = unique_index(items, 'id')
    if not items:
        raise ValueError('empty blinded run')
    mapping = read_json(directory / 'judge-map.json')
    if set(index) != set(mapping):
        raise ValueError('missing or extra judge-map item')
    suites = sorted((directory / 'checkpoint').glob('*/suite.json'))
    if len(suites) != 1:
        raise ValueError('expected exactly one frozen checkpoint suite for family/language metadata')
    cases = unique_index(read_json(suites[0])['cases'], 'case_id')
    for m in mapping.values():
        if not m.get('arm') or m['case_id'] not in cases:
            raise ValueError('missing arm or frozen case')
        if not cases[m['case_id']].get('category'):
            raise ValueError('missing frozen case category (family)')
    return items, mapping, cases


def grade_items(items, invoke, *, seed):
    order = list(items)
    random.Random(seed).shuffle(order)
    results, attempts = [], []
    for item in order:
        verdict, error = None, None
        item_attempts = []
        for attempt in range(1, 3):
            prompt = make_prompt(item, retry=attempt > 1, identity_names=getattr(invoke, 'identity_names', ()))
            record = dict(item_id=item['id'], attempt=attempt, started_at=now(),
                          prompt_sha256=sha256(prompt.encode()).hexdigest())
            start = time.monotonic()
            invalid = False
            try:
                response = invoke(prompt)
                record.update(model=response.model, cost_usd=response.cost_usd, usage=response.usage)
                validate_verdict(response.value)
                verdict = response.value
                error = None
            except (ValidationError, ValueError, KeyError, TypeError) as exc:
                # Do not echo invalid output or schema instances into logs.
                error = 'invalid model output: ' + type(exc).__name__
                invalid = True
            except BothModelsUnavailable:
                raise
            except RuntimeError as exc:
                error = str(exc)
            record.update(elapsed_seconds=time.monotonic() - start, error=error,
                          cli_version=getattr(invoke, 'version', 'test'),
                          requested_model=getattr(invoke, 'model', 'test'))
            attempts.append(record)
            item_attempts.append(record)
            if verdict is not None or not invalid:
                break
        results.append(dict(item_id=item['id'], status='graded' if verdict else 'failed',
                            verdict=verdict, failure=error, attempts=len(item_attempts),
                            elapsed_seconds=sum(a['elapsed_seconds'] for a in item_attempts)))
    return results, attempts


def join_results(rows, mapping, cases):
    unique_index(rows, 'item_id')
    joined = []
    for row in rows:
        if row['item_id'] not in mapping:
            raise ValueError('missing private map item')
        m = mapping[row['item_id']]
        if m['case_id'] not in cases or not cases[m['case_id']].get('category'):
            raise ValueError('missing case family')
        if row['status'] == 'graded':
            validate_verdict(row['verdict'])
        elif row['status'] != 'failed' or row['verdict'] is not None:
            raise ValueError('invalid judge result status')
        joined.append(dict(row, **m, family=family_of(cases[m['case_id']])))

    def groups(field):
        out = {}
        for name in sorted({r[field] for r in joined}):
            selected = [r for r in joined if r[field] == name]
            graded = [r for r in selected if r['status'] == 'graded']
            counts = {q: dict(Counter(r['verdict'][q] for r in graded)) for q in LABELS}
            out[name] = dict(scheduled=len(selected), graded=len(graded), failed=len(selected)-len(graded),
                             correct_percent_of_scheduled=100 * counts['correctness'].get('correct', 0) / len(selected),
                             counts=counts)
        return out
    return dict(schema_version='railway-judged-summary/1', items=joined, arms=groups('arm'), families=groups('family'))


def summary_markdown(summary):
    lines = ['# Independent judged results', '', 'Failures remain in scheduled denominators. Counts cover only the selected items.', '']
    for field in ('arms', 'families'):
        lines += [f'## {field.title()}', '', '| Group | Scheduled | Graded | Failed | Correct % of scheduled | Correctness / behaviour / support counts |', '|---|---:|---:|---:|---:|---|']
        for name, g in summary[field].items():
            lines.append(f"| {name} | {g['scheduled']} | {g['graded']} | {g['failed']} | {g['correct_percent_of_scheduled']:.2f} | {g['counts']} |")
        lines.append('')
    return '\n'.join(lines)

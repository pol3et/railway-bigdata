"""Balanced arm/family sampling and an A5 view of actual answer artifacts."""
from __future__ import annotations

import importlib.util
import json
import random
from collections import defaultdict

from .contracts import A5, digest, lane_path, now, unique_index, validate_a5, write_json
from .prompt import blind
from .grading import family_of


def sample_items(items, mapping, cases, *, count, seed):
    if count < 1:
        raise ValueError('count must be positive')
    unique_index(items, 'id')
    rng = random.Random(seed)
    strata = defaultdict(list)
    for item in items:
        m = mapping[item['id']]
        strata[(m['arm'], family_of(cases[m['case_id']]))].append(item)
    for group in strata.values():
        group.sort(key=lambda i: i['id'])
        rng.shuffle(group)
    # Equal allocation per nonempty arm/family cell, redistributing exhausted cells.
    selected = []
    while len(selected) < min(count, len(items)):
        keys = sorted(k for k, v in strata.items() if v)
        rng.shuffle(keys)
        for key in keys:
            if len(selected) == min(count, len(items)):
                break
            selected.append(strata[key].pop())
    rng.shuffle(selected)
    return selected


def key_view(item):
    expected = item['expected']
    kind = expected.get('kind')
    targets = expected.get('targets', [])
    value = targets[0].get('value') if len(targets) == 1 else None
    unit = targets[0].get('unit') if len(targets) == 1 else None
    text = expected.get('text') or expected.get('semantic')
    if not text and targets:
        text = '; '.join(f"{t.get('id', 'Value')}: {t.get('value')} {t.get('unit', '')} ({t.get('period', 'period not specified')})" for t in targets)
    if not text:
        rubric = item.get('rubric') or {}
        text = rubric.get('semantic_rubric') or rubric.get('refusal_rubric') or json.dumps(blind(expected), ensure_ascii=False)
    display_kind = 'value' if kind == 'value' else 'chart' if expected.get('effects') else 'behaviour'
    return dict(kind=display_kind, text=text, value=value, unit_en=unit)


def source_text(source):
    parts = [source.get('publisher'), source.get('title_en'), source.get('locator'),
             source.get('excerpt_en') or source.get('excerpt_original')]
    table = source.get('table') or {}
    if table:
        parts.append(' | '.join(table.get('columns', [])))
        parts.extend(' | '.join(str(v) for v in row) for row in table.get('rows', []))
        parts.append(table.get('flag_legend_en'))
    return '\n'.join(str(p) for p in parts if p)


def answer_view(item):
    answer = item.get('answer')
    if answer is None:
        return dict(text='No answer artifact was returned.', numbers=[], citations=[], chart=None)
    texts = [c['text'] for c in answer.get('claims', [])]
    texts.extend(f"{v['aspect']}: {v['label']}. {v.get('basis', '')}" for v in answer.get('verdicts', []))
    texts.extend(c['detail'] for c in answer.get('coverage', []) if c.get('detail'))
    texts.extend(answer.get('limitations', []))
    if answer.get('question'):
        texts.append('Clarification: ' + json.dumps(blind(answer['question']), ensure_ascii=False))
    if answer.get('widget_refs'):
        texts.append('The answer references a chart or widget, but its rendered contents are not present in this export.')
    if answer.get('next_actions'):
        texts.append('Suggested next actions: ' + json.dumps(blind(answer['next_actions']), ensure_ascii=False))
    text = '\n\n'.join(dict.fromkeys(texts)) or 'The returned answer contains no displayable text.'
    if item.get('checked_values'):
        text += '\nResolved answer values: ' + json.dumps(blind(item['checked_values']), ensure_ascii=False)
    if item.get('checked_quotes'):
        text += '\nResolved answer quotations: ' + '\n'.join(str(v) for v in item['checked_quotes'].values())
    citations = []
    # Never promote held/key sources to citations. Only resolved actual answer evidence counts.
    for ident, evidence in (item.get('checked_evidence') or {}).items():
        excerpt = evidence.get('excerpt_en') or evidence.get('content') or evidence.get('facts')
        if not isinstance(excerpt, str):
            excerpt = json.dumps(blind(excerpt), ensure_ascii=False)
        citations.append(dict(id=ident, publisher=str(evidence.get('publisher', 'Publisher not recorded')),
                              title_en=str(evidence.get('title_en') or evidence.get('title') or 'Cited evidence'),
                              locator=str(evidence.get('locator', 'Location not recorded')),
                              excerpt_en=excerpt, excerpt_original=None))
    # The blinded contract exports references but not final widget series. Never fabricate a chart.
    return dict(text=text, numbers=[], citations=citations, chart=None)


def build_bundle(items, mapping, cases, *, seed, run_id):
    views = []
    for item in items:
        meta = cases[mapping[item['id']]['case_id']]
        item = dict(blind({k: v for k, v in item.items() if k != 'id'}, {m['arm'] for m in mapping.values()}), id=item['id'])
        if meta.get('language') != 'en':
            raise ValueError('A5 requires an English question; no unverified translations are generated')
        briefing = 'Compare the answer below with the key. Grade the answer itself, including what it failed to answer. Reference sources below show what was held; only the Sources shown section contains citations from the answer.'
        if item.get('input_context'):
            briefing += '\nPrior public context:\n' + json.dumps(blind(item['input_context']), ensure_ascii=False)
        if item.get('sources'):
            briefing += '\nHeld reference sources:\n' + '\n\n'.join(source_text(source) for source in item['sources'].values())
        views.append(dict(item_id=item['id'], case_id='blinded-' + item['id'], question_en=item['question'],
                          question_original=None, briefing=briefing, answer_key=key_view(item), system_answer=answer_view(item)))
    bundle = dict(schema_version='railway-judge-check-bundle/1', bundle_id='judge-' + digest(dict(ids=[i['id'] for i in items], seed=seed, run=run_id, content=views))[:24],
                  created_at=now(), run_id='blinded-' + digest(run_id)[:16], seed=seed, items=views)
    validate_a5(bundle, 'bundle')
    return bundle


def write_bundle(bundle, out_dir):
    out_dir = lane_path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / 'bundle.json'
    page = out_dir / 'judge-check.html'
    if target.exists() or page.exists():
        raise ValueError('bundle/page already exists; use a fresh output directory')
    spec = importlib.util.spec_from_file_location('_judge_a5_page', A5 / 'build_page.py')
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    builder.validate_bundle(bundle)
    write_json(target, bundle)
    builder.build(bundle, page)
    # Keep multiline source cards readable without changing Andrey's task/template.
    html = page.read_text(encoding='utf-8').replace('</style>', '.brief, .key .big, .answer p, .cite blockquote { white-space: pre-wrap; }\n</style>', 1)
    page.write_text(html, encoding='utf-8')
    return target, page

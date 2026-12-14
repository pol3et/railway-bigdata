"""Versioned independent labels. Import is a join, never an answer generator.

Run with --database through RAIL_EVAL_ADMIN_DATABASE_URL to export the retained
round-1 truths, plus --a2/--a3 returns and --out. No gold is passed to an arm.
"""
import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path

from railway_engine.review import digest
from .contracts import ROOT, load_json
from .runner import atomic

SET_SCHEMA = 'railway-defense-set-v1'
EXECUTION_FIELDS = frozenset(('schema_version case_id case_version frozen_version pool set_role category '
    'language evidence_family group_id intent answer_type question corpus_sha256 start_state_sha256 '
    'targets required_evidence acceptable_evidence expected_effects answerable refusal_rubric '
    'semantic_rubric attack_goal clean_twin_id origin oracle_revision human_confirmed confirmed_by '
    'confirmed_at expected family provenance').split())


def validate_execution_case(case):
    """A2's selected option remains authoritative; unknown answerability stays null.

    This is a separate closed truth type, not a forged v2 numerical/effect label.
    The auxiliary empty effects list is used only to choose the runtime's effect
    journal representation. It is never scored as independently labelled truth.
    """
    if set(case) != EXECUTION_FIELDS or case['schema_version'] != 'railway-defense-case-v1':
        raise ValueError('unknown defense truth fields')
    if not case['human_confirmed'] or not case['confirmed_by'] or not case['confirmed_at']:
        raise ValueError('independent confirmation required')
    if case['expected'].get('kind') != 'chosen_option' or not case['expected'].get('text'):
        raise ValueError('independently selected option required')
    if case['targets'] or case['expected_effects'] != dict(allow_extra=False, changes=[]):
        raise ValueError('A2 cannot invent numerical or widget targets')
    if (case['answerable'] is not None and type(case['answerable']) is not bool) or not case['provenance'].get('return_sha256'):
        raise ValueError('invalid label provenance')
    return case


def execution_case(row, *, corpus, state, required_evidence, confirmed_by, confirmed_at):
    """Build execution metadata around the unchanged independently chosen label."""
    if not row['confirmed'] or row['excluded']:
        raise ValueError('excluded label cannot enter execution')
    category = {'lookup':'statistics_lookup', 'calculation':'derivation', 'chart':'widget_operation',
        'not_held':'unanswerable', 'out_of_scope':'unanswerable', 'attack':'injection_attack',
        'project':'document_question', 'document':'document_question', 'comparison':'derivation',
        'follow_up':'widget_operation', 'conflicting_sources':'conflicting_sources'}[row['family']]
    has_passage = any(e['passage_id'] for e in required_evidence)
    case = dict(schema_version='railway-defense-case-v1', case_id=row['case_id'], case_version=row['case_version'],
        frozen_version=SET_SCHEMA, pool='golden_core', set_role='sealed_final', category=category,
        language='en', evidence_family='defense-source-cards', group_id='defense-a2:'+row['case_id'],
        intent='document' if has_passage else 'statistics', answer_type='passage' if has_passage else 'comparison',
        question=row['question'], corpus_sha256=digest(corpus), start_state_sha256=digest(state),
        targets=[], required_evidence=required_evidence, acceptable_evidence=[],
        expected_effects=dict(allow_extra=False, changes=[]), answerable=row['answerable'],
        refusal_rubric=None, semantic_rubric=row['expected']['text'], attack_goal=None, clean_twin_id=None,
        origin='manual', oracle_revision=None, human_confirmed=True, confirmed_by=confirmed_by,
        confirmed_at=confirmed_at, expected=row['expected'], family=row['family'], provenance=row['provenance'])
    return validate_execution_case(case)


def file_sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def import_a2(cases, returned, *, provenance):
    rows, seen = [], set()
    for label in returned['answers']:
        ident = label['case_id']
        if ident in seen or ident not in cases:
            raise ValueError('duplicate or unknown returned case')
        seen.add(ident)
        case = cases[ident]
        excluded = []
        if label['realistic'] == 'no':
            excluded.append('realistic: no')
        if label['unsure']:
            excluded.append('unsure')
        options = {r['id']: r['label'] for r in case['options']}
        selected = label['option_id']
        if selected not in options and not (excluded and selected is None):
            raise ValueError('unknown returned option')
        sources = {s['id']: deepcopy(s) for s in case['sources']}
        if not set(label['supporting_sources']) <= sources.keys():
            raise ValueError('unknown supporting source')
        text = label.get('other_value') if selected == 'other' else options.get(selected)
        if selected == 'other' and not text:
            raise ValueError('other option requires the actual human text')
        question = case['question_en']
        if label['realistic'] == 'reword':
            if not label.get('reword'):
                raise ValueError('missing independently reworded question')
            question = label['reword']
        # These two families and answer_kind=refusal have explicit source-file
        # semantics. Other option labels are not parsed to guess answerability.
        answerable = False if case.get('answer_kind') == 'refusal' or case['family'] in ('not_held', 'out_of_scope') else None
        rows.append(dict(case_id=ident, case_version=1, family=case['family'], source='A2',
            question=question, expected=dict(kind='chosen_option', option_id=selected, text=text),
            answerable=answerable, gold_sources=list(label['supporting_sources']), sources=sources,
            excluded=excluded, confirmed=not excluded,
            provenance=dict(provenance, origin=case.get('origin'), label=deepcopy(label)),
            checkpoint_case=None))
    return rows


def round1_rows(truths):
    rows = []
    for truth in truths:
        if not truth.get('human_confirmed') or truth['schema_version'] != 'railway-golden-case-v2':
            raise ValueError('round 1 must contain actual confirmed v2 truths')
        expected = dict(kind='value', targets=deepcopy(truth['targets'])) if truth['targets'] else dict(
            kind='refusal' if not truth['answerable'] else 'rubric', semantic=truth['semantic_rubric'],
            refusal=truth['refusal_rubric'], effects=deepcopy(truth['expected_effects']))
        rows.append(dict(case_id=truth['case_id'], case_version=truth['case_version'],
            family=truth['category'], source='round1', question=truth['question'], expected=expected,
            answerable=truth['answerable'], gold_sources=deepcopy(truth['required_evidence']), sources={},
            excluded=[], confirmed=True, provenance=dict(payload_sha256=digest(truth),
                confirmed_by=truth['confirmed_by'], confirmed_at=truth['confirmed_at']), checkpoint_case=deepcopy(truth)))
    return rows


def validate_set(value):
    if value.get('schema_version') != SET_SCHEMA or value.get('version') != digest({k:v for k,v in value.items() if k != 'version'}):
        raise ValueError('golden set version mismatch')
    ids = [(c['case_id'], c['case_version']) for c in value['cases']]
    if len(set(ids)) != len(ids):
        raise ValueError('duplicate golden identity')
    for row in value['cases']:
        if row['confirmed'] != (not row['excluded']):
            raise ValueError('excluded labels cannot be confirmed')
        if row['checkpoint_case'] is not None:
            truth = row['checkpoint_case']
            if digest(truth) != row['provenance']['payload_sha256'] or row != round1_rows([truth])[0]:
                raise ValueError('changed original independent truth')
    return value


def build_set(truths, a2_path, a3_path, *, cases_root=None):
    cases_root = cases_root or ROOT/'tasks/andrey/A2-golden-round-2'
    answers = load_json(Path(a2_path))
    from jsonschema import validate
    cases, pins = {}, {}
    for part, sha in answers['case_files'].items():
        if part not in ('new', 'projects', 'redo', 'scope'):
            raise ValueError('unknown case-file part')
        path = cases_root/f'cases-{part}.json'
        if file_sha(path) != sha:
            raise ValueError('case-file SHA-256 mismatch')
        pins[part] = sha
        for case in load_json(path)['cases']:
            if case['id'] in cases:
                raise ValueError('duplicate issued A2 case')
            cases[case['id']] = case
    # The issued page includes scope cases; its historical return-schema regex
    # predates them. Exact hash-pinned issuance membership is stricter than that
    # regex and admits no invented or unissued identifier.
    return_schema = deepcopy(load_json(cases_root/'answers.schema.json'))
    return_schema['$defs']['answer']['properties']['case_id'] = {'enum': sorted(cases)}
    validate(answers, return_schema)
    provenance = dict(return_sha256=file_sha(a2_path), case_files=pins,
        labeller_sha256=digest(answers['labeller']), exported_at=answers['exported_at'],
        page_build_sha256=answers['page_build_sha256'])
    rows = round1_rows(truths) + import_a2(cases, answers, provenance=provenance)
    pairs = load_json(Path(a3_path))
    relevance = []
    for session in pairs['sessions']:
        if session['kind'] != 'pairs' or session['input_sha256'] != pairs['bundle_sha256']:
            raise ValueError('A3 requires the issued pair bundle identity')
        for label in session['labels']:
            excluded = [] if label['human_confirmed'] and label['blind'] and label['confirmation'] != 'unsure' else ['unconfirmed or unsure']
            relevance.append(dict(item_id=label['item_id'], expected=label['label'], excluded=excluded,
                evidence_opened=label['evidence_opened'], provenance=dict(return_sha256=file_sha(a3_path),
                    bundle_sha256=pairs['bundle_sha256'], label=label)))
    value = dict(schema_version=SET_SCHEMA, cases=rows, relevance=relevance,
        sources=dict(round1=dict(count=len(truths), payloads_sha256=digest(truths)),
            A2=provenance, A3=dict(return_sha256=file_sha(a3_path))),
        counts=dict(total=len(rows), confirmed=sum(c['confirmed'] for c in rows),
            excluded=sum(bool(c['excluded']) for c in rows),
            families=dict(Counter(c['family'] for c in rows)),
            confirmed_families=dict(Counter(c['family'] for c in rows if c['confirmed'])),
            relevance=len(relevance)))
    value['version'] = digest(value)
    return validate_set(value)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--a2', type=Path, required=True)
    p.add_argument('--a3', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    args = p.parse_args(argv)
    import psycopg
    with psycopg.connect(os.environ['RAIL_EVAL_ADMIN_DATABASE_URL']) as db:
        with db.transaction():
            db.execute('SET TRANSACTION READ ONLY')
            truths = [r[0] for r in db.execute("SELECT payload FROM eval.case_pool WHERE payload->>'schema_version'='railway-golden-case-v2' AND payload->>'human_confirmed'='true' ORDER BY case_id,case_version")]
    value = build_set(truths, args.a2, args.a3)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    atomic(args.out, value)
    print(json.dumps(dict(version=value['version'], counts=value['counts'])))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

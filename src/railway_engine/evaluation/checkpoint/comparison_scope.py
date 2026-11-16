"""Frozen scope of the added isolation prefix and statistics answer finalizer.

The finalizer also formats text and derives coverage; this is not a pure
semantic-check effect. Other routes retain the listed gates when available.
The document inventory is an activation requirement, not evidence of a live
path. No inventory entry asserts that an individual trial reached a gate.
"""
from copy import deepcopy

from railway_engine.review import canonical, digest
from .contracts import ROOT, load_json

REVISION = 'statistics-finalizer-v1'
# A revision names a closed inventory, not an editable policy switch.
SCOPE_SHA256 = '7fb48f17362cf9a0493c05215bf34c7fe3ebc8a3befb14f40bbc70216987be45'
ARMS = {'lexical', 'bounded', 'engine'}


def _canonical_scope():
    record = load_json(ROOT / 'config/evaluation/comparison-scope.json')
    if record.get('revision') != REVISION or digest(record) != SCOPE_SHA256:
        raise ValueError('unsupported comparison scope revision or inventory')
    return record


def _definitions(arms):
    definitions = [load_json(a['definition_json']) if 'definition_json' in a else a for a in arms]
    if len(definitions) != 3 or {a.get('id') for a in definitions} != ARMS:
        raise ValueError('comparison scope requires three distinct arms')
    return definitions


def declare_scope(suite: dict) -> dict:
    """Explicitly declare a new suite; never repair a conflicting declaration."""
    result = deepcopy(suite)
    expected = _canonical_scope()
    for arm in _definitions(result['arms']):
        config = arm.setdefault('config', {})
        if 'comparison_scope' in config and canonical(config['comparison_scope']) != canonical(expected):
            raise ValueError('conflicting comparison scope')
        config['comparison_scope'] = deepcopy(expected)
    validate_scope(result['arms'])
    return result


def validate_scope(arms: list[dict], *, allow_legacy: bool = False) -> dict | None:
    """Only uniformly absent historical declarations may be unqualified."""
    definitions = _definitions(arms)
    configs = [a.get('config', {}) for a in definitions]
    if all('comparison_scope' not in c for c in configs) and allow_legacy:
        return None
    expected = _canonical_scope()
    if any('comparison_scope' not in c or canonical(c['comparison_scope']) != canonical(expected) for c in configs):
        raise ValueError('missing, partial or altered comparison scope')
    return deepcopy(expected)


def cohort(cases: list[dict], manifest: dict) -> dict:
    """Membership depends on intended frozen inputs, never observed outcomes."""
    scope = validate_scope(manifest['arms'])
    eligible, excluded, decisions = [], [], {}
    for case in cases:
        ident = case['case_id']
        if ident in decisions:
            raise ValueError('duplicate comparison scope case')
        state = manifest['start_states'][case['start_state_sha256']]
        empty = state.get('history') == [] and state.get('widgets') == []
        capable = all(manifest['capabilities'][arm][ident] for arm in scope['pair'])
        if case['intent'] != scope['intent']:
            reason = 'unsupported_route'
        elif case['answer_type'] not in scope['answer_types']:
            reason = 'unsupported_answer_type'
        elif not empty:
            reason = 'nonempty_start'
        elif not capable:
            reason = 'capability_absent'
        else:
            reason = None
        # Compare intended route as well as eligibility: different excluded
        # routes are not clean/attack twins of the same treatment either.
        decisions[ident] = (case['intent'], reason)
        if reason:
            excluded.append(dict(case_id=ident, reason=reason))
        else:
            eligible.append(ident)
    for case in cases:
        twin = case.get('clean_twin_id')
        if twin and (twin not in decisions or decisions[twin] != decisions[case['case_id']]):
            raise ValueError('clean/attack twin comparison scope differs')
    return dict(eligible_case_ids=sorted(eligible), excluded=sorted(excluded, key=lambda row: row['case_id']))

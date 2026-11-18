"""Versioned comparison inventories; planner statistics shares host projection.

The new statistics contrast measures the isolation prefix. Both arms retain
typed compilation and host-written claims. The archived finalizer treatment
remains valid for historical offline replay, never a new planner dispatch.
The document inventory is an activation requirement, not evidence of a live
path. No inventory entry asserts that an individual trial reached a gate.
"""
from copy import deepcopy

from railway_engine.review import canonical, digest
from .contracts import ROOT, load_json

REVISION = 'statistics-host-projection-v3'
# A revision names a closed inventory, not an editable policy switch.
SCOPE_SHA256 = '12973a53ea1a52571d8709f9cb409fc0d46c02987aae3707968671eb25057226'
HISTORICAL = {'statistics-finalizer-v2': ('comparison-scope-v2.json',
    '0aa5bbcfbfad58c78571e097b19bc7be6f5ce20a71af1df3fe0ae022a4647650')}
ARMS = {'lexical', 'bounded', 'engine'}


def _canonical_scope(revision=None):
    revision = REVISION if revision is None else revision
    if revision == REVISION:
        filename, pinned = 'comparison-scope.json', SCOPE_SHA256
    elif revision in HISTORICAL:
        filename, pinned = HISTORICAL[revision]
    else:
        raise ValueError('unsupported comparison scope revision or inventory')
    record = load_json(ROOT / 'config/evaluation' / filename)
    if record.get('revision') != revision or digest(record) != pinned:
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
    revisions = {c.get('comparison_scope', {}).get('revision') for c in configs}
    if len(revisions) != 1:
        raise ValueError('missing, partial or altered comparison scope')
    expected = _canonical_scope(next(iter(revisions)))
    if any('comparison_scope' not in c or canonical(c['comparison_scope']) != canonical(expected) for c in configs):
        raise ValueError('missing, partial or altered comparison scope')
    return deepcopy(expected)


def require_live_scope(arms):
    scope = validate_scope(arms, allow_legacy=True)
    if scope is not None and scope['revision'] != REVISION:
        raise ValueError('historical comparison scope is for offline replay only')
    return scope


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

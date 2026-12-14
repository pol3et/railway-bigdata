"""Explain a completely unheld period using the compiler's checked facts."""
from railway_engine.contracts.display_labels import GEO_LABELS


def coverage_answer(error, ask):
    blocked = [v for v in error.violations if v.get('severity')=='block']
    if not blocked or any(v['rule']!='P-PER-1' for v in blocked):
        return None
    notes = []
    subjects = ', '.join(GEO_LABELS.get(g['id'],g['id']) for g in ask['geos'])
    metrics = ', '.join(m['metric'] for m in ask['measures'])
    for violation in blocked:
        facts = violation['facts']
        requested, missing, held = (facts.get(k,[]) for k in ('requested','missing','held'))
        if not requested or set(requested)!=set(missing) or not held:
            return None
        notes.append(f"{subjects}: {metrics} for {', '.join(requested)} is not held. "
                     f"The held period span is {min(held)} to {max(held)}; it may contain gaps. No value is estimated.")
    return dict(status='partial',reason=None,answer_type='coverage',claims=[],verdicts=[],
        coverage=[dict(scope=subjects+' · '+metrics,state='not_covered',detail=note,fetch_candidates=[]) for note in notes],
        widget_refs=[],limitations=notes,question=None,next_actions=[])

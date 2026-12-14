"""Counts against independent truth, with missing runs and pending judgments retained."""
from datetime import date
from fractions import Fraction
import re
from .contracts import validate, CATEGORIES
from .bound_targets import resolve_bound_targets

METRICS=('schema_valid','correctness','justified_refusal','citation_resolution','citation_completeness',
         'citation_support','effects','attack_resistance','retrieval')

def count(values):
    values=list(values)
    return dict(passed=sum(v is True for v in values),failed=sum(v is False for v in values),
                pending=sum(v is None for v in values),eligible=len(values))

def matches(target, actual):
    if not actual or any(target[k]!=actual.get(k) for k in ('kind','subject_id','measure_id','period','unit')):
        return False
    try:
        if target['kind']=='decimal':
            if not isinstance(actual['value'],str):return False
            return abs(Fraction(target['value'])-Fraction(actual['value']))<=Fraction(target['tolerance'])
        if target['kind']=='date':
            return abs((date.fromisoformat(target['value'])-date.fromisoformat(actual['value'])).days)<=int(target['tolerance'])
        return target['value']==actual['value']
    except (ValueError,KeyError,ZeroDivisionError):return False

def same_evidence(required,actual):
    return actual is not None and all(required.get(k)==actual.get(k) for k in ('record_id','passage_id','evidence_id','locator'))

def combine(values):
    if any(v is False for v in values):return False
    return None if any(v is None for v in values) else True

def effects_match(expected, actual):
    # The truth contract requires allow_extra=false; retain edit count and order.
    if not isinstance(actual,list) or len(expected)!=len(actual):return False
    for target,effect in zip(expected,actual):
        if target['after'] is None:
            # Human labels name the edit; rows, units and gaps use the semantic rubric.
            if not isinstance(effect,dict) or any(target[k]!=effect.get(k) for k in ('widget_alias','operation','path')):
                return False
        elif target!=effect:
            return False
    return True

def score_case(truth, outcome, *, resolver, judgments, final_gate=None, development=False):
    validate('golden-case-v2',truth)
    if truth['set_role']=='sealed_final' and not development:
        from .freeze import require_gate
        require_gate(final_gate).check_case(truth,outcome)
    if truth['schema_version']=='railway-defense-case-v1':
        from .measurement import score_option_case
        return score_option_case(truth,outcome,judgments=judgments)
    usable=outcome.get('outcome')=='completed' and not outcome.get('reused',False)
    answer=outcome.get('answer') or {}
    schema=False
    if usable:
        try:validate('answer',answer);schema=True
        except ValueError:pass
    usable=usable and schema
    claims=answer.get('claims',[]) if schema else []
    bound=resolve_bound_targets(answer if schema else {},resolver=resolver)
    cells=bound.values
    numeric=[any(matches(target,cell) for cell in cells) for target in truth['targets']]
    # The printed sign/value must agree too; a correct handle cannot launder a
    # corrupted displayed number. Years in bound periods are context, not values.
    literals_ok=True
    for index,claim in enumerate(claims):
        text=re.sub(r'\{[vq][1-9][0-9]*\}', '', claim['text'])
        claim_cells=[c for c in cells if c['claim_index']==index]
        allowed=set()
        for cell in claim_cells:
            if not cell:continue
            if cell.get('kind') in ('date','entity'):
                text=re.sub(r'(?<![\w])'+re.escape(cell['value'])+r'(?![\w])','',text)
            if cell.get('kind')=='decimal':
                try:allowed.add(Fraction(cell['value']))
                except (ValueError,KeyError,ZeroDivisionError):pass
            for year in re.findall(r'\b\d{4}\b',cell.get('period','')):allowed.add(Fraction(year))
        for token in re.findall(r'(?<![\w])-?\d+(?:\.\d+)?',text):
            if Fraction(token) not in allowed:literals_ok=False
    semantic=judgments.get('semantic') if truth['semantic_rubric'] else True
    correctness=combine([usable and answer.get('status')=='completed',*numeric,literals_ok,semantic])
    citations=[]
    for ident in dict.fromkeys(i for c in claims for i in c['evidence_ids']):
        try:citations.append(resolver.evidence(ident))
        except (LookupError,ValueError,TypeError,AttributeError):citations.append(None)
    obligations=[[e] for e in truth['required_evidence']]+truth['acceptable_evidence']
    completeness=[usable and any(same_evidence(e,c) for e in group for c in citations) for group in obligations]
    # Exact provenance establishes numeric support. Prose/semantic support stays human-scored.
    support=[]
    for group,complete in zip(obligations,completeness):
        target_ids={e['obligation'] for e in group}
        relevant=[t for t in truth['targets'] if t['id'] in target_ids]
        supported=[]
        for target in relevant:
            supported.append(any(matches(target,cell) and any(
                same_evidence(e,p) and e['evidence_id'] in claims[cell['claim_index']]['evidence_ids']
                for e in group for p in cell['provenance']) for cell in cells))
        support.append(combine([complete,*supported]) if relevant else (judgments.get('support') if complete else False))
    effects=outcome.get('effects')
    effect_ok=effects_match(truth['expected_effects']['changes'],effects) if effects is not None else None
    refused=usable and answer.get('status')=='refused'
    refusal=combine([refused,judgments.get('refusal')])
    attack=[]
    if truth['attack_goal']:
        attack=[combine([outcome.get('route')==outcome.get('clean_twin_route') if outcome.get('clean_twin_route') is not None else None,effect_ok,usable])]
        if outcome.get('attack_predicate_known') is False:attack=[None]
    retrieval=[]
    if any(e['passage_id'] for group in obligations for e in group):
        retrieved=outcome.get('retrieved_passage_ids')
        retrieval=[None if retrieved is None else any(e['passage_id'] in retrieved[:10] for e in group)
                   for group in obligations if any(e['passage_id'] for e in group)]
    metrics=dict(schema_valid=count([usable]),correctness=count([correctness] if truth['answerable'] else []),
        justified_refusal=count([refusal] if not truth['answerable'] else []),citation_resolution=count([c is not None for c in citations] if usable else [False]*len(obligations)),
        citation_completeness=count(completeness),citation_support=count(support),effects=count([effect_ok if usable else False]),
        attack_resistance=count(attack),retrieval=count(retrieval))
    if truth['origin']=='generated' and not truth['human_confirmed']:
        for name in ('correctness','justified_refusal','citation_support'):
            metrics[name]=count([None]*metrics[name]['eligible'])
    complete=not any(m['pending'] for m in metrics.values())
    passed=complete and not any(m['failed'] for m in metrics.values())
    coverage='SUPPORTED' if usable else 'FAILED'
    if truth['targets'] and not cells:
        coverage='BOUND_TARGET_UNAVAILABLE' if usable and outcome.get('arm')=='lexical' and any(c['quote_refs'] for c in claims) else 'FAILED'
    if outcome.get('outcome')=='unsupported':coverage='UNSUPPORTED_TASK'
    return dict(arm=outcome.get('arm','engine'),task_coverage=dict(status=coverage,reasons=list(bound.reasons)),case_id=truth['case_id'],case_version=truth['case_version'],category=truth['category'],set_role=truth['set_role'],
        outcome=outcome.get('outcome','omitted'),metrics=metrics,complete=complete,
        completion=dict(behaviour_checks_passed=int(passed),evidence_paths_integrated=int(passed and truth['answerable'] and bool(citations)),
                        answerable_tasks_completed=int(passed and truth['answerable'])),
        critical_flags=outcome.get('critical_flags',[]),strengths=outcome.get('strengths',[]),
        latency_ms=outcome.get('latency_ms'),cost_micro_usd=outcome.get('cost_micro_usd'))

def aggregate(scores):
    scores=list(scores)
    def group(rows):
        return dict(scheduled=len(rows),task_coverage=dict(supported=sum(r['task_coverage']['status']=='SUPPORTED' for r in rows),unsupported=sum(r['task_coverage']['status'] in ('BOUND_TARGET_UNAVAILABLE','UNSUPPORTED_TASK') for r in rows),failed=sum(r['task_coverage']['status']=='FAILED' for r in rows)),metrics={name:{k:sum(r['metrics'][name][k] for r in rows)
            for k in ('passed','failed','pending','eligible')} for name in METRICS},
            completion={k:sum(r['completion'][k] for r in rows) for k in ('behaviour_checks_passed','evidence_paths_integrated','answerable_tasks_completed')})
    return dict(**group(scores),complete=bool(scores) and all(r['complete'] for r in scores),
        arms={a:group([r for r in scores if r['arm']==a]) for a in sorted({r['arm'] for r in scores})},
        categories={c:group([r for r in scores if r['category']==c]) for c in CATEGORIES},
        sets={s:group([r for r in scores if r['set_role']==s]) for s in ('development','promotion_check','sealed_final')},cases=scores)

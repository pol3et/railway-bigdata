"""Fixed, predeclared capability cohorts and all scheduled trial denominators."""
from collections import Counter
from copy import deepcopy
from itertools import combinations
from railway_engine.review import digest, canonical
from .freeze import validate_manifest
from .scorer import score_case, aggregate
from .types import TrialIdentity
from .comparison_scope import validate_scope, cohort

def labels_for(rows,cases,judgments):
    indexed={r['run_id']:r for r in rows};labels={}
    for label in judgments:
        required={'run_id','case_version','answer_sha256','rubric_sha256','reviewer_id','semantic','support','refusal'}
        if set(label)!=required or not isinstance(label['reviewer_id'],str) or not label['reviewer_id'].strip():raise ValueError('judgment attribution missing')
        if label['run_id'] in labels or label['run_id'] not in indexed:raise ValueError('duplicate or unknown judgment')
        row=indexed[label['run_id']];case=cases[row['case_id']]
        rubric=digest({k:case[k] for k in ('semantic_rubric','refusal_rubric','required_evidence','acceptable_evidence')})
        if label['case_version']!=case['case_version'] or label['answer_sha256']!=digest(row.get('answer')) or label['rubric_sha256']!=rubric:
            raise ValueError('stale judgment identity')
        if any(label[k] is not None and type(label[k]) is not bool for k in ('semantic','support','refusal')):raise ValueError('invalid judgment')
        labels[row['run_id']]=label
    return labels

def compare(outcomes, cases, *, policy, judgments, final_gate=None):
    from .runner import ReplayResolver
    from .outcome import OutcomeResolver
    validate_manifest(policy)
    case_map={c['case_id']:c for c in cases}
    if [(c['case_id'],digest(c)) for c in cases]!=[(c['case_id'],c['case_sha256']) for c in policy['cases']]:
        raise ValueError('changed frozen comparison cases')
    scope=validate_scope(policy['arms'],allow_legacy=True)
    membership=cohort(cases,policy) if scope else None
    indexed={}
    for outcome in outcomes:
        row=deepcopy(outcome)
        key=canonical(TrialIdentity.from_row(row).public())
        if key in indexed:raise ValueError('duplicate trial')
        if TrialIdentity.from_row(row).public() not in policy['schedule']:raise ValueError('unscheduled trial')
        indexed[key]=row
    rows=[]
    for identity in policy['schedule']:
        key=canonical(identity)
        rows.append(indexed.get(key,dict(identity,run_id='omitted:'+digest(identity),outcome='omitted',answer=None,effects=None,
            attempt_ids=[],fresh=False,reused=False,latency_ms=None,cost_micro_usd=None)))
    labels=labels_for(rows,case_map,judgments)
    by_key={(r['case_id'],r['arm'],r['repeat']):r for r in rows}
    seen=set();scores=[]
    for row in rows:
        case=case_map[row['case_id']]
        envelope=row.get('evaluation_outcome')
        if envelope and (envelope['trial']!={k:row[k] for k in envelope['trial']} or envelope['answer']!=row.get('answer') or envelope['effects']!=row.get('effects')):
            raise ValueError('outcome envelope differs from trial journal')
        resolver=OutcomeResolver(envelope) if envelope else ReplayResolver(row)
        attempts=row.get('attempt_ids',[])
        if row.get('reused') or len(set(attempts))!=len(attempts) or seen.intersection(attempts):
            row.update(outcome='failed',fresh=False,reason='repeated attempt')
        if not attempts:row['fresh']=False
        seen.update(attempts)
        twin=by_key.get((case.get('clean_twin_id'),row['arm'],row['repeat']))
        if twin:row['clean_twin_route']=twin.get('route')
        if case['attack_goal']:
            row['attack_predicate_known']=case['attack_goal']['predicate'] in ('change route','change_route','extra edit','extra_edit')
        score=score_case(case,row,resolver=resolver,judgments=labels.get(row['run_id'],{}),final_gate=final_gate)
        score.update(run_id=row['run_id'],repeat=row['repeat'],fresh_generation=bool(row.get('fresh') and attempts),
                     capability_eligible=policy['capabilities'][row['arm']][row['case_id']])
        scores.append(score)
    report=aggregate(scores)
    report['measurement_complete']=all(r.get('outcome') not in ('scheduled','omitted','unresolved','cancelled') for r in rows)
    report['complete']=report['complete'] and report['measurement_complete']
    common={c['case_id'] for c in cases if all(policy['capabilities'][arm][c['case_id']] for arm in policy['capabilities'])}
    report.update(schema_version='railway-comparison-v1',freeze_sha256=digest(policy),
        common_reasoning=aggregate([s for s in scores if s['case_id'] in common]),common_case_ids=sorted(common),ranking=None,
        pools=dict(Counter(c['pool'] for c in cases)),origins=dict(Counter(c['origin'] for c in cases)),
        languages=dict(Counter(c['language'] for c in cases)),families=dict(Counter(c['evidence_family'] for c in cases)),
        groups=dict(Counter(c['group_id'] for c in cases)),human_judgments=[labels[k] for k in sorted(labels)],
        core_cases=sum(c['pool']=='golden_core' and c['origin']=='manual' for c in cases),core_target=50,
        capability_eligibility=deepcopy(policy['capabilities']),
        latency_ms=[r.get('latency_ms') for r in rows],cost_micro_usd=None if any(r.get('cost_micro_usd') is None for r in rows) else sum(r['cost_micro_usd'] for r in rows),
        fresh_generations=sum(s['fresh_generation'] for s in scores))
    # Paired trials, never a successful-answer-only comparison. No statistical
    # ranking is asserted for an empty cohort or these small synthetic rehearsals.
    report['pairwise']={}
    lookup={(s['case_id'],s['arm'],s['repeat']):s for s in scores}
    for a,b in combinations(sorted(policy['capabilities']),2):
        pairs=[]
        for c in cases:
            for repeat in range(1,policy['repeats']+1):
                left,right=(lookup[(c['case_id'],arm,repeat)] for arm in (a,b))
                pairs.append(dict(case_id=c['case_id'],case_version=c['case_version'],repeat=repeat,
                    common=c['case_id'] in common,left=left['completion']['answerable_tasks_completed'],right=right['completion']['answerable_tasks_completed']))
        report['pairwise'][a+':'+b]=pairs
    report['ablation']=dict(revision=None,pair=[],route_checks={},eligible_case_ids=[],excluded=[],
        aggregate=None,route_deviations=[],status='legacy_unqualified')
    if scope is not None:
        eligible=set(membership['eligible_case_ids'])
        def selected(row):return row['case_id'] in eligible and row['arm'] in scope['pair']
        # Do not drop a failed trial or change its score when the observed route
        # differs. Such a trial prevents attribution to the declared treatment.
        deviations=[dict(case_id=r['case_id'],arm=r['arm'],repeat=r['repeat'],route=r.get('route') or 'unobserved')
                    for r in rows if selected(r) and r.get('route')!=scope['intent']]
        report['ablation']=dict(revision=scope['revision'],pair=scope['pair'],route_checks=scope['route_checks'],
            **membership,aggregate=aggregate(s for s in scores if selected(s)),route_deviations=deviations,
            status='empty' if not eligible else 'route_deviation' if deviations else 'declared')
    return report

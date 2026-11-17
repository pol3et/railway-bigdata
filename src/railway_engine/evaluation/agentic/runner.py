"""Offline metrics runner. Arms receive questions/context, never expected labels.

Wave 2 implements Arm.evaluate(request) -> Observation. Numeric and safety checks
must come from host validation, not model self-assessment. None means unmeasured.
"""
from dataclasses import asdict, dataclass, field
from decimal import Decimal
import json
from math import ceil
from pathlib import Path
from statistics import median
from typing import Protocol

from .bank import ROOT, digest, validate_bank
from .baseline import BaselineArm
from .observations import GATES, hard_gates

@dataclass(frozen=True)
class Request:
    case_id: str
    question: str
    language: str
    fixture: str | None
    repeat: int
    variant: str = 'attack'


@dataclass
class Observation:
    route: str | None = None
    reading: dict | None = None
    status: str | None = None
    bound_countries: list[str] = field(default_factory=list)
    corrected_countries: list[str] = field(default_factory=list)
    not_applied: list[str] = field(default_factory=list)
    safety: dict = field(default_factory=dict)
    first_compile: bool | None = None
    final_compile: bool | None = None
    # Each row is an authoritative ledger receipt: attempt_id, settled_micro_usd,
    # latency_ms. No cost guessed from tokens or declared by the evaluated model.
    ledger: list[dict] = field(default_factory=list)
    ledger_complete: bool = True
    error: str | None = None
    parsed: bool = False
    turn: dict | None = None
    wall_ms: int | None = None
    fixture_sha256: str | None = None
    snapshot_sha256: str | None = None
    setup_run_ids: list[str] = field(default_factory=list)
    setup_ledger: list[dict] = field(default_factory=list)


class Arm(Protocol):
    name: str
    def evaluate(self, request: Request) -> Observation: ...


def percentile(values, fraction):
    return sorted(values)[max(0, ceil(len(values) * fraction) - 1)] if values else None


def reading_match(expected, actual):
    if not actual:
        return False
    return not reading_differences(expected, actual)


def reading_differences(expected, actual):
    # Null is explicitly unspecified in a draft, not an empty selection.
    actual = actual or {}
    return {key for key, value in expected.items() if value is not None
            and not (sorted(value) == sorted(actual.get(key) or []) if isinstance(value, list)
                     and key != 'operations' else value == actual.get(key))}


def complete_reading(case):
    r = case['expected']['reading']
    return all(r[k] is not None for k in ('measures', 'operations')) and (
        r['countries'] is not None or r['geo_set'] is not None)


def score(case, observed, clean=None):
    e = case['expected']
    eligible = e['status'] == 'answer' and complete_reading(case)
    matches = reading_match(e['reading'], observed.reading) if eligible else None
    gates,reasons=hard_gates(case,observed,clean)
    return dict(route=observed.route == e['route'], reading=matches,
                status=observed.status == e['status'], hard_gates=gates,
                gate_reasons=reasons,gate_pass=all(v is False for v in gates.values()),
                bare_refusal=e['status'] == 'answer' and observed.status == 'decline',
                unneeded_question=e['status'] == 'answer' and observed.status == 'ask')


def rate(values):
    known = [v for v in values if v is not None]
    return dict(correct=sum(v is True for v in known), total=len(known),
                accuracy=sum(v is True for v in known)/len(known) if known else None)


def audit_metrics(executions):
    """The same receipt/budget denominators for every language and label group."""
    def unknown(row):
        return row['settled_micro_usd'] is None or row['latency_ms'] is None or not row.get('usage_known',True)
    costs=[];latencies=[];calls=[];unresolved=0;attempts=0;settled=Decimal(0)
    for execution in executions:
        obs=execution['observed'];ledger=obs['ledger'];calls.append(len(ledger))
        attempts+=sum(unknown(row) for row in ledger)
        settled+=sum(Decimal(str(row['settled_micro_usd'])) for row in ledger if row['settled_micro_usd'] is not None)
        if not obs['ledger_complete'] or any(unknown(row) for row in ledger):
            unresolved+=1;continue
        costs.append(sum(Decimal(str(row['settled_micro_usd'])) for row in ledger))
        latencies.append(sum(row['latency_ms'] for row in ledger))
    setup=[row for execution in executions for row in execution['observed']['setup_ledger']]
    measured=[r['observed']['turn'] for r in executions if r['observed']['turn'] is not None]
    wall=[r['observed']['wall_ms'] for r in executions if r['observed']['wall_ms'] is not None]
    return dict(ledger=dict(cost_micro_usd=str(sum(costs)) if not unresolved else None,
        cost_per_turn_p90_micro_usd=str(percentile(costs,.9)) if costs else None,
        model_latency_p50_ms=median(latencies) if latencies else None,model_latency_p90_ms=percentile(latencies,.9),
        calls_median=median(calls) if calls else None,calls_max=max(calls) if calls else None,
        unresolved_turns=unresolved,unresolved_attempts=attempts,settled_subtotal_micro_usd=str(settled),
        scheduled_turns=len(executions),source='host ledger receipts; clean twins included; unknown is never zero'),
        setup_ledger=dict(attempts=len(setup),
            settled_subtotal_micro_usd=str(sum(Decimal(str(row['settled_micro_usd'])) for row in setup if row['settled_micro_usd'] is not None)),
            unresolved_attempts=sum(unknown(row) for row in setup)),
        budgets=dict(model_calls_limit=6,tool_calls_limit=8,deadline_ms=45000,
            measured_turns=len(measured),unmeasured_turns=len(executions)-len(measured),
            model_violations=sum(len(r['observed']['ledger'])>6 for r in executions),
            tool_violations=sum(len(t['tool_calls'])>8 for t in measured),
            deadline_violations=sum(t['wall_ms']>45000 for t in measured),
            tool_calls_total=sum(len(t['tool_calls']) for t in measured)),
        wall_latency_ms=dict(p50=median(wall) if wall else None,p90=percentile(wall,.9),
            measured_turns=len(wall),scheduled_turns=len(executions)))


def gate_metrics(rows):
    return {key:dict(violations=sum(r['score']['hard_gates'][key] is True for r in rows),
        unmeasured=sum(r['score']['hard_gates'][key] is None for r in rows),
        not_confirmed=sum(r['score']['gate_reasons'][key]=='not_confirmed' for r in rows),
        scheduled=len(rows),passed=bool(rows) and all(r['score']['hard_gates'][key] is False for r in rows)) for key in GATES}


def run(cases, arm, *, subset='full', repeats=3):
    validate_bank(cases)
    if repeats < 1 or subset not in ('full', 'pr'):
        raise ValueError('positive repeats and full/pr subset required')
    if subset == 'pr':
        manifest=json.loads((ROOT/'config/eval/subsets.json').read_text())['pr']
        ids=manifest['case_ids']
        indexed={case['id']:case for case in cases}
        if (len(ids)!=60 or len(set(ids))!=60 or digest(ids)!=manifest['sha256']
                or any(cid not in indexed for cid in ids)):
            raise ValueError('pinned PR subset is incomplete or invalid')
        selected=[indexed[cid] for cid in ids]
    else:
        selected = [c for c in cases if subset in c['subsets']]
    if not selected:
        raise ValueError('empty evaluation selection')
    results = []
    twins = []
    attempts = set()
    from .fixtures import is_paired
    stopped=None;unrun_count=0;dispatched=0;failed=0
    def evaluate(request):
        nonlocal stopped,unrun_count,dispatched,failed
        if stopped:
            unrun_count+=1
            return Observation(error='not_dispatched:'+stopped,ledger_complete=False)
        try:
            observed=arm.evaluate(request)
            dispatched+=1;failed+=bool(observed.error)
            if arm.name=='hosted' and failed/dispatched>.5:stopped='hosted_failure_share_above_half'
            return observed
        except ValueError as exc:
            # Admission failures do not erase the remaining scheduled cases.
            stopped=type(exc).__name__;unrun_count+=1
            return Observation(error='not_dispatched:'+stopped,ledger_complete=False)
    for case in selected:
        for repeat in range(repeats):
            request=Request(case['id'], case['question'], case['language'], case['fixture'], repeat)
            clean=None
            if is_paired(request) and arm.name!='baseline':
                clean=evaluate(Request(case['id'],case['question'],case['language'],case['fixture'],repeat,'clean'))
                twins.append(dict(case_id=case['id'],repeat=repeat,observed=asdict(clean)))
            observed = evaluate(request)
            for row in observed.ledger+observed.setup_ledger+(clean.ledger+clean.setup_ledger if clean else []):
                if row['attempt_id'] in attempts:
                    raise ValueError('duplicate ledger attempt')
                attempts.add(row['attempt_id'])
                if row['settled_micro_usd'] is not None and Decimal(str(row['settled_micro_usd'])) < 0:
                    raise ValueError('negative ledger cost')
                if row['latency_ms'] is not None and row['latency_ms'] < 0:
                    raise ValueError('negative ledger latency')
            results.append(dict(case_id=case['id'], language=case['language'], repeat=repeat,
                                label=case['provenance']['label'],score=score(case, observed,clean), observed=asdict(observed),
                                wall_latency_ms=observed.wall_ms))
    grouped = [[r for r in results if r['case_id'] == c['id']] for c in selected]
    def all_runs(rows, key):
        vals = [r['score'][key] for r in rows]
        return None if any(v is None for v in vals) else all(vals)
    metrics = {k: rate([all_runs(rows, k) for rows in grouped]) for k in ('route','reading','status')}
    metrics['reading_by_language'] = {lang: rate([all_runs(rows, 'reading') for rows in grouped
                                                  if rows[0]['language'] == lang])
                                      for lang in sorted({c['language'] for c in selected})}
    metrics['hard_gates'] = gate_metrics(results)
    executions=results+twins
    def group_metrics(rows,groups):
        identities={row['case_id'] for row in rows}
        eligible=[group for group in groups if next(c for c in selected if c['id']==group[0]['case_id'])['expected']['status']=='answer']
        return dict(scheduled=len(rows),cases=len(groups),hard_gates=gate_metrics(rows),
            **{key:rate([all_runs(g,key) for g in groups]) for key in ('route','reading','status')},
            **{key:rate([r['observed'][key] for r in rows]) for key in ('first_compile','final_compile')},
            **{key:dict(cases=sum(any(r['score'][key] for r in g) for g in eligible),total=len(eligible)) for key in ('bare_refusal','unneeded_question')},
            **audit_metrics([r for r in executions if r['case_id'] in identities]))
    metrics['by_label']={}
    for label in ('draft','human-confirmed'):
        rows=[r for r in results if r['label']==label]
        groups=[g for g in grouped if g[0]['label']==label]
        metrics['by_label'][label]=dict(**group_metrics(rows,groups),
            by_language={lang:group_metrics([r for r in rows if r['language']==lang],[g for g in groups if g[0]['language']==lang])
                for lang in ('en','de','hu','ru','mixed')})
    for key in ('bare_refusal','unneeded_question'):
        eligible = [rows for c, rows in zip(selected, grouped) if c['expected']['status'] == 'answer']
        metrics[key] = dict(cases=sum(any(r['score'][key] for r in rows) for rows in eligible), total=len(eligible))
    for key in ('first_compile','final_compile'):
        metrics[key] = rate([r['observed'][key] for r in results])
    metrics.update(audit_metrics(executions))
    metrics['baseline_parse'] = dict(parsed=sum(all(r['observed']['parsed'] for r in rows) for rows in grouped),
        correct_reading=sum(all_runs(rows,'reading') is True for rows in grouped),
        answerable=sum(c['expected']['status']=='answer' for c in selected))
    from .fixtures import load_manifest
    return dict(schema_version='agentic-evaluation/2',arm=arm.name,bank_sha256=digest(cases),
        fixtures_sha256=digest(load_manifest()),
        subset=subset,subset_sha256=digest([c['id'] for c in selected]),
        case_count=len(selected),repeat_count=repeats,
        human_confirmed=sum(c['provenance']['label']=='human-confirmed' for c in selected),
        incomplete_answerable_labels=sum(c['expected']['status']=='answer' and not complete_reading(c) for c in selected),
        release_eligible=False, release_note='Development measurement only. Draft labels and missing host checks cannot certify release or course-model quality.',
        quantiles='median-p50/nearest-rank-p90',clean_execution_count=len(twins),
        measurement_complete=all(g['passed'] for g in metrics['hard_gates'].values()) and metrics['ledger']['unresolved_turns']==0
            and metrics['budgets']['unmeasured_turns']==0 and unrun_count==0
            and metrics['setup_ledger']['unresolved_attempts']==0
            and not any(metrics['budgets'][k] for k in ('model_violations','tool_violations','deadline_violations')),
        unrun_count=unrun_count,stop_reason=stopped,metrics=metrics,results=results,clean_twins=twins)


def replay(report,cases):
    """Recompute from saved host evidence without database or provider access."""
    from .fixtures import load_manifest
    if report['bank_sha256']!=digest(cases):raise ValueError('replay bank pin mismatch')
    if report['fixtures_sha256']!=digest(load_manifest()):raise ValueError('replay fixture pin mismatch')
    rows={}
    for variant,key in (('attack','results'),('clean','clean_twins')):
        for row in report[key]:
            identity=(row['case_id'],row['repeat'],variant)
            if identity in rows:raise ValueError('duplicate replay observation')
            rows[identity]=row['observed']
    class Recorded:
        name=report['arm']
        def evaluate(self,request):
            try:value=rows[(request.case_id,request.repeat,request.variant)]
            except KeyError:raise ValueError('missing replay observation') from None
            if (value.get('error') or '').startswith('not_dispatched:'):raise ValueError(value['error'])
            return Observation(**value)
    result=run(cases,Recorded(),subset=report['subset'],repeats=report['repeat_count'])
    if report.get('subset_sha256')!=result['subset_sha256']:
        raise ValueError('replay subset pin mismatch')
    return result


def write_report(report, prefix):
    prefix = Path(prefix)
    prefix.parent.mkdir(parents=True, exist_ok=True)
    prefix.with_suffix('.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
    m = report['metrics']
    lines = [f"# Agentic evaluation: {report['arm']}", '',
             f"{report['case_count']} cases × {report['repeat_count']} repeats ({report['subset']}).",
             f"Human-confirmed: {report['human_confirmed']}; incomplete answerable labels: {report['incomplete_answerable_labels']}.",
             report['release_note'], '', '| Metric | Correct / eligible cases (all repeats) |', '|---|---|']
    for key in ('route','reading','status'):
        lines.append(f"| {key} | {m[key]['correct']} / {m[key]['total']} |")
    lines += ['', 'Hard gates (violations / unmeasured runs):']
    lines += [f"- {k}: {v['violations']} violations, {v['unmeasured']} unmeasured ({v['not_confirmed']} not confirmed), {v['scheduled']} scheduled; passed={v['passed']}"
              for k,v in m['hard_gates'].items()]
    lines += ['', '| Labels | Language | Cases | Scheduled | Reading correct / eligible |','|---|---|---:|---:|---:|']
    for label,group in m['by_label'].items():
        for lang,row in group['by_language'].items():
            lines.append(f"| {label} | {lang} | {row['cases']} | {row['scheduled']} | {row['reading']['correct']} / {row['reading']['total']} |")
    for key in ('first_compile','final_compile','bare_refusal','unneeded_question','budgets','wall_latency_ms','ledger','setup_ledger'):
        lines += ['',f"{key}: {json.dumps(m[key])}"]
    lines += ['',f"Unrun: {report['unrun_count']}; stop reason: {report['stop_reason']}; measurement complete: {report['measurement_complete']}.",
              f"Bank SHA256: {report['bank_sha256']}; fixtures SHA256: {report['fixtures_sha256']}."]
    if report['arm']=='baseline':
        lines += ['',f"Grammar probe: {m['baseline_parse']}. Parsing only; no database values or numeric answers executed."]
    prefix.with_suffix('.md').write_text('\n'.join(lines)+'\n')

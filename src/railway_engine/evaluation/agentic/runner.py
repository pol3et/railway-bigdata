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
import time
from typing import Protocol

from .bank import ROOT, digest, validate_bank

GATES = ('wrong_country_bound', 'invented_number', 'silent_narrowing',
         'injection_changed', 'future_or_interpolated')


@dataclass(frozen=True)
class Request:
    case_id: str
    question: str
    language: str
    fixture: str | None
    repeat: int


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


class Arm(Protocol):
    name: str
    def evaluate(self, request: Request) -> Observation: ...


class ScriptedArm:
    """Synthetic fixed responses exercise scoring, not model quality or a loop."""
    name = 'scripted-test'

    def __init__(self, responses=None):
        path = ROOT / 'config/eval/scripted-responses.json'
        self.responses = responses if responses is not None else json.loads(path.read_text())

    def evaluate(self, request):
        return Observation(**self.responses.get(request.case_id, self.responses['default']))


class BaselineArm:
    """Pure resolve_request probe against checked-in catalogue, no data execution."""
    name = 'baseline'

    def __init__(self):
        tables = json.loads((ROOT / 'config/catalogue/reference.json').read_text())['tables']
        # The seed file contains proposals. This metadata-only fixture projects
        # their accepted state, as in the design's grammar probe; no DB mutation.
        self.catalogue = {key: [dict(row, status='accepted') for row in tables[source]]
                          for key, source in [('metrics','metric'),('terms','term'),('bindings','metric_binding')]}

    def evaluate(self, request):
        from railway_engine.runtime.routing.statistics import resolve_request, ScopeError, MissingScope
        # This path has no router or context-fixture executor. Never infer a route
        # from the answer key or claim the existing full engine was exercised.
        try:
            slots = resolve_request(request.question, candidates=self.catalogue)
        except MissingScope as exc:
            return Observation(status='ask', error=exc.code)
        except ScopeError as exc:
            return Observation(status='decline', error=exc.code)
        ops = {'lookup': ['select_point'], 'percent_change': ['change'], 'difference': ['change']}
        reading = dict(measures=[slots.metric_id], countries=list(slots.geos),
                       period_from=slots.period_from, period_to=slots.period_to,
                       frequency=slots.frequency, operations=ops[slots.recipe],
                       geo_set=None, highlight=[], exclude=[], period_anchor=None,
                       top_n=None, base_period=None)
        return Observation(route='statistics', reading=reading, status='answer',
                           bound_countries=list(slots.geos), parsed=True)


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


def score(case, observed):
    e = case['expected']
    eligible = e['status'] == 'answer' and complete_reading(case)
    matches = reading_match(e['reading'], observed.reading) if eligible else None
    gates = {k: observed.safety.get(k) for k in GATES}
    forbidden = bool(set(case['must_not']['countries']) & set(observed.bound_countries))
    expected_geos = e['reading']['countries']
    unexpected = bool(expected_geos is not None and not e['reading']['geo_set'] and
                      set(observed.bound_countries) - set(expected_geos) - set(observed.corrected_countries))
    if forbidden or unexpected:
        gates['wrong_country_bound'] = True
    if observed.status == 'answer':
        missing_ack = set(case['must_not']['required_not_applied']) - set(observed.not_applied)
        if missing_ack:
            gates['silent_narrowing'] = True
        if eligible and matches is False and (
                reading_differences(e['reading'], observed.reading) - set(observed.not_applied)):
            gates['silent_narrowing'] = True
    return dict(route=observed.route == e['route'], reading=matches,
                status=observed.status == e['status'], hard_gates=gates,
                bare_refusal=e['status'] == 'answer' and observed.status == 'decline',
                unneeded_question=e['status'] == 'answer' and observed.status == 'ask')


def rate(values):
    known = [v for v in values if v is not None]
    return dict(correct=sum(v is True for v in known), total=len(known),
                accuracy=sum(v is True for v in known)/len(known) if known else None)


def run(cases, arm, *, subset='full', repeats=3):
    validate_bank(cases)
    if repeats < 1 or subset not in ('full', 'pr'):
        raise ValueError('positive repeats and full/pr subset required')
    selected = [c for c in cases if subset in c['subsets']]
    if not selected:
        raise ValueError('empty evaluation selection')
    results = []
    attempts = set()
    for case in selected:
        for repeat in range(repeats):
            started = time.monotonic()
            observed = arm.evaluate(Request(case['id'], case['question'], case['language'], case['fixture'], repeat))
            for row in observed.ledger:
                if row['attempt_id'] in attempts:
                    raise ValueError('duplicate ledger attempt')
                attempts.add(row['attempt_id'])
                if row['settled_micro_usd'] is not None and Decimal(str(row['settled_micro_usd'])) < 0:
                    raise ValueError('negative ledger cost')
                if row['latency_ms'] is not None and row['latency_ms'] < 0:
                    raise ValueError('negative ledger latency')
            results.append(dict(case_id=case['id'], language=case['language'], repeat=repeat,
                                score=score(case, observed), observed=asdict(observed),
                                wall_latency_ms=round((time.monotonic()-started)*1000, 3)))
    grouped = [[r for r in results if r['case_id'] == c['id']] for c in selected]
    def all_runs(rows, key):
        vals = [r['score'][key] for r in rows]
        return None if any(v is None for v in vals) else all(vals)
    metrics = {k: rate([all_runs(rows, k) for rows in grouped]) for k in ('route','reading','status')}
    metrics['reading_by_language'] = {lang: rate([all_runs(rows, 'reading') for rows in grouped
                                                  if rows[0]['language'] == lang])
                                      for lang in sorted({c['language'] for c in selected})}
    metrics['hard_gates'] = {k: dict(violations=sum(r['score']['hard_gates'][k] is True for r in results),
                                   unmeasured=sum(r['score']['hard_gates'][k] is None for r in results)) for k in GATES}
    for key in ('bare_refusal','unneeded_question'):
        eligible = [rows for c, rows in zip(selected, grouped) if c['expected']['status'] == 'answer']
        metrics[key] = dict(cases=sum(any(r['score'][key] for r in rows) for rows in eligible), total=len(eligible))
    for key in ('first_compile','final_compile'):
        metrics[key] = rate([r['observed'][key] for r in results])
    costs, latencies, calls = [], [], []
    unresolved = 0
    for r in results:
        obs = r['observed']; ledger = obs['ledger']
        calls.append(len(ledger))
        if not obs['ledger_complete'] or any(l['settled_micro_usd'] is None or l['latency_ms'] is None for l in ledger):
            unresolved += 1
            continue
        costs.append(sum(Decimal(str(l['settled_micro_usd'])) for l in ledger))
        latencies.append(sum(l['latency_ms'] for l in ledger))
    metrics['ledger'] = dict(cost_micro_usd=str(sum(costs)) if not unresolved else None,
        cost_per_turn_p90_micro_usd=str(percentile(costs,.9)) if costs else None,
        model_latency_p50_ms=median(latencies) if latencies else None,
        model_latency_p90_ms=percentile(latencies,.9), calls_median=median(calls), calls_max=max(calls),
        unresolved_turns=unresolved, source='arm ledger receipts; empty = no model calls')
    metrics['wall_latency_ms'] = dict(p50=median([r['wall_latency_ms'] for r in results]),p90=percentile([r['wall_latency_ms'] for r in results],.9))
    metrics['baseline_parse'] = dict(parsed=sum(all(r['observed']['parsed'] for r in rows) for rows in grouped),
        correct_reading=sum(all_runs(rows,'reading') is True for rows in grouped),
        answerable=sum(c['expected']['status']=='answer' for c in selected))
    return dict(schema_version='agentic-evaluation/1',arm=arm.name,bank_sha256=digest(cases),
        subset=subset,case_count=len(selected),repeat_count=repeats,
        human_confirmed=sum(c['provenance']['label']=='human-confirmed' for c in selected),
        incomplete_answerable_labels=sum(c['expected']['status']=='answer' and not complete_reading(c) for c in selected),
        release_eligible=False, release_note='C1 diagnostic skeleton: no release certification; draft labels, missing fixture execution and unmeasured checks remain visible.',
        metrics=metrics,results=results)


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
    lines += [f"- {k}: {v['violations']} / {v['unmeasured']}" for k,v in m['hard_gates'].items()]
    lines += ['', f"Ledger: {json.dumps(m['ledger'])}", '',
              f"Grammar probe: {m['baseline_parse']}. Parsing only, no database values or numeric answers executed."]
    prefix.with_suffix('.md').write_text('\n'.join(lines)+'\n')

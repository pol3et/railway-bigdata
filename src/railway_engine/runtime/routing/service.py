import json
from copy import deepcopy
from pathlib import Path
from railway_engine.runtime.prompts import load_prompt

ROOT = Path(__file__).resolve().parents[4]


def selected_chart(full):
    """Structural state of the current chart; no titles, cells or source prose."""
    spec = full.get('spec', {})
    preset = spec.get('view', {}).get('preset')
    if preset not in ('line', 'bar', 'table', 'key_number'):
        return None
    rows = full.get('execution', {}).get('table', [])
    countries = sorted({r['values']['geo'] for r in rows if isinstance(r.get('values', {}).get('geo'), str)})
    periods = sorted({r['values']['period'] for r in rows if isinstance(r.get('values', {}).get('period'), str)})
    if not countries or not periods:
        return None
    sources = []
    for source in spec.get('sources', []):
        ref = source.get('query_ref', {})
        args = ref.get('arguments', ref)
        sources.append({k: args[k] for k in ('metric_id', 'binding_id', 'frequency') if isinstance(args.get(k), str)})
    return dict(preset=preset, countries=countries, period_from=periods[0], period_to=periods[-1], sources=sources)


def selection_metadata(selection):
    selected = []
    for item in selection:
        projected = {k: item[k] for k in ('widget_id', 'version', 'render_hash', 'kind') if k in item}
        chart = item.get('chart')
        if isinstance(chart, dict):
            projected['chart'] = {k: deepcopy(chart[k]) for k in ('preset', 'countries', 'period_from', 'period_to') if k in chart}
            projected['chart']['sources'] = [{k: source[k] for k in ('metric_id', 'binding_id', 'frequency') if k in source}
                                              for source in chart.get('sources', [])]
        selected.append(projected)
    return selected


def routing_catalogue(snapshot):
    """Accepted native scope from the frozen snapshot, never measured values."""
    if not snapshot:
        return []
    from railway_engine.catalogue.service import Catalogue
    catalogue = Catalogue(snapshot)
    result = []
    for metric in sorted(catalogue.metrics.values(), key=lambda m: m['metric_key']):
        bindings = []
        for binding in sorted(catalogue.bindings.values(), key=lambda b: b['binding_key']):
            if binding['metric_id'] != metric['id']:
                continue
            entry = catalogue._entry(binding)
            bindings.append(dict(binding_id=entry['binding_id'], publisher_id=entry['publisher_id'],
                publisher=entry['publisher_label'], frequency=binding['frequency'], geos=entry['geos'],
                period_from=entry['period_min'], period_to=entry['period_max']))
        result.append(dict(metric_id=metric['metric_key'], label=metric['label'], bindings=bindings))
    return result


def router_messages(question, *, task, selection, skills=(), references=(), catalogue=()):
    # Only allowlisted host state crosses this boundary. History, titles,
    # passages, results and arbitrary keys are deliberately not inputs.
    state = {k: deepcopy(task[k]) for k in ("intent", "metric_id", "period_from", "period_to") if isinstance(task, dict) and k in task}
    selected = selection_metadata(selection)
    cards = [dict(id=s.id, **deepcopy(s.manifest['card']), requires=deepcopy(s.manifest['requires']))
             for s in sorted(skills, key=lambda s: s.id)]
    return [dict(role="system", content=load_prompt(ROOT / "config/prompts/router.md")),
            dict(role="user", content=json.dumps(dict(question=question, task=state, skills=cards, selection=selected,
                **({'references':deepcopy(references)} if references else {}),
                **({'catalogue':deepcopy(catalogue)} if catalogue else {})), sort_keys=True))]

"""Checked, answer-local source and interval replays; never a source splice."""
from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path

from railway_engine.ask.compile import CompileError, digest
from railway_engine.catalogue.lookup import CatalogueLookup
from railway_engine.catalogue.service import periods
from .gaps import period_ranges
from .offers import offer, proof

ROOT = Path(__file__).resolve().parents[4]


def contract_digest():
    return json.loads((ROOT/'contracts/digest.json').read_text())['contract_digest']


def evidence_signature(pipeline, snapshot):
    """Compare only the offered native cells and definition, never loose spans."""
    lookup = CatalogueLookup(snapshot)
    signatures = []
    for source in pipeline.sources:
        b = lookup.cat._binding(source['binding_id'])
        sem = lookup.cat.semantics[b['semantics_id']]
        rows = []
        for geo in source['geos']:
            series = [s for s in lookup.cat._series(b) if s['dimensions'][b['dimension_map']['geo']] == geo]
            if len(series) != 1: raise ValueError('Offer source is no longer unique')
            for p in periods(source['frequency'], source['period_from'], source['period_to']):
                o = lookup.cat.observations.get((series[0]['id'], p), {})
                rows.append([geo, p, {k:o.get(k) for k in ('record_id','evidence_id','has_value','value_num',
                    'value_status','missing_reason','flags','cell_flags')}])
        signatures.append(dict(binding=b, semantics=sem, cells=rows))
    return digest(signatures)


def recheck_gap_offer(saved_proof, frozen, *, now=None):
    saved = saved_proof['gap_offer']
    current = now or datetime.now(UTC).isoformat()
    if (datetime.fromisoformat(current) >= datetime.fromisoformat(saved['expires_at'])
            or saved['contract_digest'] != contract_digest()
            or saved['rules_sha256'] != frozen.pipeline.rules_sha256
            or saved['skill_sha256'] != frozen.pipeline.skill_sha256
            or saved['evidence_sha256'] != evidence_signature(frozen.pipeline, frozen.snapshot)):
        raise ValueError('This offer changed or expired. Refresh the original reading to see checked choices.')


def saved_replay(pipeline, frozen, value, context, metadata, *, parent_context):
    item = offer('suggestion', metadata['label'], value, [proof(value, frozen.pipeline)],
                 consequence=metadata['consequence'], gap=metadata)
    item['stored']['patch_format'] = 'ask-replay/1'
    item['stored']['proof'][0]['gap_offer'] = dict(version='gap-offer-proof/1', kind=metadata['kind'],
        expires_at=(datetime.now(UTC)+timedelta(days=7)).isoformat(), contract_digest=contract_digest(),
        rules_sha256=frozen.pipeline.rules_sha256, skill_sha256=frozen.pipeline.skill_sha256,
        evidence_sha256=evidence_signature(frozen.pipeline, frozen.snapshot),
        compile_context=deepcopy(context), parent_context=deepcopy(parent_context), parent_ask=pipeline.ask,
        metadata=deepcopy(metadata))
    return item


def native_ask(pipeline, *, first, last, geos, publisher, frequency, metric=None):
    value = pipeline.ask
    value.update(period={'from':first, 'to':last, 'origin':{'context':'gap-catalogue'}},
        frequency={'value':frequency, 'origin':{'context':'gap-catalogue'}},
        geos=[dict(id=g, **{'from':{'context':'gap-catalogue'}}) for g in geos], geo_set=None,
        publisher=dict(id=publisher, **{'from':{'context':'gap-catalogue'}}),
        steps=[], outputs=[{'show':'series'}], highlight=[], references=[], assumptions=[], not_applied=[])
    if metric:
        value['measures'] = [deepcopy(next(m for m in value['measures'] if m['metric'] == metric))]
    for m in value['measures']: m.pop('scope', None)
    value.pop('normalization', None)
    return value


def replay_context(context, value):
    new = deepcopy(context)
    new['trusted_context']['gap-catalogue'] = [value['publisher']['id'], *(g['id'] for g in value['geos']),
                                             value['period']['from']+'/'+value['period']['to'], value['frequency']['value']]
    return new


async def build_gap_offers(pipeline, snapshot, coverage, context, compile_value):
    lookup = CatalogueLookup(snapshot)
    groups = [c['gap'] for c in coverage if c.get('gap') and c['gap']['binding_id']]
    if any(item['why']=='territory_not_held' for item in pipeline.not_applied):
        for geo in context['trusted_context'].get('catalogue.unheld', []):
            if geo in pipeline.geos or geo not in lookup.territories or lookup.territories[geo]['held']:
                continue
            for source in pipeline.sources:
                binding = lookup.cat._binding(source['binding_id'])
                groups.append(dict(version='statistics-gap/1', metric_id=source['metric_id'],
                    metric_label=lookup.cat.metrics[source['metric_id']]['label'],
                    geo=geo, binding_id=source['binding_id'],binding_version_id=source['binding_version_id'],
                    frequency=source['frequency'], publisher=binding['publisher_label'],
                    missing_reason='not_covered', ranges=[{'from':source['period_from'],'to':source['period_to']}],
                    cells=[dict(period=p,field='value',handle=None,row_id=None,missing_reason='not_covered',
                        missing_detail=None,cell_flags=[]) for p in periods(source['frequency'],source['period_from'],source['period_to'])]))
    if not groups: return []
    offers, uncovered, seen = [], [], set()
    for gap in groups:
        for span in gap['ranges']:
            key = (gap['metric_id'], gap['geo'], gap['binding_id'], span['from'], span['to'])
            if key in seen: continue
            seen.add(key)
            candidates = lookup.alternative_coverage(gap['metric_id'], gap['geo'], span['from'], span['to'],
                gap['frequency'], exclude_binding=gap['binding_id'])
            held = [b for b in candidates if all(c['observed'] for c in b['cells'])]
            source = lookup.cat._binding(gap['binding_id'])
            held.sort(key=lambda b: (b['comparability_class'] != source['comparability_class'], b['binding_id']))
            if not held:
                uncovered.append((gap, span))
            for binding in held:
                if len(offers) >= 2: break  # Leave room for a common interval.
                value = native_ask(pipeline, first=span['from'], last=span['to'], geos=[gap['geo']],
                    publisher=binding['publisher_id'], frequency=gap['frequency'], metric=gap['metric_id'])
                cc = replay_context(context, value)
                try:
                    frozen = await compile_value(value, cc)
                except CompileError:
                    continue
                if (len(frozen.pipeline.sources) != 1 or frozen.pipeline.sources[0]['binding_id'] != binding['binding_id']
                        or frozen.pipeline.coverage['missing']):
                    continue
                metadata = dict(version='statistics-gap-offer/1', kind='separate_source',
                    label=f"Show {binding['publisher']} data for {span['from']}–{span['to']}, separately",
                    consequence='Separate source view. '+binding['definition']+' Does not fill or calculate across the original series.',
                    publisher=binding['publisher'], definition=binding['definition'], binding_id=binding['binding_id'],
                    geos=[gap['geo']], frequency=gap['frequency'], ranges=[deepcopy(span)],
                    addresses=[dict(metric_id=gap['metric_id'], geo=gap['geo'], binding_id=gap['binding_id'],
                        period=c['period'], field=c['field']) for c in gap['cells'] if span['from'] <= c['period'] <= span['to']])
                offers.append(saved_replay(pipeline, frozen, value, cc, metadata, parent_context=context))
                break
    # Intersection of actual observed cells, across every requested source and
    # geography. Consecutive ranges only; never bridge an interior hole.
    if len({s['frequency'] for s in pipeline.sources}) == 1 and len({s['publisher_id'] for s in pipeline.sources}) == 1:
        frequency = pipeline.sources[0]['frequency']
        requested = set.intersection(*(set(periods(s['frequency'],s['period_from'],s['period_to'])) for s in pipeline.sources))
        common = None
        for source in pipeline.sources:
            b = lookup.cat._binding(source['binding_id'])
            for geo in source['geos']:
                series = [s for s in lookup.cat._series(b) if s['dimensions'][b['dimension_map']['geo']] == geo]
                observed = set()
                if len(series) == 1:
                    observed = {p for (sid,p),o in lookup.cat.observations.items() if sid==series[0]['id']
                        and p <= source['period_to'] and o.get('has_value') and o.get('value_num') is not None
                        and 'partial' not in o.get('cell_flags',[])}
                common = observed if common is None else common & observed
        # Prefer a complete part of the request. If none exists, offer a
        # genuinely earlier common interval from hydrated history.
        common = common or set()
        ranges = period_ranges(common & requested or common, frequency)
        ranges.sort(key=lambda r: (-len(periods(frequency,r['from'],r['to'])),r['from']))
        if ranges and len(offers) < 3 and pipeline.coverage['missing']:
            span = ranges[0]; b = lookup.cat._binding(pipeline.sources[0]['binding_id'])
            value = native_ask(pipeline, first=span['from'], last=span['to'], geos=list(pipeline.geos), publisher=b['publisher_id'], frequency=frequency)
            cc = replay_context(context, value)
            try:
                frozen = await compile_value(value, cc)
            except CompileError:
                frozen = None
            if frozen and not frozen.pipeline.coverage['missing'] and [s['binding_id'] for s in frozen.pipeline.sources] == [s['binding_id'] for s in pipeline.sources]:
                metadata = dict(version='statistics-gap-offer/1', kind='common_interval',
                    label=f"Compare {span['from']}–{span['to']} in {b['publisher_label']}",
                    consequence='Every requested geography has observed values throughout this interval. The original gaps remain.',
                    publisher=b['publisher_label'], definition=b.get('definition_note') or 'Same publisher and reporting definition.', binding_id=b['binding_key'],
                    geos=list(pipeline.geos), frequency=frequency, ranges=[span], addresses=[])
                offers.append(saved_replay(pipeline, frozen, value, cc, metadata, parent_context=context))
    if uncovered and len(offers) < 3:
        gap, span = uncovered[0]
        admission = dict(version='statistics-gap-admission/1', metric_id=gap['metric_id'], geo=gap['geo'],
            binding_id=gap['binding_id'], frequency=gap['frequency'], period_from=span['from'], period_to=span['to'],
            periods=periods(gap['frequency'], span['from'], span['to']))
        place = lookup.territories.get(gap['geo'], {}).get('names', {}).get('en',gap['geo'])
        metadata = dict(version='statistics-gap-offer/1', kind='web_discovery', label=f"Search for {place} data for {span['from']}–{span['to']}",
            consequence='Search public sources with your consent. Results are untrusted leads, not chart values.',
            publisher=gap['publisher'], definition='No held alternative covers this gap.', binding_id=gap['binding_id'],
            geos=[gap['geo']], frequency=gap['frequency'], ranges=[span], addresses=[
                dict(metric_id=gap['metric_id'], geo=gap['geo'], binding_id=gap['binding_id'], period=c['period'], field=c['field'])
                for c in gap['cells'] if span['from'] <= c['period'] <= span['to']])
        item = dict(gap=metadata, admission=admission, label=metadata['label'])
        if gap['geo'] not in pipeline.geos:
            item['coverage'] = dict(scope=place, state='not_covered', detail=f'{place} is not held for this measure.',
                fetch_candidates=[], gap=deepcopy(gap))
        offers.append(item)
    return offers[:3]

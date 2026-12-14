"""Recipe cards are examples, with compilation against explicit synthetic context."""
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from railway_engine.ask.compile import compile_ask, apply_patch
from railway_engine.ask.wire import encode_ask, decode_plan_call
from .fixtures import snapshot

ROOT = Path(__file__).resolve().parents[3]


def recipe_snapshot():
    """Add explicit synthetic single-year rows for the design's 2019/2022 cards."""
    from .arithmetic_fixtures import arithmetic_snapshot
    result = arithmetic_snapshot()
    # Separate catalogue bindings can address one physical national series.
    national_series = set()
    for binding in result['bindings']:
        if not binding['binding_key'].startswith('ksh.sza0016.'):
            continue
        dimensions = binding['native_filter'] | {'geo': 'HU'}
        identity = (binding['dataset_id'], tuple(sorted(dimensions.items())))
        if identity in national_series:
            continue
        national_series.add(identity)
        sid = str(uuid5(NAMESPACE_URL, 'recipe-national-' + str(identity)))
        result['series'].append(dict(id=sid, dataset_id=binding['dataset_id'], frequency='A', dimensions=dimensions))
        for year in range(2010, 2021):
            record = str(uuid5(NAMESPACE_URL, sid + str(year)))
            result['observations'].append(dict(series_id=sid, period_key=str(year), record_id=record,
                evidence_id=str(uuid5(NAMESPACE_URL, 'recipe-evidence-' + record)), has_value=True,
                value_num=str(year - 2000), value_status='observed', missing_reason=None, flags=[], cell_flags=[]))
    for row in list(result['observations']):
        if row['period_key'] != '2014': continue
        for year in ('2019', '2022'):
            record = str(uuid5(NAMESPACE_URL, 'recipe-' + row['series_id'] + year))
            if not any(o['series_id']==row['series_id'] and o['period_key']==year for o in result['observations']):
                result['observations'].append(dict(row, period_key=year, record_id=record,
                    evidence_id=str(uuid5(NAMESPACE_URL, 'recipe-evidence-' + record))))
    binding = next(b for b in result['bindings'] if b['binding_key'] == 'ksh.sza0030.operated_route_km')
    sid = 'synthetic-ksh-operated'
    result['series'].append(dict(id=sid, dataset_id=binding['dataset_id'], frequency='A',
                                 dimensions=binding['native_filter'] | {'geo': 'HU'}))
    for year in range(2001, 2026):
        record = str(uuid5(NAMESPACE_URL, sid + str(year)))
        result['observations'].append(dict(series_id=sid, period_key=str(year), record_id=record,
            evidence_id=str(uuid5(NAMESPACE_URL, 'evidence-' + record)), has_value=year >= 2007,
            value_num='7500' if year >= 2007 else None, value_status='observed' if year >= 2007 else None,
            missing_reason=None if year >= 2007 else 'not_observed', flags=[], cell_flags=[]))
    return result


def test_model_recipe_contains_compilable_wire_origin_example():
    """Live planning must see origin values, rather than only Ask file paths."""
    from railway_engine.skills.registry import load_registry
    cards = load_registry().skills['statistics'].recipes
    examples = [example for card in cards for example in card.get('wire_examples', [])]
    assert examples, 'The model has no concrete wire Ask example for named origins'
    for example in examples:
        decoded = decode_plan_call('submit_plan', example['arguments'])['ask']
        assert decoded['frequency']['origin'] in ({'default': 'frequency.annual'}, {'heard': 'years'})
        pipeline = compile_ask(decoded, recipe_snapshot(), question=example['question'], trusted_context={})
        assert pipeline.coverage['observed'] > 0


def test_range_comparison_wire_example_preserves_native_gaps_without_extra_operations():
    card=json.loads((ROOT/'config/skills/statistics/recipes/wire-origins.yaml').read_text())
    value=decode_plan_call('submit_plan',card['wire_examples'][0]['arguments'])['ask']
    assert value['steps']==[] and value['outputs']==[{'show':'series'}]
    pipeline=compile_ask(value,recipe_snapshot(),question=card['wire_examples'][0]['question'],trusted_context={})
    assert len(pipeline.expected_cells)==12
    assert any(gap['geo']=='HU' and gap['period']=='2015' for gap in pipeline.coverage['missing'])


def test_recipe_cards_compile_every_accepted_ask_and_option():
    folder = ROOT / 'config/skills/statistics'
    cards = sorted((folder / 'recipes').glob('*.yaml'))
    assert {p.stem for p in cards} == {'compare', 'rank', 'multilingual', 'not-held', 'partial', 'follow-up', 'ambiguity', 'no-total',
        'growth-top5','country-gap','ratio','published-share','cagr','trailing-window','quarterly-rollup','filter-sort','unweighted-statistic','wire-origins',
        'time-statistics','requested-unit','yearly-growth','national-first','national-line'}
    counts = {}
    for path in cards:
        card = json.loads(path.read_text())
        assert card['status'] == 'draft' and card['truth_basis'] == 'synthetic'
        if path.stem == 'partial': assert card['question'] == 'compare rail freight in Russia and Poland 2019'
        if path.stem == 'no-total': assert card['question'] == 'total rail passengers of all countries in 2022'
        values = [json.loads((folder / name).read_text()) for name in card['asks']]
        for patch in card.get('patches', []):
            values.append(apply_patch(values[0], patch))
        for value in values:
            args = {'ask': encode_ask(value), 'patch': None, 'base_ref': None}
            decoded = decode_plan_call('submit_plan', args)['ask']
            from .test_arithmetic_compile import POLICY
            pipeline = compile_ask(decoded, recipe_snapshot(), question=card['question'], trusted_context=card['trusted_context'],skill=POLICY)
            assert pipeline.coverage['observed'] > 0
            counts[path.stem] = len(pipeline.expected_cells)
    assert counts['compare'] == 12
    assert counts['rank'] == 32
    assert counts['national-first'] == 22


def test_all_native_scopes_resolve_implicit_root_and_checked_undo_metadata():
    """Removing an interpreted first metric must not leave a None period."""
    from copy import deepcopy
    folder = ROOT / 'config/skills/statistics/recipes'
    value = json.loads((folder / 'national-line.ask.json').read_text())
    value['measures'][0]['scope'] = deepcopy(value['measures'][1]['scope'])
    question = 'Show railway line length for Hungary for all years as a chart'
    pipeline = compile_ask(value, recipe_snapshot(), question=question, trusted_context={})
    assert [(s['period_from'], s['period_to']) for s in pipeline.sources] == [
        ('2001', '2025'), ('2010', '2025')]
    assert pipeline.period_from == '2001' and pipeline.period_to == '2025'
    remaining = deepcopy(value)
    remaining['measures'] = remaining['measures'][1:]
    remaining['outputs'] = [{'show': 'series', 'source': 0}]
    remaining['requested'] = remaining['requested'][:1]
    checked = compile_ask(remaining, recipe_snapshot(), question=question, trusted_context={})
    assert checked.period_from == '2010' and checked.period_to == '2025'
    assert len(checked.sources) == 1

from dataclasses import replace
import json

import pytest

from railway_engine.rules import load_registry, RuleContext, evaluate
from railway_engine.rules.facts import operand
from railway_engine.rules.types import Operation
from railway_engine.catalogue import Catalogue
from .safeguard_fixtures import compile_value
from .fixtures import snapshot, ask
from .test_rules import rule_tree


def test_reviewed_ratio_pairs_allow_only_directional_same_publisher_table_metrics():
    registry = load_registry()
    assert hasattr(registry, 'ratio_pairs')
    cat = Catalogue(snapshot())
    value = ask()
    value.update(steps=[], outputs=[{'show':'series'}])
    value['measures'].append({'metric':'rail.passenger_km','from':{'heard':'passenger kilometres'}})
    plan = compile_value(value)
    right, left = [operand(cat, s) for s in plan.sources]
    ctx = RuleContext(operations=(Operation('/steps/0', 'ratio', (left,right)),),
                      allowed_operations=('ratio',), ratio_pairs=registry.ratio_pairs)
    assert not any(v.rule == 'P-CMP-1' for v in evaluate(ctx, registry=registry))
    for op in (Operation('/steps/0','append',(left,right)), Operation('/steps/0','ratio',(right,left)),
               Operation('/steps/0','ratio',(left,replace(right,publisher_id='foreign'))),
               Operation('/steps/0','ratio',(left,replace(right,dataset_id='foreign'))),
               Operation('/steps/0','ratio',(left,replace(right,binding_id='unreviewed')))):
        assert any(v.rule == 'P-CMP-1' for v in evaluate(replace(ctx, operations=(op,)),registry=registry))


@pytest.mark.parametrize('name', ['denominators','ratio-pairs'])
def test_declaration_edits_and_schema_edits_invalidate_plan_pin(rule_tree, name):
    path = rule_tree / f'config/rules/{name}.json'
    before = path.read_text()
    data = json.loads(before)
    if name == 'denominators': data['bindings'].append({'kind':'per_capita','binding_id':'new'})
    else: data['pairs'][0]['numerator_metric'] = 'new'
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match='digest'): load_registry(rule_tree)
    path.write_text(before)
    schema_path = rule_tree / f'contracts/schema/rule-{name}.schema.json'
    schema = json.loads(schema_path.read_text())
    schema['description'] = 'edited'
    schema_path.write_text(json.dumps(schema))
    with pytest.raises(ValueError, match='digest'): load_registry(rule_tree)


def test_denominator_declaration_does_not_enable_normalization_execution(monkeypatch):
    import railway_engine.rules as rules
    from .remaining_fixtures import normalized
    from .test_safeguards import matching
    registry = rules.load_registry()
    assert hasattr(registry, 'denominators')
    registry = replace(registry, denominators=(('per_capita','eurostat.rail_pa_total.ths_pas'),))
    monkeypatch.setattr(rules,'load_registry',lambda:registry)
    value, question = normalized()
    value['period']['to'] = '2014'
    value['steps'][0]['to'] = '2014'
    value['normalization']['denominator'] = {'metric':'rail.passengers','from':{'heard':'passengers'}}
    v = matching(value,'P-OP-1',question=question)[0]
    assert v['path'] == '/normalization' and v['fix_options']

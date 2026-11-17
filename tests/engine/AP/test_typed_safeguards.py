from dataclasses import replace
import json

import pytest

from railway_engine.rules import RuleContext, evaluate, load_registry
from railway_engine.rules.types import EXECUTABLE_OPERATIONS, Operand, Operation
from .test_rules import rule_tree


def operand():
    return Operand('/sources/s1','s1','metric/1','publisher','class','A',
                   'passengers','passengers','1000','none',('flow','sum','none',('period',)))


@pytest.mark.parametrize('field,value,rule', [
    ('unit_dimension','distance','P-UNIT-1'), ('scale_to_base','1','P-UNIT-1'),
    ('frequency','Q','P-FREQ-1'), ('publisher_id','other','P-CMP-1'),
    ('comparability_class','other','P-CMP-1'), ('metric_version_id','metric/2','P-CMP-1'),
    ('definition',('stock','last','none',()),'P-CMP-1')])
def test_typed_binary_operations_require_compatible_operands(field,value,rule):
    left=operand(); right=replace(left,source_id='s2',**{field:value})
    ctx=RuleContext(operations=(Operation('/steps/0','append',(left,right)),),allowed_operations=EXECUTABLE_OPERATIONS)
    assert any(v.rule==rule and v.path=='/steps/0' for v in evaluate(ctx))
    assert evaluate(replace(ctx,operations=(Operation('/steps/0','append',(left,left)),)))==[]


def test_warn_override_cannot_weaken_any_other_rule(rule_tree):
    path=rule_tree/'config/rules/plan.yaml'
    manifest=json.loads(path.read_text())
    manifest['rules'][0]['severity_by_operation']={'change.pct':'warn'}
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError,match='Only P-PER-2'): load_registry(rule_tree,check_versions=False)


def test_registry_is_loaded_once_for_all_repair_candidates(monkeypatch):
    import railway_engine.rules as rules
    from .safeguard_fixtures import compile_value
    original=rules.load_registry; calls=[]
    def load():
        calls.append(1)
        return original()
    monkeypatch.setattr(rules,'load_registry',load)
    plan=compile_value()
    assert plan.violations and len(calls)==1

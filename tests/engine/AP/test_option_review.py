"""Adversarial checks of the remaining-rule seams."""
from dataclasses import replace

from railway_engine.rules import RuleContext, evaluate, load_registry
from railway_engine.rules.facts import operand
from railway_engine.rules.types import Operation
from railway_engine.catalogue import Catalogue
from .fixtures import snapshot, ask
from .safeguard_fixtures import compile_value


def test_reviewed_ratio_pair_cannot_override_conflicting_measure_definitions():
    value=ask()
    value.update(steps=[],outputs=[{'show':'series'}])
    value['measures'].append({'metric':'rail.passenger_km','from':{'heard':'passenger kilometres'}})
    plan=compile_value(value)
    cat=Catalogue(snapshot())
    right,left=[operand(cat,s) for s in plan.sources]
    right=replace(right,definition=('stock','last','none',()))
    registry=load_registry()
    ctx=RuleContext(operations=(Operation('/steps/0','ratio',(left,right)),),
                    allowed_operations=('ratio',),ratio_pairs=registry.ratio_pairs)
    assert any(v.rule=='P-CMP-1' for v in evaluate(ctx,registry=registry))

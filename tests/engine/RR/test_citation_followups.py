"""A citation click supplies answer context without authorizing a saved edit."""
from dataclasses import replace

import pytest

from railway_engine.runtime.routing.model import RoutingFacts, eligible_skills
from tests.engine.RR.test_model_routing import registry


@pytest.mark.parametrize('kind', ['cell', 'point', 'row', 'range', 'series'])
def test_citation_context_cannot_force_followup_into_widget_edit(kind):
    facts = RoutingFacts(widgets=({'widget_id':'saved', 'version':1,
        'render_hash':'a'*64, 'kind':kind},), evidence=frozenset({'statistics'}))
    ids = {s.id for s in eligible_skills(registry(), facts)}
    assert 'statistics' in ids
    assert 'widget-edit' not in ids
    whole = replace(facts, widgets=(facts.widgets[0] | {'kind':'widget'},))
    assert 'widget-edit' in {s.id for s in eligible_skills(registry(), whole)}

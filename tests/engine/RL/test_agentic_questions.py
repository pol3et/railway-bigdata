from copy import deepcopy
from types import SimpleNamespace

import pytest

from railway_engine.ask.compile import apply_patch, compile_ask
from railway_engine.ask.catalogue import ReferenceData
from railway_engine.api.stream.ask_store import validate_publish
from tests.engine.AP.fixtures import ask,snapshot,TERRITORIES,Q1


def test_question_anchor_exposes_only_representable_compiled_choices():
    from railway_engine.runtime.loop.questions import question_offers
    data=snapshot();reference=ReferenceData(territories=TERRITORIES)
    a=ask();b=deepcopy(a);b['outputs']=[{'show':'series'}]
    candidates=[dict(id=str(i),label=label,frozen=SimpleNamespace(pipeline=compile_ask(value,data,question=Q1,reference=reference)))
        for i,(label,value) in enumerate([('Show the comparison',a),('Show the series',b)])]
    pipeline,offers=question_offers(candidates)
    validate_publish(pipeline,dict(question=Q1,trusted_context={}),[o['stored'] for o in offers])
    assert len(offers)==2
    assert [apply_patch(pipeline.ask,o['patch']) for o in offers]==[a,b]


def test_patch_cannot_silently_change_origin_variant_or_leave_old_tags():
    from railway_engine.runtime.loop.questions import exact_patch
    before=dict(frequency=dict(value='A',origin={'default':'frequency.annual'}))
    after=dict(frequency=dict(value='Q',origin={'heard':'quarterly'}))
    with pytest.raises(ValueError): exact_patch(before,after)
    assert before['frequency']['origin']=={'default':'frequency.annual'}

from uuid import uuid4
import pytest
from railway_engine.calculations.contracts import validator

def test_workspace_wire_contract():
    validator('schema/report-workspace.schema.json#/$defs/LayoutPut').validate(dict(client_request_id=str(uuid4()),base_version=0,layout=[]))

@pytest.mark.parametrize('patch',[{'base_version':-1},{'client_request_id':'bad'},{'extra':True},{'layout':None}])
def test_workspace_rejects_invalid(patch):
    with pytest.raises(Exception):
        validator('schema/report-workspace.schema.json#/$defs/LayoutPut').validate(dict(client_request_id=str(uuid4()),base_version=0,layout=[]) | patch)

from railway_engine.api.evidence.reports import validate

def item(**patch):
    return dict(item_id=str(uuid4()),widget_version=1,col=0,row=0,width=4,height=3,breakpoint='desktop') | patch

@pytest.mark.parametrize('layout',[ [item(col=10)], [item(row=9999)], [item(width=1.2)], [item(col=float('nan'))], [item(),item()], [item() for _ in range(41)] ])
def test_layout_geometry_rejected(layout):
    with pytest.raises(ValueError):validate('LayoutPut',dict(client_request_id=str(uuid4()),base_version=0,layout=layout))

def test_feedback_unicode_and_duplicates():
    req=dict(client_request_id=str(uuid4()),report_id=str(uuid4()),run_id=str(uuid4()),polarity='dislike',reason_tags=[],text='😀'*2000,widget_versions_shown=[])
    validate('FeedbackPost',req)
    for patch in [dict(text='😀'*2001),dict(reason_tags=['other','other']),dict(widget_versions_shown=[dict(widget_id=req['report_id'],version=1)]*2)]:
        with pytest.raises(ValueError):validate('FeedbackPost',req | patch)

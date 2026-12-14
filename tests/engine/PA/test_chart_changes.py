"""Chart changes use the same consent and immutable version path as arithmetic."""
import pytest

from railway_engine.approvals import apply_accepted
from railway_engine.tools.workspace.service import WorkspaceTools
from railway_engine.widgets.versions import WidgetVersions
from tests.engine.W.helpers import create, content
from .test_approval import decide


def arguments(wid, kind='view', **values):
    return dict(widget_id=wid, kind=kind, preset=None, geos=None,
                period_from=None, period_to=None, handle=None) | values


@pytest.mark.parametrize('preset', ['bar', 'table', 'line'])
def test_chart_type_requires_consent_and_replays_exactly(h, preset):
    versions = WidgetVersions(h.conn)
    h.left = h.source([("A", str(y), str(20+y-2010)) for y in range(2010,2015)])
    first = create(versions, h, preset="line")
    original = content(first['spec'])
    args = arguments(first['spec']['id'], preset=preset)
    ctx = h.ctx(1)
    counts = h.counts()
    reply = WorkspaceTools(versions).call('widget_reconfigure', args, ctx)
    assert reply.get('code') == 'APPROVAL_REQUIRED', reply
    assert h.counts() == counts
    row = h.store._call('serve.approval_read', h.context, reply['item_id'], False)
    assert row['preview']['before']['view']['preset'] == 'line'
    assert row['preview']['after']['view']['preset'] == preset
    assert row['preview']['before_rows'] == row['preview']['rows']
    assert apply_accepted(h.conn, h.context, row['id'])['code'] == 'APPROVAL_REQUIRED'
    assert WorkspaceTools(versions).call('widget_reconfigure', args, ctx)['item_id'] == row['id']
    decide(h, row)
    accepted = apply_accepted(h.conn, h.context, row['id'])
    assert accepted['ok'], accepted
    assert accepted['widget']['spec']['view']['preset'] == preset
    assert apply_accepted(h.conn, h.context, row['id']) == accepted
    restored = versions.undo(h.ctx(2, control=True, origin='undo'), first['spec']['id'], 'call')
    assert restored['ok'], restored
    assert content(restored['spec']) == original
    assert restored['execution']['table'] == first['execution']['table']


def test_chart_type_rejection_preserves_head(h):
    versions = WidgetVersions(h.conn)
    h.left = h.source([("A", str(y), str(20+y-2010)) for y in range(2010,2015)])
    first = create(versions, h, preset="line")
    reply = WorkspaceTools(versions).call('widget_reconfigure', arguments(first['spec']['id'], preset='bar'), h.ctx(1))
    assert reply.get('code') == 'APPROVAL_REQUIRED', reply
    row = h.store._call('serve.approval_read', h.context, reply['item_id'], False)
    decide(h, row, 'rejected')
    assert apply_accepted(h.conn, h.context, row['id'])['code'] == 'APPROVAL_REQUIRED'
    assert versions.read(h.context, first['spec']['id'])['spec'] == first['spec']


def test_preexisting_pending_preview_accepts_without_changing_its_hash(h):
    from tests.engine.W.helpers import rescale
    versions=WidgetVersions(h.conn)
    first=create(versions,h)
    ctx=h.ctx(1)
    args=rescale(first['spec']['id'])
    request=versions._request('step_rescale',args,ctx)
    refused=versions._safe(lambda:versions._edit('step_rescale',args,ctx,request,preview_scope=False))
    assert refused['code']=='APPROVAL_REQUIRED'
    row=h.store._call('serve.approval_read',h.context,refused['item_id'],False)
    assert 'after_scope' not in row['preview']
    decide(h,row)
    assert apply_accepted(h.conn,h.context,row['id'])['ok']

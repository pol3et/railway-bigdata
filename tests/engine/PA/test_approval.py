from uuid import uuid4

import psycopg
import pytest

from railway_engine.approvals import apply_accepted
from railway_engine.widgets.versions import WidgetVersions
from railway_engine.tools.workspace.service import WorkspaceTools
from tests.engine.W.helpers import annotation, create, rescale


def proposal(h, name='step_rescale'):
    versions = WidgetVersions(h.conn)
    first = create(versions, h, handle=h.right)
    wid = first['spec']['id']
    ctx = h.ctx(1)
    args = rescale(wid) if name == 'step_rescale' else annotation(wid, kind='status_callout', status='estimated', text=None)
    counts = h.counts()
    refused = WorkspaceTools(versions).call(name, args, ctx)
    assert refused['code'] == 'APPROVAL_REQUIRED', refused
    assert h.counts() == counts
    row = h.store._call('serve.approval_read', h.context, refused['item_id'], False)
    assert row['status'] == 'pending'
    return versions, wid, ctx, args, row


def decide(h, row, decision='accepted'):
    with h.conn.transaction():
        h.conn.execute('SET LOCAL ROLE app_rw')
        result = h.store._call('serve.approval_decide', h.context, row['id'], decision, row['preview']['sha256'])
        h.conn.execute('RESET ROLE')
        return result


def test_pending_refuses_direct_execution_and_duplicate_tool_is_same_proposal(h):
    versions, wid, ctx, args, row = proposal(h)
    counts = h.counts()
    reply = apply_accepted(h.conn, h.context, row['id'])
    assert reply['code'] == 'APPROVAL_REQUIRED'
    assert 'pending' in reply['message']
    assert WorkspaceTools(versions).call('step_rescale', args, ctx)['item_id'] == row['id']
    assert versions.read(h.context, wid)['spec']['version'] == 1
    assert h.counts() == counts


@pytest.mark.parametrize('name', ['step_rescale', 'widget_annotate'])
def test_accept_creates_one_version_and_audits_local_user(h, name):
    versions, wid, ctx, args, row = proposal(h, name)
    accepted = decide(h, row)
    assert accepted['decided_by'] == h.context['user_id']
    assert accepted['decided_at'] is not None
    result = apply_accepted(h.conn, h.context, row['id'])
    assert result['ok'], result
    assert result['widget']['version'] == 2
    assert versions.read(h.context, wid)['spec']['version'] == 2
    counts = h.counts()
    assert apply_accepted(h.conn, h.context, row['id']) == result
    assert h.counts() == counts
    assert h.store._call('serve.approval_read', h.context, row['id'], False)['applied_at']


def test_reject_and_expiry_leave_saved_work_unchanged(h):
    versions, wid, _, _, row = proposal(h)
    counts = h.counts()
    decide(h, row, 'rejected')
    assert apply_accepted(h.conn, h.context, row['id'])['code'] == 'APPROVAL_REQUIRED'
    assert h.counts() == counts
    ctx = h.ctx(1)
    second = WorkspaceTools(versions).call('widget_annotate', annotation(wid, kind='status_callout', status='estimated', text=None), ctx)
    h.conn.execute("UPDATE serve.approval SET expires_at=clock_timestamp()-interval '1 second' WHERE id=%s", (second['item_id'],))
    expired = h.store._call('serve.approval_read', h.context, second['item_id'], False)
    assert expired['status'] == 'expired' and expired['decided_at']
    assert decide(h, expired)['status'] == 'expired'
    assert apply_accepted(h.conn, h.context, expired['id'])['code'] == 'APPROVAL_REQUIRED'
    assert h.counts() == counts


def test_stale_head_cannot_apply_an_accepted_preview(h):
    versions, wid, _, _, row = proposal(h)
    decide(h, row)
    control = versions.control(h.ctx(1, control=True), wid, kind='view', preset='table', base_period=None)
    assert control['ok'], control
    counts = h.counts()
    assert apply_accepted(h.conn, h.context, row['id'])['code'] == 'STALE_VERSION'
    assert h.counts() == counts


def test_tool_role_cannot_accept_or_change_another_users_proposal(h):
    _, _, _, _, row = proposal(h)
    with pytest.raises(psycopg.errors.InsufficientPrivilege), h.conn.transaction():
        h.conn.execute('SET LOCAL ROLE rail_widget_writer')
        h.store._call('serve.approval_decide', h.context, row['id'], 'accepted', row['preview']['sha256'])
    with pytest.raises(psycopg.errors.InsufficientPrivilege), h.conn.transaction():
        h.store._call('serve.approval_read', h.context | {'user_id': str(uuid4())}, row['id'], False)
    with pytest.raises(psycopg.errors.InvalidParameterValue), h.conn.transaction():
        h.store._call('serve.approval_decide', h.context, row['id'], 'accepted', '0' * 64)


def test_chat_undo_is_a_proposal_and_human_acceptance_restores_content(h):
    from tests.engine.W.helpers import content
    versions, wid, _, _, first = proposal(h)
    original = content(versions.read(h.context, wid)['spec'])
    decide(h, first)
    assert apply_accepted(h.conn, h.context, first['id'])['ok']
    context = h.ctx(2)
    request = dict(tool='widget_undo', arguments=dict(widget_id=wid, scope='call'), context=context)
    refused = versions._safe(lambda: versions._edit('widget_undo', request['arguments'], context, request))
    assert refused['code'] == 'APPROVAL_REQUIRED'
    assert versions.read(h.context, wid)['spec']['version'] == 2
    row = h.store._call('serve.approval_read', h.context, refused['item_id'], False)
    decide(h, row)
    assert apply_accepted(h.conn, h.context, row['id'])['widget']['version'] == 3
    assert content(versions.read(h.context, wid)['spec']) == original


def test_saved_widget_read_role_can_read_history_but_cannot_decide(h):
    versions, wid, _, _, row = proposal(h)
    decide(h, row)
    assert apply_accepted(h.conn, h.context, row['id'])['ok']
    with h.conn.transaction():
        h.conn.execute('SET LOCAL ROLE rail_result_reader')
        full = versions.read(h.context, wid)
        assert full['ok'], full
        assert full['spec']['version'] == 2
        h.conn.execute('RESET ROLE')
    with pytest.raises(psycopg.errors.InsufficientPrivilege), h.conn.transaction():
        h.conn.execute('SET LOCAL ROLE rail_result_reader')
        h.store._call('serve.approval_decide', h.context, row['id'], 'accepted', row['preview']['sha256'])

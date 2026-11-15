"""The private HTTP boundary must preserve MCP errors and host-only attribution."""

from contextlib import contextmanager
from copy import deepcopy

from fastapi.testclient import TestClient

from .fixtures import annotation

PROTOCOL = '2025-11-25'
HEADERS = {'Accept': 'application/json, text/event-stream', 'MCP-Protocol-Version': PROTOCOL}


def client_for(implementation, service):
    @contextmanager
    def provider():
        yield service
    return TestClient(implementation.create_app(provider))


def rpc(client, method, params=None, request_id=1, headers=None):
    return client.post('/mcp', json={'jsonrpc': '2.0', 'id': request_id, 'method': method, 'params': params or {}}, headers=headers or HEADERS)


def call_params(name, args, ctx):
    return {'name': name, 'arguments': args, '_meta': {'railway/context': ctx}}


def test_mcp_handshake_and_discovery(implementation):
    client = client_for(implementation, implementation.WorkspaceTools(None))
    result = rpc(client, 'initialize', {'protocolVersion': PROTOCOL, 'capabilities': {}, 'clientInfo': {'name': 'TW test', 'version': '1'}}).json()['result']
    assert result['protocolVersion'] == PROTOCOL
    assert result['serverInfo']['name'] == 'rail-workspace'
    assert result['capabilities'] == {'tools': {}}
    assert [t['name'] for t in rpc(client, 'tools/list').json()['result']['tools']] == ['render_widget', 'step_rescale', 'step_append', 'widget_annotate']
    notification = client.post('/mcp', json={'jsonrpc': '2.0', 'method': 'notifications/initialized'}, headers=HEADERS)
    assert notification.status_code == 202 and not notification.content
    assert client.get('/mcp', headers=HEADERS).status_code == 405


def test_mcp_context_is_separate_from_model_arguments(implementation, server, h):
    client = client_for(implementation, server)
    ctx = h.ctx(None)
    args = {'handle': h.left, 'preset': 'line', 'title': None}
    response = rpc(client, 'tools/call', call_params('render_widget', args, ctx)).json()
    result = response['result']
    assert result['isError'] is False
    assert result['structuredContent']['data']['version'] == 1
    counts = h.counts()
    assert rpc(client, 'tools/call', call_params('render_widget', args, ctx)).json() == response
    assert h.counts() == counts
    forged = dict(args, context=ctx | {'origin': 'template'})
    result = rpc(client, 'tools/call', call_params('render_widget', forged, h.ctx(None))).json()['result']
    assert result['isError'] and result['structuredContent']['code'] == 'INVALID_ARGUMENT'
    assert h.counts() == counts
    # Identity in arguments never serves as a substitute for trusted metadata.
    missing = rpc(client, 'tools/call', {'name': 'render_widget', 'arguments': args}).json()
    assert missing['result']['isError']
    assert h.counts() == counts


def test_mcp_stale_and_user_actions_are_not_model_operations(implementation, server, h):
    client = client_for(implementation, server)
    first = server.call('render_widget', {'handle': h.left, 'preset': 'line', 'title': None}, h.ctx(None))
    wid = first['data']['widget_id']
    server.call('widget_annotate', annotation(wid), h.ctx(1))
    stale_ctx = h.ctx(1)
    expected = server.call('widget_annotate', annotation(wid), stale_ctx)
    result = rpc(client, 'tools/call', call_params('widget_annotate', annotation(wid), stale_ctx)).json()['result']
    assert result['isError'] and result['structuredContent'] == expected
    for name in ('widget_undo', 'control_patch', 'request_fetch'):
        body = rpc(client, 'tools/call', call_params(name, {}, h.ctx(2))).json()
        assert body['error']['code'] == -32602
    assert client.post(f'/api/widgets/{wid}/undo', json={}).status_code == 404


def test_http_refuses_browser_origin_bad_protocol_and_invalid_rpc(implementation):
    client = client_for(implementation, implementation.WorkspaceTools(None))
    assert rpc(client, 'tools/list', headers=HEADERS | {'Origin': 'https://attacker.invalid'}).status_code == 403
    assert rpc(client, 'tools/list', headers=HEADERS | {'MCP-Protocol-Version': 'wrong'}).status_code == 400
    assert rpc(client, 'tools/list', headers={'Accept': 'application/json'}).status_code == 400
    assert rpc(client, 'unknown').json()['error']['code'] == -32601
    assert client.post('/mcp', content='{', headers=HEADERS | {'Content-Type': 'application/json'}).json()['error']['code'] == -32700
    for invalid in ([], {'method': 'tools/list'}, {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list', 'params': {'sql': 'SELECT 1'}}):
        result = client.post('/mcp', json=invalid, headers=HEADERS)
        assert 'error' in result.json()


def test_missing_or_malformed_host_context_fails_closed(implementation, server, h):
    client = client_for(implementation, server)
    before = h.counts()
    params = call_params('render_widget', {'handle': h.left, 'preset': 'line', 'title': None}, h.ctx(None))
    for mutate in ('missing', 'extra', 'bad_scope', 'origin'):
        bad = deepcopy(params)
        if mutate == 'missing':
            del bad['_meta']
        elif mutate == 'extra':
            bad['_meta']['railway/context']['sql'] = 'SELECT 1'
        elif mutate == 'bad_scope':
            bad['_meta']['railway/context']['workspace_id'] = 'not-a-uuid'
        else:
            bad['_meta']['railway/context']['origin'] = 'control'
        assert rpc(client, 'tools/call', bad).json()['result']['isError']
    assert h.counts() == before

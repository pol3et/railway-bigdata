"""The private HTTP boundary must preserve MCP errors and host-only attribution."""
from tests.engine.PA.helpers import approved_call


from contextlib import contextmanager
from copy import deepcopy

from fastapi.testclient import TestClient

from .fixtures import annotation

PROTOCOL = "2025-11-25"
HEADERS = {
    "Accept": "application/json, text/event-stream",
    "MCP-Protocol-Version": PROTOCOL,
}


def client_for(implementation, service):
    @contextmanager
    def provider():
        yield service

    return TestClient(implementation.create_app(provider))


def rpc(client, method, params=None, request_id=1, headers=None):
    return client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params or {},
        },
        headers=headers or HEADERS,
    )


def call_params(name, args, ctx):
    return {"name": name, "arguments": args, "_meta": {"railway/context": ctx}}


def test_mcp_handshake_and_discovery(implementation):
    client = client_for(implementation, implementation.WorkspaceTools(None))
    result = rpc(
        client,
        "initialize",
        {
            "protocolVersion": PROTOCOL,
            "capabilities": {},
            "clientInfo": {"name": "TW test", "version": "1"},
        },
    ).json()["result"]
    assert result["protocolVersion"] == PROTOCOL
    assert result["serverInfo"]["name"] == "rail-workspace"
    assert result["capabilities"] == {"tools": {}}
    assert [t["name"] for t in rpc(client, "tools/list").json()["result"]["tools"]] == [
        "render_widget",
        "step_rescale",
        "step_append",
        "widget_annotate",
        "widget_reconfigure",
    ]
    notification = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers=HEADERS,
    )
    assert notification.status_code == 202 and not notification.content
    assert client.get("/mcp", headers=HEADERS).status_code == 405


def test_mcp_context_is_separate_from_model_arguments(implementation, server, h):
    client = client_for(implementation, server)
    ctx = h.ctx(None)
    args = {"handle": h.left, "preset": "line", "title": None}
    response = rpc(client, "tools/call", call_params("render_widget", args, ctx)).json()
    result = response["result"]
    assert result["isError"] is False
    assert result["structuredContent"]["data"]["version"] == 1
    counts = h.counts()
    assert (
        rpc(client, "tools/call", call_params("render_widget", args, ctx)).json()
        == response
    )
    assert h.counts() == counts
    forged = dict(args, context=ctx | {"origin": "template"})
    result = rpc(
        client, "tools/call", call_params("render_widget", forged, h.ctx(None))
    ).json()["result"]
    assert (
        result["isError"] and result["structuredContent"]["code"] == "INVALID_ARGUMENT"
    )
    assert h.counts() == counts
    # Identity in arguments never serves as a substitute for trusted metadata.
    missing = rpc(
        client, "tools/call", {"name": "render_widget", "arguments": args}
    ).json()
    assert missing["result"]["isError"]
    assert h.counts() == counts


def test_mcp_stale_and_user_actions_are_not_model_operations(implementation, server, h):
    client = client_for(implementation, server)
    first = approved_call(server,
        "render_widget",
        {"handle": h.left, "preset": "line", "title": None},
        h.ctx(None),
    )
    wid = first["data"]["widget_id"]
    approved_call(server, "widget_annotate", annotation(wid), h.ctx(1))
    stale_ctx = h.ctx(1)
    expected = approved_call(server, "widget_annotate", annotation(wid), stale_ctx)
    result = rpc(
        client, "tools/call", call_params("widget_annotate", annotation(wid), stale_ctx)
    ).json()["result"]
    assert result["isError"] and result["structuredContent"] == expected
    for name in ("widget_undo", "control_patch", "request_fetch"):
        body = rpc(client, "tools/call", call_params(name, {}, h.ctx(2))).json()
        assert body["error"]["code"] == -32602
    assert client.post(f"/api/widgets/{wid}/undo", json={}).status_code == 404


def test_http_refuses_browser_origin_bad_protocol_and_invalid_rpc(implementation):
    client = client_for(implementation, implementation.WorkspaceTools(None))
    assert (
        rpc(
            client,
            "tools/list",
            headers=HEADERS | {"Origin": "https://attacker.invalid"},
        ).status_code
        == 403
    )
    assert (
        rpc(
            client, "tools/list", headers=HEADERS | {"MCP-Protocol-Version": "wrong"}
        ).status_code
        == 400
    )
    assert (
        rpc(client, "tools/list", headers={"Accept": "application/json"}).status_code
        == 406
    )
    assert rpc(client, "unknown").json()["error"]["code"] == -32601
    assert (
        client.post(
            "/mcp", content="{", headers=HEADERS | {"Content-Type": "application/json"}
        ).json()["error"]["code"]
        == -32700
    )
    for invalid in (
        [],
        {"method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/list",
            "params": {"sql": "SELECT 1"},
        },
    ):
        result = client.post("/mcp", json=invalid, headers=HEADERS)
        assert "error" in result.json()


def test_missing_or_malformed_host_context_fails_closed(implementation, server, h):
    client = client_for(implementation, server)
    before = h.counts()
    params = call_params(
        "render_widget",
        {"handle": h.left, "preset": "line", "title": None},
        h.ctx(None),
    )
    for mutate in ("missing", "extra", "bad_scope", "origin"):
        bad = deepcopy(params)
        if mutate == "missing":
            del bad["_meta"]
        elif mutate == "extra":
            bad["_meta"]["railway/context"]["sql"] = "SELECT 1"
        elif mutate == "bad_scope":
            bad["_meta"]["railway/context"]["workspace_id"] = "not-a-uuid"
        else:
            bad["_meta"]["railway/context"]["origin"] = "control"
        assert rpc(client, "tools/call", bad).json()["result"]["isError"]
    assert h.counts() == before


def test_real_provider_commits_before_return_and_health(implementation, database_url):
    import psycopg

    from .fixtures import Harness

    with psycopg.connect(database_url, autocommit=True) as setup:
        h = Harness(setup)
        client = TestClient(
            implementation.create_app(implementation.database_provider(database_url))
        )
        assert client.get("/health").status_code == 200
        params = call_params(
            "render_widget",
            {"handle": h.left, "preset": "line", "title": None},
            h.ctx(None),
        )
        result = rpc(client, "tools/call", params).json()["result"]
        assert not result["isError"], result
        wid = result["structuredContent"]["data"]["widget_id"]
        # Separate connection: an emitted success cannot precede durable commit.
        assert h.store.read_widget(h.context, wid)["version"] == 1
        assert rpc(client, "tools/call", params).json()["result"] == result
        assert h.store.read_widget(h.context, wid)["version"] == 1
        bad_client = TestClient(
            implementation.create_app(
                implementation.database_provider(
                    "postgresql://postgres@127.0.0.1:1/postgres"
                )
            )
        )
        assert bad_client.get("/health").status_code == 503


def test_transport_bounds_and_context_cannot_hide_in_rpc_fields(
    implementation, server, h
):
    client = client_for(implementation, server)
    before = h.counts()
    params = call_params(
        "render_widget",
        {"handle": h.left, "preset": "line", "title": None},
        h.ctx(None),
    )
    params["context"] = h.ctx(None)
    assert rpc(client, "tools/call", params).json()["error"]["code"] == -32602
    assert h.counts() == before
    assert (
        client.post(
            "/mcp",
            content=b" " * 65537,
            headers=HEADERS | {"Content-Type": "application/json"},
        ).status_code
        == 413
    )
    assert (
        client.post(
            "/mcp", content="{}", headers=HEADERS | {"Content-Type": "text/plain"}
        ).status_code
        == 415
    )


def test_concurrent_duplicate_requests_publish_one_version(
    implementation, database_url
):
    from concurrent.futures import ThreadPoolExecutor

    import psycopg

    from .fixtures import Harness

    with psycopg.connect(database_url, autocommit=True) as setup:
        h = Harness(setup)
        params = call_params(
            "render_widget",
            {"handle": h.left, "preset": "line", "title": None},
            h.ctx(None),
        )
        app = implementation.create_app(implementation.database_provider(database_url))

        def request():
            with TestClient(app) as client:
                return rpc(client, "tools/call", params).json()["result"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: request(), range(2)))
        assert results[0] == results[1] and not results[0]["isError"], results
        wid = results[0]["structuredContent"]["data"]["widget_id"]
        assert h.store.read_widget(h.context, wid)["version"] == 1
        assert (
            setup.execute(
                "SELECT count(*) FROM serve.widget_version WHERE widget_id=%s", (wid,)
            ).fetchone()[0]
            == 1
        )


def test_private_user_surface_edits_and_undo_without_model_tools(
    implementation, server, h
):
    client = client_for(implementation, server)
    first = approved_call(server,
        "render_widget",
        {"handle": h.left, "preset": "line", "title": None},
        h.ctx(None),
    )
    wid = first["data"]["widget_id"]
    edited = client.post(
        "/user/edits",
        json={
            "widget_id": wid,
            "kind": "view",
            "preset": "table",
            "base_period": None,
            "context": h.ctx(1, control=True),
        },
    )
    assert edited.status_code == 200
    assert edited.json()["ok"] and edited.json()["version"]["version"] == 2, edited.text
    ctx = h.ctx(2, control=True, origin="undo")
    body = {"widget_id": wid, "scope": "call", "context": ctx}
    undone = client.post("/user/undo", json=body)
    assert undone.json()["ok"] and undone.json()["version"]["version"] == 3, undone.text
    assert undone.json()["spec"]["view"]["preset"] == "line"
    counts = h.counts()
    assert client.post("/user/undo", json=body).json() == undone.json()
    assert h.counts() == counts
    # A chat-attributed call cannot masquerade as a direct user operation.
    refused = client.post(
        "/user/edits",
        json={
            "widget_id": wid,
            "kind": "view",
            "preset": "table",
            "base_period": None,
            "context": h.ctx(3),
        },
    ).json()
    assert refused["code"] == "INVALID_ARGUMENT"
    assert h.counts() == counts
    # Neither full host envelope nor user operation is accepted as a model call.
    tool_names = [
        d["name"] for d in rpc(client, "tools/list").json()["result"]["tools"]
    ]
    assert "control" not in tool_names and "undo" not in tool_names
    bad = client.post("/user/undo", json=body | {"sql": "SELECT 1"})
    assert bad.json()["code"] == "INVALID_ARGUMENT"


def test_non_json_numbers_and_duplicate_members_are_rejected(implementation):
    client = client_for(implementation, implementation.WorkspaceTools(None))
    invalid = (
        '{"jsonrpc":"2.0","id":1,"id":2,"method":"tools/list"}',
        '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"test","version":NaN}}}',
    )
    for body in invalid:
        reply = client.post(
            "/mcp", content=body, headers=HEADERS | {"Content-Type": "application/json"}
        )
        assert reply.json()["error"]["code"] == -32700


def test_initialize_requires_well_typed_client_identity(implementation):
    client = client_for(implementation, implementation.WorkspaceTools(None))
    for params in (
        {
            "protocolVersion": None,
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
        {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {}},
    ):
        assert rpc(client, "initialize", params).json()["error"]["code"] == -32602

"""Private, stateless MCP Streamable HTTP with JSON responses and no SSE feed."""

import json
from contextlib import contextmanager
from threading import Event, Lock

import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from railway_engine.calculations import CalculationError
from railway_engine.widgets.versions import WidgetVersions

from .service import TOOLS, WorkspaceTools, _validate

PROTOCOL_VERSION = "2025-11-25"
MAX_BODY_BYTES = 65536


def _strict_json(raw):
    def members(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("Duplicate JSON member")
            value[key] = item
        return value

    def constant(value):
        raise ValueError("Non-JSON number")

    return json.loads(raw, object_pairs_hook=members, parse_constant=constant)


def _error(request_id, code, message, status=200):
    return JSONResponse(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": code, "message": message},
        },
        status_code=status,
    )


def database_provider(database_url):
    """Each request owns and closes its transaction before HTTP returns."""

    @contextmanager
    def provider():
        with (
            psycopg.connect(
                database_url, autocommit=True, connect_timeout=3
            ) as connection,
            connection.transaction(),
        ):
            connection.execute("SET LOCAL statement_timeout = '3s'")
            connection.execute("SET LOCAL lock_timeout = '3s'")
            yield WorkspaceTools(WidgetVersions(connection))

    return provider


def create_app(provider, *, server_name="rail-workspace", service_type=WorkspaceTools, tool_names=TOOLS):
    """The transport trusts only the private agent host, never browser callers.

    RR injects C RequestContext at params._meta['railway/context']; it never
    copies model metadata. The model supplies params.arguments only. ST invokes
    control/undo through WorkspaceTools directly after authenticating its user.
    Deployment must keep this endpoint private as in P's Compose network.
    """
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    active, active_lock = {}, Lock()

    def connection_of(service):
        return service.versions.connection if isinstance(service, WorkspaceTools) else service.connection

    @app.middleware("http")
    async def private_host(request, call_next):
        if request.headers.get("origin") is not None:
            return Response(status_code=403)
        return await call_next(request)

    @app.get("/health")
    def health():
        try:
            with provider() as service:
                # Probe the running service's real dependency, not just import.
                connection = connection_of(service)
                connection.execute("SELECT 1").fetchone()
                connection.execute("SELECT 'serve.read_result(jsonb,text,integer,integer)'::regprocedure").fetchone()
            return {
                "ok": True,
                "server": server_name,
                "protocolVersion": PROTOCOL_VERSION,
            }
        except Exception:  # noqa: BLE001 -- sanitize the private HTTP boundary
            return JSONResponse(
                {"ok": False, "server": server_name}, status_code=503
            )

    @app.get("/mcp")
    def no_event_feed():
        return Response(status_code=405, headers={"Allow": "POST"})

    def dispatch(body, state):
        ident, method, params = body.get("id"), body["method"], body.get("params", {})
        if method == "initialize":
            if (
                not {"protocolVersion", "capabilities", "clientInfo"} <= params.keys()
                or not isinstance(params["protocolVersion"], str)
                or not isinstance(params["clientInfo"], dict)
                or not isinstance(params["clientInfo"].get("name"), str)
                or not isinstance(params["clientInfo"].get("version"), str)
                or not isinstance(params["capabilities"], dict)
            ):
                return _error(ident, -32602, "Invalid initialize parameters.")
            result = {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": server_name, "version": "1.0.0"},
            }
        elif method == "ping" and not params:
            result = {}
        elif method == "tools/list" and not params:
            result = {"tools": service_type(None).tools()}
        elif method == "tools/call":
            if (
                not {"name", "arguments"} <= params.keys()
                or set(params) - {"name", "arguments", "_meta"}
                or not isinstance(params.get("name"), str)
                or params["name"] not in tool_names
            ):
                return _error(
                    ident, -32602, "Unknown workspace tool or invalid call parameters."
                )
            meta = params.get("_meta")
            context = meta.get("railway/context") if isinstance(meta, dict) else None
            try:
                with provider() as service:
                    state["connection"] = connection_of(service)
                    turn = meta.get("railway/turn") if isinstance(meta, dict) else None
                    if turn is not None:
                        if not isinstance(turn, dict) or not isinstance(turn.get("expires_at"), str):
                            return _error(ident, -32602, "Invalid trusted turn metadata.")
                        service.expires_at = turn["expires_at"]
                        if hasattr(service, "manifest_handle"):
                            service.manifest_handle = turn.get("manifest_handle")
                    if state["cancel"].is_set():
                        raise psycopg.errors.QueryCanceled("Request cancelled")
                    if hasattr(service,'cancel'):service.cancel=state['cancel']
                    payload = service.call(params["name"], params["arguments"], context)
                    result = {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    payload, ensure_ascii=False, allow_nan=False
                                ),
                            }
                        ],
                        "structuredContent": payload,
                        "isError": not payload["ok"],
                    }
                    if payload["ok"] and hasattr(service, "facts"):
                        facts = service.facts(context, payload["handle"])
                        result["_meta"] = {"railway/facts": facts}
                        if hasattr(service, 'metadata'):
                            result['_meta'].update(service.metadata(context,payload))
                        if params["name"] == "analyze":
                            from railway_engine.runtime.routing.checks import claim_template
                            stored = service.result(context, payload["handle"])
                            field = params["arguments"]["recipe"]
                            result["_meta"]["railway/claims"] = [dict(id="change-"+row["values"]["geo"],
                                text=claim_template(stored,row,field), relation="derived", evidence_ids=row["evidence_ids"],
                                value_refs=[dict(ref="v1",handle=payload["handle"],row_id=row["row_id"],column=field)],
                                quote_refs=[],corroborated_by=[],independence=None) for row in stored["data"]]
                    if state["cancel"].is_set():
                        raise psycopg.errors.QueryCanceled("Request cancelled")
            except (psycopg.errors.QueryCanceled, psycopg.errors.LockNotAvailable):
                if state["cancel"].is_set():
                    return Response(status_code=202)
                payload = CalculationError(
                    "TIMEOUT",
                    "The widget operation timed out; retry only with the same request identity.",
                ).as_dict()
                result = {
                    "content": [{"type": "text", "text": json.dumps(payload)}],
                    "structuredContent": payload,
                    "isError": True,
                }
            except Exception:  # noqa: BLE001 -- sanitize the private HTTP boundary
                # Never expose driver text, DSNs or user content in an RPC error.
                return _error(
                    ident,
                    -32603,
                    "Workspace dependency unavailable; retry only with the same request identity.",
                )
        elif method in ("initialize", "ping", "tools/list"):
            return _error(ident, -32602, "Invalid method parameters.")
        else:
            return _error(ident, -32601, "Method not found.")
        return JSONResponse({"jsonrpc": "2.0", "id": ident, "result": result})

    async def user_operation(request, kind):
        if (
            request.headers.get("content-type", "").split(";")[0].strip().lower()
            != "application/json"
        ):
            return Response(status_code=415)
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > MAX_BODY_BYTES:
                return Response(status_code=413)
        try:
            body = _strict_json(raw)
            _validate(
                "schema/widget.schema.json#/$defs/"
                + ("ControlEdit" if kind == "control" else "Undo"),
                body,
            )
        except (ValueError, UnicodeDecodeError) as exc:
            payload = (
                exc.as_dict()
                if isinstance(exc, CalculationError)
                else CalculationError(
                    "INVALID_ARGUMENT", "Invalid direct-action JSON."
                ).as_dict()
            )
            return JSONResponse(payload, status_code=400)

        def apply():
            try:
                with provider() as service:
                    if kind == "control":
                        payload = service.control(
                            body["context"],
                            body["widget_id"],
                            kind=body["kind"],
                            preset=body["preset"],
                            base_period=body["base_period"],
                        )
                    else:
                        payload = service.undo(
                            body["context"], body["widget_id"], scope=body["scope"]
                        )
                    response = JSONResponse(payload)
                return response
            except (psycopg.errors.QueryCanceled, psycopg.errors.LockNotAvailable):
                return JSONResponse(
                    CalculationError(
                        "TIMEOUT",
                        "The widget operation timed out; retry only with the same request identity.",
                    ).as_dict()
                )
            except Exception:  # noqa: BLE001 -- sanitize the private HTTP boundary
                return JSONResponse(
                    {
                        "error": "Workspace dependency unavailable; retry only with the same request identity."
                    },
                    status_code=503,
                )

        return await run_in_threadpool(apply)

    @app.post("/user/edits")
    async def user_edits(request: Request):
        return await user_operation(request, "control")

    @app.post("/user/undo")
    async def user_undo(request: Request):
        return await user_operation(request, "undo")

    @app.post("/mcp")
    async def mcp(request: Request):
        accept = request.headers.get("accept", "")
        if "application/json" not in accept or "text/event-stream" not in accept:
            return _error(
                None, -32600, "Accept must include JSON and event-stream.", 406
            )
        if (
            request.headers.get("content-type", "").split(";")[0].strip().lower()
            != "application/json"
        ):
            return _error(None, -32600, "JSON content type required.", 415)
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > MAX_BODY_BYTES:
                return _error(None, -32600, "Request too large.", 413)
        try:
            body = _strict_json(raw)
        except (ValueError, UnicodeDecodeError):
            return _error(None, -32700, "Parse error.")
        if (
            not isinstance(body, dict)
            or body.get("jsonrpc") != "2.0"
            or not isinstance(body.get("method"), str)
            or not isinstance(body.get("params", {}), dict)
            or set(body) - {"jsonrpc", "id", "method", "params"}
            or ("id" in body and (type(body["id"]) not in (str, int)))
        ):
            return _error(None, -32600, "Invalid request.")
        if (
            body["method"] != "initialize"
            and request.headers.get("mcp-protocol-version") != PROTOCOL_VERSION
        ):
            return _error(
                body.get("id"), -32600, "Pinned protocol version required.", 400
            )
        if "id" not in body:
            if body["method"] not in (
                "notifications/initialized",
                "notifications/cancelled",
            ):
                return _error(
                    None, -32600, "Only lifecycle notifications are accepted.", 400
                )
            if body["method"] == "notifications/cancelled":
                request_id = body.get("params", {}).get("requestId")
                if type(request_id) in (str, int):
                    with active_lock:
                        states = active.get(request_id, [])
                        connections = []
                        for state in states:
                            state["cancel"].set()
                            if state["connection"] is not None:
                                connections.append(state["connection"])
                    for connection in connections:
                        await run_in_threadpool(connection.cancel_safe, timeout=1)
            return Response(status_code=202)
        state = {"cancel": Event(), "connection": None}
        with active_lock:
            active.setdefault(body["id"], []).append(state)
        try:
            return await run_in_threadpool(dispatch, body, state)
        finally:
            with active_lock:
                active[body["id"]].remove(state)
                if not active[body["id"]]:
                    del active[body["id"]]

    return app

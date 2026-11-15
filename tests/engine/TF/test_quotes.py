"""U23–U27: trusted windows, not model text, authorize exact quotations."""
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace

import pytest

from railway_engine.calculations import CalculationError


@pytest.fixture
def quote_env(monkeypatch):
    from railway_engine.tools.evidence import quotes
    text = "🚆 Before: Cafe\u0301 — preserved. After."
    ctx = dict(agent_run_id="run", task_id="task", workspace_id="workspace", conversation_id="conversation")
    manifest = {"evidence_manifest_sha": "a" * 64}
    window = dict(passage_id="passage", text=text, start=0, end=len(text),
                  evidence_id="evidence", display="full", retention="original_bytes",
                  strength="native_verified")
    saved = {}
    class Store:
        def __init__(self, db): pass
        def save_result(self, context, payload, lineage):
            handle = "read-" + str(len(saved))
            saved[handle] = deepcopy(payload) | context | {"data": deepcopy(payload["output"])}
            return {"handle": handle}
    monkeypatch.setattr(quotes, "ServingStore", Store)
    monkeypatch.setattr(quotes, "load", lambda *args: manifest)
    monkeypatch.setattr(quotes, "read_complete", lambda store, context, handle: saved[handle])
    monkeypatch.setattr(quotes.SearchService, "for_task", lambda *args, **kw:
                        SimpleNamespace(read_passage=lambda *a, **k: deepcopy(window)))
    db = SimpleNamespace(transaction=nullcontext)
    return SimpleNamespace(quotes=quotes, db=db, ctx=ctx, window=window, saved=saved, text=text)


def read(env):
    return env.quotes.read_frozen_passage(env.db, env.ctx, "manifest", "passage")["handle"]


def resolve(env, start, end, handles):
    return env.quotes.resolve_quote(env.db, env.ctx, "manifest", "passage", start, end, read_handles=handles)


def test_U23_U24_exact_unicode_code_points(quote_env):
    e = quote_env
    handle = read(e)
    start, end = e.text.index("Cafe"), e.text.index(" —")
    result = resolve(e, start, end, [handle])
    assert result == dict(text="Cafe\u0301", passage_id="passage", start=start, end=end,
                          offset_unit="unicode_code_point", evidence_ids=["evidence"])
    assert e.saved[handle]["kind"] == "passage_window"
    assert e.saved[handle]["evidence_manifest_sha"] == "a" * 64


@pytest.mark.parametrize("start,end", [(-1, 4), (False, 4), (0, True), (4, 4), (5, 4), (0, 1501), (0, 100)])
def test_U26_invalid_span(quote_env, start, end):
    e = quote_env
    with pytest.raises(CalculationError):
        resolve(e, start, end, [read(e)])


@pytest.mark.parametrize("change", ["unread", "run", "task", "manifest", "passage", "window", "typed"])
def test_U25_unread_stale_or_replaced_text(quote_env, change):
    e = quote_env
    handle = read(e)
    stored = e.saved[handle]
    if change in ("run", "task"):
        stored[{"run": "agent_run_id", "task": "task_id"}[change]] = "other"
    elif change == "manifest":
        stored["evidence_manifest_sha"] = "b" * 64
    elif change == "passage":
        stored["data"][0]["passage_id"] = "other"
    elif change == "window":
        stored["data"][0]["start"] = 5
    elif change == "typed":
        stored["data"][0]["text"] = "model supplied replacement"
    with pytest.raises(CalculationError):
        resolve(e, 0, 4, [] if change == "unread" else [handle])


@pytest.mark.parametrize("field,value", [("display", "link_only"), ("retention", "metadata_only"), ("strength", "generated")])
def test_U26_policy_refuses_before_save(quote_env, field, value):
    e = quote_env
    e.window[field] = value
    with pytest.raises(CalculationError):
        read(e)
    assert not e.saved


def test_U27_failed_reader_produces_no_result(quote_env, monkeypatch):
    e = quote_env
    def fail(*args, **kwargs):
        raise TimeoutError("synthetic database timeout")
    monkeypatch.setattr(e.quotes.SearchService, "for_task", fail)
    with pytest.raises(TimeoutError):
        read(e)
    assert not e.saved

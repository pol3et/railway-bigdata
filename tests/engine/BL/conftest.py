# ruff: noqa: F811 -- imported pytest fixtures are resolved by parameter name
"""Synthetic boundary fixtures; never quality measurements."""

import asyncio
import time
from copy import deepcopy
from uuid import UUID, uuid4

import pytest

from railway_engine.documents.search.projection import project_passage
from railway_engine.models.settings import Profile
from tests.engine.F.test_search import passage


def uid(n):
    return str(UUID(int=n))


def window(n=1, text="ő 🚆 e\u0301 Railway audit.", **changes):
    return project_passage(passage(n, text, **changes))


def source(p):
    return {
        "source_id": uid(900),
        "evidence_id": p["evidence_id"],
        "kind": "passage",
        "title": "Synthetic audit",
        "publisher": "Test publisher",
        "edition_ref": uid(901),
        "known_from": "2026-11-01T00:00:00Z",
        "locator": deepcopy(p["locator"]),
        "retention": p["retention"],
        "display": p["display"],
        "strength": p["strength"],
        "publisher_url": "https://example.invalid/a.pdf",
        "flags": [],
        "role": "context",
    }


def answer(p=None):
    claims = (
        []
        if p is None
        else [
            {
                "id": "quote",
                "text": "{q1}",
                "relation": "quoted",
                "evidence_ids": [p["evidence_id"]],
                "value_refs": [],
                "quote_refs": [
                    {
                        "ref": "q1",
                        "passage_id": p["passage_id"],
                        "start": 0,
                        "end": len(p["text"]),
                    }
                ],
                "corroborated_by": [],
                "independence": None,
            }
        ]
    )
    return {
        "status": "completed" if claims else "refused",
        "reason": None,
        "answer_type": "passage" if claims else "refusal",
        "claims": claims,
        "verdicts": [],
        "coverage": [],
        "widget_refs": [],
        "limitations": [],
        "question": None,
        "next_actions": [],
    }


class Gateway:
    """Model network boundary only; no service behavior mocked here."""

    def __init__(self, draft):
        self.profile = Profile(
            "hosted",
            "openai",
            "synthetic-model",
            None,
            revision="test",
            adapter="responses",
            reasoning_effort="low",
            capability_record_sha="c" * 64,
            capabilities={
                "tool_calling": True,
                "named_tool_choice": True,
                "forced_final": True,
                "input_token_upper_bound": 100000,
            },
        )
        self.workspace_id = uid(1000)
        self.draft = draft
        self.calls = []
        self.error = None
        self.cost = 0
        self.reused = False
        self.on_call = None

    def complete(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if self.on_call:
            self.on_call(kwargs)
        if self.error:
            raise self.error
        reply = {
            "tool_call": {
                "name": "final_answer",
                "arguments": deepcopy(self.draft),
                "call_id": "call",
            },
            "attempt_id": str(uuid4()),
            "cost": {"settled": self.cost},
            "profile": "hosted",
            "model_id": "synthetic-model",
        }
        if self.reused:
            reply["reused_from"] = reply["attempt_id"]
        return reply


@pytest.fixture
def rig(monkeypatch):
    from railway_engine.evaluation.arms.lexical import service
    from railway_engine.evaluation.arms.lexical.types import (
        CorpusPins,
        Retrieved,
        TrialBinding,
        TrialIdentity,
        profile_digest,
    )
    from railway_engine.evaluation.checkpoint.corpus import empty_state
    from railway_engine.review import digest

    ps = tuple(window(i) for i in range(1, 6))
    gateway = Gateway(answer(ps[0]))
    pins = CorpusPins(
        "a" * 64,
        (uid(100),),
        tuple(p["passage_id"] for p in ps),
        {p["evidence_id"]: source(p) for p in ps},
    )
    binding = TrialBinding(
        TrialIdentity("synthetic", "case", 1, 1),
        pins,
        digest(empty_state()),
        profile_digest(gateway.profile),
        "exposure:synthetic",
    )
    retrieved = Retrieved(ps, (uid(501),), (0.2,), "b" * 64)
    monkeypatch.setattr(service, "retrieve", lambda *a, **kw: retrieved)
    ctx = {
        "workspace_id": gateway.workspace_id,
        "user_id": uid(1001),
        "conversation_id": uid(1002),
        "agent_run_id": uid(1003),
        "task_id": uid(1004),
        "turn_id": uid(1004),
        "tool_call_id": None,
        "idempotency_key": uid(1004),
        "origin": "chat",
        "base_version": None,
        "task": None,
        "source_asof": "2026-11-01T00:00:00Z",
        "system_asof": "2026-11-01T00:00:00Z",
    }
    request = {
        "conversation_id": ctx["conversation_id"],
        "client_request_id": uid(1004),
        "message": {"id": uid(1005), "text": "Railway audit"},
        "selection": [],
        "answer_to": None,
        "report_id": None,
    }
    records = []

    def run(*, bind=None, cancel=None, deadline=None, record=None):
        arm = service.make_arm(
            binding=bind or binding,
            connection=None,
            gateway=gateway,
            record=record or records.append,
        )

        async def collect():
            return [
                e
                async for e in arm(
                    ctx["workspace_id"],
                    ctx["conversation_id"],
                    request,
                    context=ctx,
                    cancel=cancel or asyncio.Event(),
                    deadline=deadline or time.monotonic() + 45,
                )
            ]

        return asyncio.run(collect())

    return {
        "run": run,
        "gateway": gateway,
        "ps": ps,
        "binding": binding,
        "request": request,
        "ctx": ctx,
        "records": records,
        "service": service,
        "retrieved": retrieved,
    }


# Reuse real publication and indexing fixtures; only PDF/layout bytes are synthetic.
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.engine.E.conftest import db, handoff, hints, parser, policy, publication  # noqa: F401


@pytest.fixture
def database():
    from infra.containers.test_support import migrated_test_database

    with migrated_test_database(
        None, "postgresql://postgres@127.0.0.1:55430/postgres"
    ) as url:
        yield url


@pytest.fixture
def raw_root():
    assert (Path.home() / "railway-data/README.md").is_file()
    parent = Path.home() / "railway-data/b-lexical/tests"
    parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=parent, prefix="synthetic-") as path:
        yield Path(path)


@pytest.fixture
def pdf_bytes():
    from io import BytesIO

    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    font = writer._add_object(
        DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
    )
    for _ in range(8):
        page = writer.add_blank_page(600, 800)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(
            b"BT /F1 9 Tf 30 750 Td (The railway report records the project cost as 123.45 EUR. The audit preserves original words and numbers.) Tj ET"
        )
        page[NameObject("/Contents")] = writer._add_object(stream)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


@pytest.fixture
def corpus(publication, db, request):
    from railway_engine.documents.search import SearchService
    from railway_engine.evaluation.arms.lexical.types import CorpusPins
    from railway_engine.review import digest
    from tests.engine.F.conftest import FixedEmbedder

    publisher, draft, images, tables, ctx, _ = publication
    assert len(draft["blocks"]) >= 8, (
        "Synthetic parser produced no passage corpus; check page_reader_failed and document test dependencies"
    )
    policy_override = getattr(request, "param", None)
    if policy_override == "link_only":
        draft["source"]["display"] = "link_only"
    if policy_override == "metadata_only":
        draft["source"]["retention"] = "metadata_only"
    # Synthetic multilingual source windows are explicitly test fixtures.
    for i, b in enumerate(draft["blocks"]):
        b["text"] = "Railway audit Kosten Österreich árvíztűrő ABC-42 " + (
            "long words " * 200 if i == 7 else "source text"
        )
        b["lang"] = "de" if i % 2 else "hu"
        b["strength"] = (
            "generated" if policy_override == "generated" else "text_layer_unchecked"
        )
        b["text_raw"] = b["text"]
        b["heading_path"] = ["Section " + str(i)]
    result = publisher.publish_document(draft, images, tables, ctx)
    reading = result["parse_run_id"]
    search = SearchService(db, embedder=FixedEmbedder(), storage=publisher.storage)
    search.index_reading(
        reading,
        {
            "embedding_model": FixedEmbedder.model,
            "model_revision": FixedEmbedder.revision,
            "keyword_engine": "builtin",
        },
    )
    db.commit()
    rows = search._passages(
        [
            str(r[0])
            for r in db.execute(
                "SELECT id FROM doc.passage WHERE reading_id=%s ORDER BY id", (reading,)
            )
        ]
    )
    ps = []
    for p in rows:
        window = project_passage(
            dict(
                p,
                display="full",
                retention="original_bytes",
                strength="text_layer_unchecked",
            )
        )
        window.update({k: p[k] for k in ("display", "retention", "strength")})
        ps.append(window)
    pins = CorpusPins(
        digest(ps),
        (str(reading),),
        tuple(p["passage_id"] for p in ps),
        {p["evidence_id"]: source(p) for p in ps},
    )
    from dataclasses import replace
    from .test_scope import register_scope
    from railway_engine.evaluation.arms.lexical.types import EvaluationScope
    from railway_engine.review import canonical
    scope_context, corpus_json = register_scope(db, pins.passage_ids)
    pins = replace(pins, scope=EvaluationScope(canonical(scope_context), corpus_json))
    db.commit()
    return pins, rows, search, ctx


@pytest.fixture
def reader(database):
    import psycopg
    from psycopg.conninfo import make_conninfo

    with psycopg.connect(
        make_conninfo(database, user="rail_document_reader"), autocommit=True
    ) as conn:
        yield conn


def qualification(profile):
    """Public v2 fixture; scripted checks establish no provider capability claim."""
    from railway_engine.models.composition import identity_sha256, profile_identity

    return dict(
        profile_identity(profile),
        schema_version=2,
        identity_sha256=identity_sha256(profile),
        qualified_at="2026-11-01T00:00:00Z",
        outcomes=dict(profile.capabilities),
        measurements=[],
        limitation="Synthetic transport checks only",
    )

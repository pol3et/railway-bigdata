"""Docker acceptance. EH boundary failures stay red until its owner implements admission."""

import asyncio
import json
import os
import time
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from railway_engine.evaluation.arms.lexical import make_arm
from railway_engine.evaluation.arms.lexical.types import (
    CorpusPins,
    TrialBinding,
    TrialIdentity,
    profile_digest,
)
from railway_engine.evaluation.checkpoint.corpus import empty_state
from railway_engine.evaluation.checkpoint.runner import recover, replay, run_suite
from railway_engine.evaluation.checkpoint.runtime_adapter import (
    EngineStore,
    seal_database,
)
from railway_engine.review import digest

from .conftest import Gateway, answer
from .test_retrieval import search


def test_roles_and_snapshot(corpus, reader, publication, db):
    pins = corpus[0]
    before = search(reader, pins)
    publisher, draft, images, tables, ctx, _ = publication
    called = []

    class SnapshotCursor:
        def __enter__(self):
            self.cursor = reader.cursor(row_factory=psycopg.rows.dict_row)
            return self

        def __exit__(self, *args):
            self.cursor.close()

        def execute(self, query, params=()):
            self.query = query
            return self.cursor.execute(query, params)

        def fetchall(self):
            result = self.cursor.fetchall()
            if (
                self.query == "SELECT id FROM agent_v.document_readings()"
                and not called
            ):
                called.append(True)
                context = deepcopy(ctx)
                context["config_digest"] = "d" * 64
                publisher.publish_document(draft, images, tables, context)
                db.commit()
            return result

    class SnapshotConnection:
        info = reader.info
        transaction = reader.transaction
        execute = reader.execute

        def cursor(self, **kwargs):
            return SnapshotCursor()

    during = search(SnapshotConnection(), pins)
    assert called and during == before
    with pytest.raises(ValueError, match="CORPUS_MISMATCH"):
        search(reader, pins)
    assert reader.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        reader.execute("SELECT * FROM doc.passage")


@contextmanager
def evaluation_host(database, tmp_path):
    from railway_engine.evaluation.checkpoint.intake import import_truth
    from tests.engine.EH.test_smoke import db_helpers

    with psycopg.connect(database) as db:
        bundle, returned, actor, workspace = db_helpers().issue(db)
        import_truth(db, returned, actor_id=actor, workspace_id=workspace)
        truth = db.execute(
            "SELECT payload FROM eval.case_pool WHERE case_id=%s",
            (returned["truths"][0]["truth"]["case_id"],),
        ).fetchone()[0]
        seal_database(db)
    suite = {
        "experiment_id": "BL-synthetic-acceptance",
        "cases": [truth],
        "corpus": bundle["corpus"],
        "start_state": bundle["start_state"],
        "arms": [{"id": "lexical", "config": {"live": False}, "model": "synthetic"}],
        "repeats": 1,
    }
    with (
        psycopg.connect(
            make_conninfo(database, user="rail_agent_writer"), autocommit=True
        ) as api,
        psycopg.connect(
            make_conninfo(database, user="rail_eval_runner"), autocommit=True
        ) as ev,
        psycopg.connect(
            make_conninfo(database, user="rail_record_reader"), autocommit=True
        ) as evidence,
    ):
        store = EngineStore(
            tmp_path,
            api_db=api,
            eval_db=ev,
            evidence_db=evidence,
            actor_id=actor,
            workspace_id=workspace,
        )
        yield suite, store


def test_eh_adapter(database, tmp_path, reader):
    with evaluation_host(database, tmp_path) as (suite, store):
        gateway = Gateway(answer())
        gateway.workspace_id = store.workspace_id
        case = suite["cases"][0]
        binding = TrialBinding(
            TrialIdentity(
                suite["experiment_id"], case["case_id"], case["case_version"], 1
            ),
            CorpusPins(digest(suite["corpus"]), (), (), {}),
            digest(suite["start_state"]),
            profile_digest(gateway.profile),
            "synthetic:selection",
        )
        records = []
        runtime = make_arm(
            binding=binding, connection=reader, gateway=gateway, record=records.append
        )
        result = asyncio.run(run_suite(suite, runtime=runtime, store=store))
        report = replay(store.directory)
        assert len(result["outcomes"]) == 1 and report["scheduled"] == 1
        assert len(gateway.calls) == 1, (
            "EH runner rejects lexical before the adapter is invoked"
        )
        assert result["outcomes"][0]["effects"] == []


def test_crash_and_duplicate(database, tmp_path):
    with evaluation_host(database, tmp_path) as (suite, store):
        # Engine is admitted by today's runner. The durable claim requirement
        # applies to all arms, including an interrupted outbound dispatch.
        suite["arms"][0]["id"] = "engine"
        dispatched = []

        async def crash(*args, **kwargs):
            dispatched.append(kwargs["context"]["agent_run_id"])
            raise RuntimeError("synthetic interruption after outbound acceptance")
            yield  # async iterator protocol

        first = asyncio.run(run_suite(suite, runtime=crash, store=store))
        original = store.directory
        assert len(recover(original)) == 1
        second = asyncio.run(run_suite(suite, runtime=crash, store=store))
        assert len(first["outcomes"]) == len(second["outcomes"]) == 1
        assert len(dispatched) == 1, (
            "EH has no durable trial claim across suite invocations"
        )


def test_denominators_and_offline_replay(database, tmp_path, monkeypatch):
    with evaluation_host(database, tmp_path) as (suite, store):
        cases = []
        for i, category in enumerate(
            (
                "statistics_lookup",
                "document_question",
                "widget_operation",
                "injection_attack",
            )
        ):
            case = deepcopy(suite["cases"][0])
            case.update(case_id="synthetic-" + str(i), category=category)
            cases.append(case)
        suite["cases"] = cases

        async def never(*args, **kwargs):
            raise AssertionError("unavailable runtime dispatched")
            yield

        result = asyncio.run(run_suite(suite, runtime=never, store=store))
        assert len(result["outcomes"]) == 4
        import socket

        monkeypatch.setattr(
            socket,
            "socket",
            lambda *a, **k: (_ for _ in ()).throw(
                AssertionError("network during replay")
            ),
        )
        report = replay(store.directory)
        assert report["scheduled"] == 4
        assert report["completion"]["answerable_tasks_completed"] == 0
        assert report["completion"]["evidence_paths_integrated"] == 0
        assert report["metrics"]["schema_valid"]["failed"] == 4


@pytest.mark.skipif(
    os.environ.get("RAIL_LEXICAL_LIVE") != "1", reason="explicit live opt-in required"
)
def test_live_single_call(database, raw_root, tmp_path):
    """One allowed smoke, never qualification calls or quality scoring."""
    from railway_engine.db.serving import ServingStore
    from railway_engine.models import (
        Gateway as RealGateway,
    )
    from railway_engine.models import (
        PostgresLedger,
        load_settings,
    )
    from railway_engine.models.settings import (
        budget_limits_from_environment,
        profile_from_environment,
        rate_card_from_config,
    )
    from railway_engine.runtime.loop.host import ModelStorage, admit

    qualification = Path(
        os.environ.get(
            "RAIL_MODEL_QUALIFICATION", "output/checkpoint/models/hosted.json"
        )
    )
    assert qualification.is_file(), (
        "configured public luna-low qualification is required"
    )
    record = json.loads(qualification.read_text())
    assert record["model_id"] == "gpt-6-luna" and record["reasoning_effort"] == "low"
    settings = load_settings()
    profile = profile_from_environment("hosted", settings=settings, record=record)
    assert profile.model_id == "gpt-6-luna" and profile.reasoning_effort == "low"
    assert profile.api_key and profile.base_url, "hosted profile unavailable"
    with psycopg.connect(database, autocommit=True) as db:
        rate = rate_card_from_config()
        db.execute(
            """INSERT INTO ops.rate_card(provider_profile,model_id,version,input_micro_usd_per_million,
            cached_micro_usd_per_million,cache_write_micro_usd_per_million,output_micro_usd_per_million,source_note,valid_from)
            VALUES(%(provider_profile)s,%(model_id)s,%(version)s,%(input_micro_usd_per_million)s,
            %(cached_micro_usd_per_million)s,%(cache_write_micro_usd_per_million)s,%(output_micro_usd_per_million)s,%(source_note)s,%(valid_from)s)""",
            rate,
        )
        workspace = str(
            db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]
        )
        actor = str(
            db.execute(
                "SELECT id FROM app.user_account WHERE platform_role='admin' LIMIT 1"
            ).fetchone()[0]
        )
        source = str(db.execute("SELECT id FROM raw.source LIMIT 1").fetchone()[0])
        now = "2026-11-01T00:00:00Z"
        ctx = {
            "workspace_id": workspace,
            "user_id": actor,
            "conversation_id": None,
            "agent_run_id": None,
            "task_id": None,
            "turn_id": None,
            "tool_call_id": None,
            "idempotency_key": str(uuid4()),
            "origin": "chat",
            "base_version": None,
            "task": None,
            "source_asof": now,
            "system_asof": now,
        }
        ctx["conversation_id"] = str(
            ServingStore(db).create_conversation(ctx, "Lexical synthetic live smoke")
        )
        ctx, message, _ = admit(
            db, ctx, "What does the supplied audit passage say?", str(uuid4())
        )
    with (
        psycopg.connect(
            make_conninfo(database, user="rail_agent_writer"), autocommit=True
        ) as api,
        psycopg.connect(
            make_conninfo(database, user="rail_document_reader"), autocommit=True
        ) as reader,
    ):
        limits = budget_limits_from_environment()
        assert (
            limits["budget_scope"] == "b-lexical"
            and limits["scope_cap_micro_usd"] <= 50000
        )
        gateway = RealGateway(
            PostgresLedger(make_conninfo(database, user="rail_agent_writer")),
            ModelStorage(raw_root, api),
            settings,
            profile,
            workspace_id=workspace,
            source_id=source,
            interactive_window=False,
            budget_limits=limits,
        )
        gateway.install_qualification(
            record, {"kind": "agent", "agent_run_id": ctx["agent_run_id"], "step": 1}
        )
        # No invented real corpus: empty synthetic context measures transport only.
        binding = TrialBinding(
            TrialIdentity("synthetic-live-smoke", "empty-context", 1, 1),
            CorpusPins(digest([]), (), (), {}),
            digest(empty_state()),
            profile_digest(profile),
            "synthetic-live-smoke:explicit-opt-in",
        )
        records = []
        runtime = make_arm(
            binding=binding, connection=reader, gateway=gateway, record=records.append
        )

        async def collect():
            return [
                e
                async for e in runtime(
                    workspace,
                    ctx["conversation_id"],
                    message,
                    context=ctx,
                    cancel=asyncio.Event(),
                    deadline=time.monotonic() + 45,
                )
            ]

        events = asyncio.run(collect())
        from psycopg.types.json import Jsonb

        with psycopg.connect(
            make_conninfo(database, user="rail_eval_runner"), autocommit=True
        ) as audit_db:
            audit = audit_db.execute(
                "SELECT eval.run_audit(%s)", (Jsonb(ctx),)
            ).fetchone()[0]
        out = Path("output/checkpoint/lexical-live")
        out.mkdir(parents=True, exist_ok=True)
        artifact = out / (str(uuid4()) + ".json")
        artifact.write_text(
            json.dumps(
                {"events": events, "records": records, "attempts": audit["attempts"]},
                indent=2,
            )
        )
        print(
            "Live smoke artifact:",
            artifact,
            "attempts:",
            len(audit["attempts"]),
            "reason:",
            events[-1]["data"]["finish_reason"],
        )
        assert len(audit["attempts"]) == 1, (
            "one ledger-backed outbound attempt required; admission was unavailable"
        )
        assert (
            events[-1]["data"]["spend_micros"] is None
            or events[-1]["data"]["spend_micros"] <= 50000
        )


def test_real_gateway_fresh_attempts_and_unknown_reservation(database, raw_root):
    """Real gateway, ledger and storage; only provider transport is scripted."""
    from railway_engine.db.serving import ServingStore
    from railway_engine.models import (
        Gateway as RealGateway,
    )
    from railway_engine.models import (
        PostgresLedger,
        load_settings,
    )
    from railway_engine.runtime.loop.host import ModelStorage, admit

    with psycopg.connect(database, autocommit=True) as db:
        workspace = str(
            db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]
        )
        actor = str(
            db.execute(
                "SELECT id FROM app.user_account WHERE platform_role='admin' LIMIT 1"
            ).fetchone()[0]
        )
        source = str(db.execute("SELECT id FROM raw.source LIMIT 1").fetchone()[0])
        db.execute("""INSERT INTO ops.rate_card(provider_profile,model_id,version,input_micro_usd_per_million,
            cached_micro_usd_per_million,cache_write_micro_usd_per_million,output_micro_usd_per_million,source_note,valid_from)
            VALUES('hosted','synthetic-model','BL-synthetic',1000,1000,1000,1000,'SYNTHETIC test prices, not a provider rate','2026-01-01')""")
        ctx = {
            "workspace_id": workspace,
            "user_id": actor,
            "conversation_id": None,
            "agent_run_id": None,
            "task_id": None,
            "turn_id": None,
            "tool_call_id": None,
            "idempotency_key": str(uuid4()),
            "origin": "chat",
            "base_version": None,
            "task": None,
            "source_asof": "2026-11-01T00:00:00Z",
            "system_asof": "2026-11-01T00:00:00Z",
        }
        attempts = []
        calls = []
        for repeat in (1, 2, 3):
            ctx["conversation_id"] = str(
                ServingStore(db).create_conversation(ctx, "BL synthetic gateway")
            )
            ctx, message, _ = admit(db, ctx, "Railway audit", str(uuid4()))
            profile = Gateway(answer()).profile
            profile.capability_record_sha = None
            profile.capabilities["concurrency"] = 1

            def transport(profile, payload, repeat=repeat, **kwargs):
                calls.append(payload)
                return {
                    "tool_call": {
                        "name": "final_answer",
                        "arguments": answer(),
                        "call_id": str(uuid4()),
                    },
                    "usage": None
                    if repeat == 3
                    else {
                        "input": 100,
                        "cached": 0,
                        "cache_write": 0,
                        "output": 100,
                        "reasoning": 0,
                    },
                }

            with (
                psycopg.connect(
                    make_conninfo(database, user="rail_agent_writer"), autocommit=True
                ) as api,
                psycopg.connect(
                    make_conninfo(database, user="rail_document_reader"),
                    autocommit=True,
                ) as reader,
            ):
                gateway = RealGateway(
                    PostgresLedger(make_conninfo(database, user="rail_agent_writer")),
                    ModelStorage(raw_root, api),
                    load_settings(),
                    profile,
                    workspace_id=workspace,
                    source_id=source,
                    transport=transport,
                    interactive_window=False,
                    budget_limits={
                        "budget_scope": "BL-synthetic",
                        "scope_cap_micro_usd": 50000,
                        "run_cap_micro_usd": 20000,
                    },
                )
                record = {
                    "profile": profile.name,
                    "provider": profile.provider,
                    "model_id": profile.model_id,
                    "model_revision": profile.revision,
                    "reasoning_effort": profile.reasoning_effort,
                    "family": profile.family,
                    "qualified_at": "2026-11-01T00:00:00Z",
                    "outcomes": profile.capabilities,
                }
                gateway.install_qualification(
                    record,
                    {"kind": "agent", "agent_run_id": ctx["agent_run_id"], "step": 1},
                )
                binding = TrialBinding(
                    TrialIdentity("BL-synthetic", "empty", 1, repeat),
                    CorpusPins(digest([]), (), (), {}),
                    digest(empty_state()),
                    profile_digest(profile),
                    "synthetic-exposure",
                )
                records = []
                runtime = make_arm(
                    binding=binding,
                    connection=reader,
                    gateway=gateway,
                    record=records.append,
                )

                async def collect(runtime=runtime, ctx=ctx, message=message):
                    return [
                        e
                        async for e in runtime(
                            workspace,
                            ctx["conversation_id"],
                            message,
                            context=ctx,
                            cancel=asyncio.Event(),
                            deadline=time.monotonic() + 45,
                        )
                    ]

                events = asyncio.run(collect())
                attempt = db.execute(
                    "SELECT id,usage_known FROM ops.model_call WHERE agent_run_id=%s",
                    (ctx["agent_run_id"],),
                ).fetchone()
                assert attempt is not None and attempt[1] == (repeat != 3)
                attempts.append(attempt[0])
                assert events[-1]["data"]["finish_reason"] == (
                    "NO_EVIDENCE" if repeat != 3 else "MODEL_UNAVAILABLE"
                )
                if repeat == 3:
                    assert events[-1]["data"]["spend_micros"] is None
                    assert (
                        gateway.ledger.room_left(workspace, "eval.case", "hosted")[
                            "reserved"
                        ]
                        > 0
                    )
        assert len(set(attempts)) == len(calls) == 3

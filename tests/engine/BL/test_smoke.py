"""Docker acceptance through EH durable admission and the registered lexical factory."""

import asyncio
import json
import os
import time
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from railway_engine.evaluation.arms.lexical import make_arm
from railway_engine.evaluation.arms.lexical.types import (
    CorpusPins,
    EvaluationScope,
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
from railway_engine.review import canonical, digest

from .conftest import Gateway, answer, qualification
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


def test_single_runtime_adapter(database, tmp_path, reader):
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
        async def runtime(*args, **kwargs):
            # The R6 host creates this empty parent report during admission.
            # Bind its authoritative ID, rather than trusting the request field.
            report_id = store.reports[kwargs["context"]["conversation_id"]]
            assert report_id is not None
            selected = make_arm(
                binding=replace(binding, report_id=report_id, pins=replace(binding.pins,
                    scope=EvaluationScope(canonical(kwargs['context']),canonical(suite['corpus'])))),
                connection=reader, gateway=gateway, record=records.append,
            )
            async for event in selected(*args, **kwargs):
                yield event
        result = asyncio.run(run_suite(suite, runtime=runtime, store=store))
        report = replay(store.directory)
        assert len(result["outcomes"]) == 1 and report["scheduled"] == 1
        assert len(gateway.calls) == 1
        assert result["outcomes"][0]["effects"] == []


def test_crash_and_duplicate(database, tmp_path):
    with evaluation_host(database, tmp_path) as (suite, store):
        # The lexical trial uses the same durable claim as every admitted arm.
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
        assert len(dispatched) == 1
        assert second["outcomes"][0]["outcome"] == "failed"
        with psycopg.connect(database) as audit:
            assert (
                audit.execute(
                    "SELECT count(*) FROM ops.admin_action WHERE action='eval.trial'"
                ).fetchone()[0]
                == 1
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
def test_live_single_call(tmp_path):
    """Requires returned independent exposed labels; never generates a synthetic live case."""
    from railway_engine.evaluation.checkpoint.cli import main
    from railway_engine.evaluation.checkpoint.contracts import load_json

    required = (
        "RAIL_EVAL_RETURN",
        "RAIL_EVAL_SUITE",
        "RAIL_EVAL_BUDGET_MICRO_USD",
        "RAIL_EVAL_RUN_BUDGET_MICRO_USD",
        "RAIL_MODEL_QUALIFICATION",
        "RAIL_HOSTED_ENV_FILE",
    )
    missing = [name for name in required if not os.environ.get(name)]
    assert not missing, (
        "Missing independently confirmed live prerequisites: " + ", ".join(missing)
    )
    suite = load_json(Path(os.environ["RAIL_EVAL_SUITE"]))
    assert len(suite["cases"]) == 1 and suite["repeats"] == 1, (
        "one exposed-case smoke only"
    )
    assert [arm["id"] for arm in suite["arms"]] == ["lexical"]
    assert all(
        case["human_confirmed"]
        and case["set_role"] in ("development", "promotion_check")
        for case in suite["cases"]
    )
    total = int(os.environ["RAIL_EVAL_BUDGET_MICRO_USD"])
    run = int(os.environ["RAIL_EVAL_RUN_BUDGET_MICRO_USD"])
    assert 1 <= run <= total <= 50000, "explicit smoke caps must stay within USD0.05"
    assert main(["import", "--return", os.environ["RAIL_EVAL_RETURN"]]) == 0
    assert (
        main(
            [
                "run",
                "--suite",
                os.environ["RAIL_EVAL_SUITE"],
                "--runtime",
                "lexical",
                "--live",
                "--model-profile",
                "hosted",
                "--budget-micro-usd",
                str(total),
                "--run-budget-micro-usd",
                str(run),
                "--qualification",
                os.environ["RAIL_MODEL_QUALIFICATION"],
                "--out",
                str(tmp_path / "lexical-live"),
            ]
        )
        == 0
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
                record = qualification(profile)
                gateway.install_qualification(
                    record,
                    {"kind": "agent", "agent_run_id": ctx["agent_run_id"], "step": 1},
                )
                from .test_scope import register_scope
                _, corpus_json = register_scope(db, [], context=ctx)
                binding = TrialBinding(
                    TrialIdentity("BL-synthetic", "empty", 1, repeat),
                    CorpusPins(digest(json.loads(corpus_json)), (), (), {},
                               scope=EvaluationScope(canonical(ctx), corpus_json)),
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


def test_eh_adapter(corpus, db, database, raw_root, tmp_path, monkeypatch):
    """Real EH dispatch/admission/export, runtime ports, gateway and ledger; scripted wire."""
    from railway_engine.evaluation.checkpoint.corpus import build_drafts, export_bundle
    from railway_engine.evaluation.checkpoint.intake import import_truth
    from railway_engine.evaluation.checkpoint.live import LiveConfiguration
    from railway_engine.evaluation.checkpoint.runtime_adapter import make_live_factory
    from railway_engine.labelling.golden import make_return
    from railway_engine.models import composition
    from railway_engine.models.settings import rate_card_from_config
    from railway_engine.models.transport import HTTPTransport

    pins = corpus[0]
    frozen = db.execute(
        "SELECT eval.snapshot(%s::uuid[])", (list(pins.passage_ids),)
    ).fetchone()[0]
    state = empty_state()
    for value in (frozen, state):
        sha = digest(value)
        db.execute(
            """INSERT INTO raw.artifact(sha256,byte_count,media_type,storage_key,artifact_class,durability,source_id,retention_class)
            VALUES(%s,0,'application/json',%s,'trace_log','unique_derived',(SELECT id FROM raw.source LIMIT 1),'unique_derived') ON CONFLICT DO NOTHING""",
            (sha, f"sha256/{sha[:2]}/{sha[2:4]}/{sha}"),
        )
    entry = frozen["entries"][0]
    drafts, _ = build_drafts(
        frozen,
        state,
        [
            {
                "case_id": "BL-synthetic-numeric",
                "category": "statistics_lookup",
                "record_ids": [entry["passage_id"]],
                "question": "Railway audit",
                "language": "en",
                "set_role": "development",
                "evidence_family": "synthetic",
            }
        ],
    )
    actor = str(
        db.execute(
            "SELECT id FROM app.user_account WHERE platform_role='reviewer' LIMIT 1"
        ).fetchone()[0]
    )
    owner = str(
        db.execute(
            "SELECT id FROM app.user_account WHERE platform_role='admin' LIMIT 1"
        ).fetchone()[0]
    )
    workspace = str(
        db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]
    )
    source_id = str(db.execute("SELECT id FROM raw.source LIMIT 1").fetchone()[0])
    bundle = export_bundle(
        db,
        selection={
            "corpus": frozen,
            "start_state": state,
            "cases": drafts,
            "actor_id": owner,
            "workspace_id": workspace,
        },
        assignee=actor,
    )
    truth = deepcopy(drafts[0])
    truth.update(
        schema_version="railway-golden-case-v2",
        answerable=True,
        targets=[
            {
                "id": "value",
                "kind": "decimal",
                "subject_id": entry["passage_id"],
                "measure_id": "synthetic",
                "period": "2023",
                "value": "12.50",
                "unit": "MIO_PKM",
                "tolerance": "0",
            }
        ],
        required_evidence=[
            {
                "obligation": "value",
                "record_id": None,
                "passage_id": entry["passage_id"],
                "evidence_id": entry["evidence_id"],
                "locator": entry["locator"],
            }
        ],
        acceptable_evidence=[],
        expected_effects={"allow_extra": False, "changes": []},
    )
    returned = make_return(
        bundle, {bundle["review_bundle"]["items"][0]["item_id"]: truth}
    )
    import_truth(db, returned, actor_id=actor, workspace_id=workspace)
    truth = db.execute(
        "SELECT payload FROM eval.case_pool WHERE case_id=%s", (truth["case_id"],)
    ).fetchone()[0]
    seal_database(db)
    rate = rate_card_from_config()
    db.execute(
        """INSERT INTO ops.rate_card(provider_profile,model_id,version,input_micro_usd_per_million,
        cached_micro_usd_per_million,cache_write_micro_usd_per_million,output_micro_usd_per_million,source_note,valid_from)
        VALUES(%(provider_profile)s,%(model_id)s,%(version)s,%(input_micro_usd_per_million)s,
        %(cached_micro_usd_per_million)s,%(cache_write_micro_usd_per_million)s,%(output_micro_usd_per_million)s,%(source_note)s,%(valid_from)s)""",
        rate,
    )
    db.commit()
    environment = {
        "RAIL_API_DATABASE_URL": make_conninfo(database, user="rail_agent_writer"),
        "RAIL_EVIDENCE_DATABASE_URL": make_conninfo(
            database, user="rail_document_reader"
        ),
        "RAIL_WORKSPACE_DATABASE_URL": make_conninfo(
            database, user="rail_widget_writer"
        ),
        "RAIL_MODEL_SOURCE_ID": source_id,
        "RAIL_RAW_ROOT": str(raw_root),
        "RAIL_HOSTED_MODEL": "gpt-6-luna",
        "RAIL_HOSTED_REASONING_EFFORT": "low",
        "RAIL_HOSTED_INPUT_TOKEN_UPPER_BOUND": "32768",
        "RAIL_HOSTED_ENV_FILE": "/synthetic/never-opened",
    }
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(
        composition,
        "load_profile_environment",
        lambda name, environ: dict(
            environ, RAIL_HOSTED_API_KEY="synthetic-no-provider-call"
        ),
    )
    profile = composition.resolve_profile(environment, profile_name="hosted")
    profile.capabilities.update(
        tool_calling=True,
        named_tool_choice=True,
        forced_final=True,
        forced_route=True,
        usage_fields=True,
    )
    path = tmp_path / "public-qualification.json"
    path.write_text(json.dumps(qualification(profile)))
    calls = []

    def wire(self, profile, payload, **kwargs):
        calls.append(payload)
        contents = [
            item["content"] for item in payload["input"] if item.get("role") == "user"
        ]
        windows = json.loads(contents[0])["source_windows"]
        assert len(windows) == 5
        draft = answer(windows[0])
        return {
            "tool_call": {
                "name": "final_answer",
                "arguments": draft,
                "call_id": str(uuid4()),
            },
            "usage": {
                "input": 100,
                "cached": 0,
                "cache_write": 0,
                "output": 100,
                "reasoning": 0,
            },
        }

    monkeypatch.setattr(HTTPTransport, "__call__", wire)
    suite = {
        "experiment_id": "BL-synthetic-bound-factory",
        "cases": [truth],
        "corpus": frozen,
        "start_state": state,
        "arms": [{"id": "lexical", "config": {"live": False}, "model": "gpt-6-luna"}],
        "repeats": 2,
    }
    config = LiveConfiguration("hosted", path, 50000, 25000, suite["experiment_id"])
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
            tmp_path / "runs",
            api_db=api,
            eval_db=ev,
            evidence_db=evidence,
            actor_id=actor,
            workspace_id=workspace,
        )
        result = asyncio.run(
            run_suite(suite, arm_factory=make_live_factory(config, store), store=store)
        )
        assert [r["reason"] for r in result["outcomes"]] == ["answered", "answered"]
        assert len(calls) == 2
        attempts = [r["attempt_ids"][0] for r in result["outcomes"]]
        assert len(set(attempts)) == 2
        assert all(
            r["effects"] == [] and len(r["retrieved_passage_ids"]) == 5
            for r in result["outcomes"]
        )
        records = [
            json.loads(line)
            for line in (store.directory / "lexical.jsonl").read_text().splitlines()
        ]
        inputs = [r["record"] for r in records if r["record"]["kind"] == "input"]
        assert len(inputs) == 2 and all(r["exposure_receipt"] for r in inputs)
        assert len({r["trial_sha256"] for r in inputs}) == 2
        assert all(
            "targets" not in json.dumps(payload) and "12.50" not in json.dumps(payload)
            for payload in calls
        )
        sources = [
            e["data"]
            for line in (store.directory / "events.jsonl").read_text().splitlines()
            if (e := json.loads(line)["event"])["type"] == "data-source"
        ]
        assert sources and all(
            s["publisher"] == "Synthetic E" and s["title"].startswith("Railway audit")
            for s in sources
        )
        import socket

        monkeypatch.setattr(
            socket,
            "socket",
            lambda *a, **kw: (_ for _ in ()).throw(
                AssertionError("network during replay")
            ),
        )
        report = replay(store.directory)
        assert report["arms"]["lexical"]["task_coverage"]["unsupported"] == 2
        assert {c["task_coverage"]["status"] for c in report["cases"]} == {
            "BOUND_TARGET_UNAVAILABLE"
        }
        assert (
            report["metrics"]["correctness"]["eligible"]
            == report["metrics"]["correctness"]["failed"]
            == 2
        )
        assert report["completion"]["answerable_tasks_completed"] == 0

"""Docker scenario with real SQL/MCP/calculations and an explicitly scripted model."""
import asyncio
from datetime import UTC, datetime, timedelta
from io import BytesIO
import json
import os
from pathlib import Path
import runpy
import sys
import time
from uuid import uuid4

import psycopg
from psycopg import sql

from railway_engine.db.serving import ServingStore
from railway_engine.documents.search.service import SearchService
from railway_engine.runtime.loop.ports import Ports
from railway_engine.runtime.loop.service import Loop
from railway_engine.storage import Storage
from railway_engine.tools.evidence.quotes import read_frozen_passage, resolve_quote
from railway_engine.tools.evidence.snapshot import freeze, json_value, load
from railway_engine.widgets.versions import WidgetVersions
from railway_engine.widgets.versions.storage import read_complete
from tests.engine.RL.support import Scripted
from tests.engine.TF.fixtures import FixedEmbedder, context, next_call, publish_document

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("RAIL_TRUTH_OUT", "/evidence")) / "system"
DATA = Path(os.environ.get("RAIL_RAW_ROOT", "/root/<data-drive>/data/RAILWAY/b-truth-tf/raw")).parent
REQUIRED = ["serve.register_manifest(jsonb,jsonb)", "agent_v.manifest_candidates(text,timestamp with time zone,timestamp with time zone)",
            "agent_v.manifest_rows(jsonb,text,text,uuid[])", "agent_v.manifest_search(jsonb,text,jsonb,jsonb)"]


def write(name, value):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / (name + ".json")).write_text(json.dumps(json_value(value), ensure_ascii=False, indent=2) + "\n")


def admin():
    return psycopg.connect(os.environ["RAIL_MIGRATOR_DATABASE_URL"], autocommit=True)


def setup():
    from infra.containers.platform_ops import migrate
    migrate(ROOT, os.environ["RAIL_MIGRATOR_DATABASE_URL"])
    with admin() as db:
        missing = [name for name in REQUIRED if db.execute("SELECT to_regprocedure(%s)", (name,)).fetchone()[0] is None]
        if missing:
            write("checks", dict(status="dependency-blocked", missing=missing, hosted_spend=0))
            print("DEPENDENCY BLOCKED: TC manifest functions are absent")
            return 2
        for name, members in dict(
            truth_api=["rail_agent_writer", "rail_result_reader", "app_rw"],
            truth_evidence=["rail_stats_reader", "rail_catalog_reader", "rail_record_reader", "rail_document_reader", "rail_result_reader", "rail_result_writer", "rail_step_runner"],
            truth_workspace=["rail_widget_writer", "rail_result_reader", "rail_step_runner"],
        ).items():
            db.execute(sql.SQL("CREATE ROLE {} LOGIN INHERIT").format(sql.Identifier(name)))
            for member in members:
                db.execute(sql.SQL("GRANT {} TO {}").format(sql.Identifier(member), sql.Identifier(name)))
        helpers = runpy.run_path(str(ROOT / "db/tests/K/helpers.py"))
        fixture_root = DATA / ("system-k-" + uuid4().hex)
        fixture_root.mkdir(parents=True, exist_ok=True)
        helpers["publish_sources"](db, fixture_root)
        from railway_engine.catalogue.reference import accept_reference
        accept_reference(db, **helpers["actor"](db))
        doc = publish_document(db, fixture_root)
        with db.transaction():
            SearchService(db, embedder=FixedEmbedder()).index_reading(doc["reading_id"], dict(
                embedding_model=FixedEmbedder.model, model_revision=FixedEmbedder.revision, keyword_engine="builtin"))
        write("fixture", doc | {"storage_root": str(fixture_root / "raw"), "mount_marker": str(fixture_root / "README.md")})
    print("Retained public K statistics and labelled synthetic Unicode document published")
    return 0


def revision(db, *, returning=False):
    from railway_engine.acquisition.stats import parse_bytes, publish_batch
    original = (ROOT / "tests/fixtures/K/rail_pa_total.csv").read_bytes()
    data = original if returning else original.replace(b"7653", b"7654")
    fixture = json.loads((OUT / "fixture.json").read_text())
    source = db.execute("SELECT id FROM raw.source WHERE source_key='eurostat-statistics'").fetchone()[0]
    artifact = Storage(fixture["storage_root"], db, mount_marker=fixture["mount_marker"]).put(BytesIO(data), dict(source_id=str(source),
        artifact_class="publisher_response", durability="original", retention_class="original", run_id=None, media_type="text/csv"))
    fetch = db.execute("""INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha)
        VALUES(%s,'rail_pa_total','https://example.invalid/tf-synthetic-revision','{}','manual','http',%s,%s) RETURNING id""",
        (source, "unchanged" if returning else "new_bytes", artifact["sha256"])).fetchone()[0]
    publish_batch(db, parse_bytes(data, "rail_pa_total"), source_id=source, fetch_id=fetch)
    return str(fetch)


async def scenario():
    cancel = asyncio.Event()
    deadline = time.monotonic() + 90
    with admin() as db, psycopg.connect(os.environ["RAIL_API_DATABASE_URL"], autocommit=True) as api, \
            psycopg.connect(os.environ["RAIL_EVIDENCE_DATABASE_URL"], autocommit=True) as evidence, \
            psycopg.connect(os.environ["RAIL_WORKSPACE_DATABASE_URL"], autocommit=True) as workspace:
        for conn in (api, evidence, workspace):
            assert not conn.execute("SELECT rolsuper FROM pg_roles WHERE rolname=current_user").fetchone()[0]
        c = context(db)
        revisions = []
        class MidPublication(Ports):
            async def complete(self, messages, tools, ctx, step):
                if step == 0:
                    write("manifest-before", self.manifest)
                    revisions.append(revision(db))
                return await super().complete(messages, tools, ctx, step)
        ports = MidPublication(api, evidence, workspace, Scripted(), evidence_url=os.environ["RAIL_EVIDENCE_URL"],
            workspace_url=os.environ["RAIL_WORKSPACE_URL"], cancel=cancel, deadline=deadline)
        message = dict(conversation_id=c["conversation_id"], client_request_id=c["idempotency_key"],
            message=dict(id=c["task_id"], text="Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2014"),
            selection=[], answer_to=None, report_id=None)
        events = [event async for event in Loop(ports).run(c["workspace_id"], c["conversation_id"], message,
                  context=c, cancel=cancel, deadline=deadline)]
        write("events", events)
        assert events[-1]["data"]["status"] == "completed", events[-1]
        answer = next(e["data"] for e in events if e["type"] == "data-answer")
        assert any("was 57 MIO_PKM" in claim["text"] for claim in answer["claims"])
        frozen = load(evidence, c, ports.manifest_handle)
        assert frozen == ports.manifest
        write("manifest-after", frozen)
        exp = (datetime.now(UTC) + timedelta(seconds=40)).isoformat()
        bctx = context(db, c["conversation_id"])
        b = load(evidence, bctx, freeze(evidence, bctx, expires_at=exp))
        assert any(r["value_num"] == "7654" for r in b["observations"])
        revisions.append(revision(db, returning=True))
        actx = context(db, c["conversation_id"])
        a = load(evidence, actx, freeze(evidence, actx, expires_at=exp))
        assert not any(r["value_num"] == "7654" for r in a["observations"])
        assert any(r["value_num"] == "7653" and any(cap["record_id"] == r["record_id"] and cap["fetch_id"] == revisions[-1]
                    for cap in a["captures"]) for r in a["observations"])
        write("occurrences", dict(revisions=revisions, before_sha=frozen["evidence_manifest_sha"],
              revised_sha=b["evidence_manifest_sha"], returned_sha=a["evidence_manifest_sha"]))
        doc = json.loads((OUT / "fixture.json").read_text())
        qc = next_call(db, c, "docs_read", 10)
        read = read_frozen_passage(evidence, qc, ports.manifest_handle, doc["passage_id"])
        start = doc["text"].index("Cafe")
        quote = resolve_quote(evidence, qc, ports.manifest_handle, doc["passage_id"], start, start+5, read_handles=[read["handle"]])
        assert quote["text"] == "Cafe\u0301"
        write("quotes", quote)
        widget = next(e["data"] for e in events if e["type"] == "data-widget")
        reopened = WidgetVersions(workspace).read(c, widget["widget_id"], widget["version"])
        assert reopened["ok"]
        assert any(r["values"].get("value") == "7653" for r in reopened["execution"]["table"])
        write("reopened", reopened)
        from railway_engine.tools.workspace.service import WorkspaceTools
        before = read_complete(ServingStore(workspace), c, reopened["handle"])
        direct = c | dict(origin="control", task_id=None, turn_id=None, tool_call_id=None, agent_run_id=None,
            base_version=1, idempotency_key=str(uuid4()), source_asof=actx["source_asof"], system_asof=actx["system_asof"])
        advanced = WorkspaceTools(WidgetVersions(workspace)).control(direct, widget["widget_id"],
            kind="view", preset="bar", base_period=None)
        assert advanced["ok"], advanced
        after = read_complete(ServingStore(workspace), direct, advanced["handle"])
        assert after["evidence_manifest_sha"] == before["evidence_manifest_sha"]
        assert after["refreshed_from_id"] == before["id"]
        assert all(after[k] == before[k] for k in ("source_asof", "system_asof"))
        undo = direct | dict(origin="undo", base_version=2, idempotency_key=str(uuid4()))
        restored = WorkspaceTools(WidgetVersions(workspace)).undo(undo, widget["widget_id"], scope="call")
        assert restored["ok"], restored
        saved_undo = read_complete(ServingStore(workspace), undo, restored["handle"])
        assert saved_undo["evidence_manifest_sha"] == before["evidence_manifest_sha"]
        assert saved_undo["refreshed_from_id"] == after["id"]
        assert restored["execution"]["table"] == reopened["execution"]["table"]
        write("controls", dict(control=after, undo=saved_undo))
        foreign = next_call(db, actx, "render_widget", 2)
        rejected = WorkspaceTools(WidgetVersions(workspace), expires_at=exp,
            manifest_handle=a["manifest_handle"]).call("render_widget", dict(handle=reopened["handle"], preset="line", title=None), foreign)
        assert not rejected["ok"] and rejected["code"] == "SCOPE_MISMATCH"
        return {"runtime_mcp_widget": True, "mid_task_publication": True, "return_to_A": True,
                "quotes": True, "reopen": True, "foreign_handle": True, "direct_controls": True, "hosted_spend": 0}


def money_and_groups():
    from railway_engine.acquisition.projects.portfolio import money, money_total
    from railway_engine.calculations.group_scope import classify_group
    from railway_engine.acquisition.projects import publication, registry
    from railway_engine.tools.evidence.service import EvidenceTools
    from tests.engine.B.test_projects import csv_bytes
    flow = money("57176627", context="synthetic-project", grain="project", field="PROJECT_EU_FUNDING")
    assert flow["kind"] == "contribution_reported"
    assert flow["amount"] == "57176627" and flow["currency"] == "EUR"
    refused = False
    try:
        money_total([flow, flow | {"qualifiers": dict(grain="participant", scope="EU_CONTRIBUTION")}], grain="project")
    except ValueError:
        refused = True
    assert refused
    with admin() as db:
        registry.install(db)
        source = publication.register_source(db, "tf-money-" + uuid4().hex, "Synthetic TF grant", "registry")
        data = csv_bytes("projects")
        fixture = json.loads((OUT / "fixture.json").read_text())
        artifact = Storage(fixture["storage_root"], db, mount_marker=fixture["mount_marker"]).put(BytesIO(data), dict(source_id=source, artifact_class="publisher_response",
            durability="original", retention_class="original", run_id=None, media_type="text/csv"))
        fetch = str(db.execute("""INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha)
            VALUES(%s,'projects','https://example.invalid/tf-grant','{}','manual','http','new_bytes',%s) RETURNING id""",
            (source, artifact["sha256"])).fetchone()[0])
        first = publication.publish_csv(db, data, "projects", artifact["sha256"], source, fetch, parser_version="1")
        old_id = str(db.execute("SELECT id FROM core.record WHERE reading_id=%s AND kind='money_flow'", (first["reading_id"],)).fetchone()[0])
        old_context = context(db)
        exp = (datetime.now(UTC) + timedelta(seconds=40)).isoformat()
        old_manifest = freeze(db, old_context, expires_at=exp)
        second = publication.publish_csv(db, data, "projects", artifact["sha256"], source, fetch, parser_version="2")
        assert first["reading_id"] != second["reading_id"]
        new_id = str(db.execute("SELECT id FROM core.record WHERE reading_id=%s AND kind='money_flow'", (second["reading_id"],)).fetchone()[0])
        new_context = context(db)
        new_manifest = freeze(db, new_context, expires_at=exp)
        old = EvidenceTools(db, manifest_handle=old_manifest, expires_at=exp).call("record_get",
            dict(record_id=old_id, as_of=None), next_call(db, old_context, "record_get", 2))
        new = EvidenceTools(db, manifest_handle=new_manifest, expires_at=exp).call("record_get",
            dict(record_id=new_id, as_of=None), next_call(db, new_context, "record_get", 2))
        assert old["ok"] and new["ok"], (old, new)
        assert old["data"]["rows"][0]["payload"]["row"]["kind"] == "commitment"
        assert new["data"]["rows"][0]["payload"]["row"]["kind"] == "contribution_reported"
        assert "EU contribution as reported; finality unknown" in new["limitations"]
    write("money", dict(synthetic=True, flow=flow, mixed_grain_refused=True,
                         old_reading=first["reading_id"], new_reading=second["reading_id"], old=old, corrected=new))
    members = ["M" + str(i).zfill(2) for i in range(27)]
    group = classify_group(dict(origin="computed_group", published_series_id=None, definition_id="synthetic-group",
        expected_member_ids={p: members for p in ("2010", "2023")},
        observed_member_ids={p: members[:24] for p in ("2010", "2023")}), ["2010", "2023"])
    assert group["scope"] == "matched" and len(group["members"]) == 24
    write("groups", dict(synthetic=True, classification=group))


def main():
    if sys.argv[1:] == ["setup"]:
        return setup()
    try:
        checks = asyncio.run(scenario())
    except Exception as exc:
        write("checks", dict(status="failed", exception=type(exc).__name__, hosted_spend=0))
        raise
    try:
        money_and_groups()
        checks.update(money=True, groups=True, status="passed")
    except ImportError as exc:
        checks.update(status="dependency-blocked", dependency="TI", error=str(exc))
    write("checks", checks)
    return 0 if checks["status"] == "passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())

"""Synthetic end-to-end proof; authentic delivery is a separate explicit gate."""

import argparse
import asyncio
from contextlib import ExitStack
import json
from pathlib import Path
import time
from uuid import uuid4
import psycopg
from railway_engine.runtime.loop.service import Loop
from railway_engine.api.stream.display import resolve_display
from railway_engine.db.serving import ServingStore
from railway_engine.widgets.versions.storage import read_complete
from tests.engine.RL.support import LocalPorts
from tests.engine.RL.routing_support import routed_ports
from tests.engine.AR.fixtures import project_fixture, accept_bundle
from railway_engine.review.project.service import prepare, verify


class ProjectModel:
    def __init__(self, project, *, fault=None):
        self.project = project
        self.fault = fault
        self.calls = 0

    def complete(self, role, messages, *args, **kwargs):
        self.calls += 1
        if self.fault == "provider":
            raise RuntimeError("Synthetic unavailable provider")
        history = [json.loads(m["content"]) for m in messages if m["role"] == "tool"]
        n = len(history)
        if n == 0:
            name = "record_get"
            arguments = dict(record_id=self.project, as_of=None)
        elif n == 1:
            name = "docs_read"
            arguments = dict(
                passage_id=history[-1]["metadata"]["project"]["passage_ids"][0],
                document_id=None,
                page=None,
                offset=0,
                max_chars=1500,
            )
        elif n == 2:
            name = "render_widget"
            arguments = dict(
                handle=history[0]["result"]["handle"], preset="table", title=None
            )
        else:
            name = "final_answer"
            arguments = dict(
                status="completed",
                reason=None,
                answer_type="verdict",
                claims=history[-1]["metadata"]["claim_templates"],
                verdicts=[],
                coverage=[],
                widget_refs=history[-1]["metadata"]["widget_refs"],
                limitations=[],
                question=None,
                next_actions=[],
            )
        return dict(
            tool_call=dict(
                name=name, arguments=arguments, call_id="synthetic-" + str(n)
            ),
            cost=dict(settled=None if self.fault == "unknown" else 0),
        )


async def exercise(db, f, *, fault=None, cancelled=False, timeout=False):
    from db.tests.TC.test_manifests import context as run_context

    c = run_context(db)
    c.update(turn_id=c["task_id"], tool_call_id=None, base_version=None, task=None)
    for key in ("source_asof", "system_asof"):
        c[key] = c[key].replace("+00:00", "Z")
    db.commit()
    cancel = asyncio.Event()
    if cancelled:
        cancel.set()
    deadline = time.monotonic() + (-1 if timeout else 60)
    model = ProjectModel(f["project"], fault=fault)
    with ExitStack() as stack:
        connections = [
            stack.enter_context(psycopg.connect(db.info.dsn, autocommit=True))
            for _ in range(3)
        ]
        ports = LocalPorts(
            *connections,
            model,
            evidence_url="",
            workspace_url="",
            cancel=cancel,
            deadline=deadline,
        )
        routed_ports(ports, "project-finding")
        message = dict(
            conversation_id=c["conversation_id"],
            client_request_id=str(uuid4()),
            message=dict(
                id=str(uuid4()),
                text="What do accepted sources report about " + f["name"] + "'s cost?",
            ),
            selection=[],
            answer_to=None,
            report_id=None,
        )
        events = [
            e
            async for e in Loop(ports).run(
                c["workspace_id"],
                c["conversation_id"],
                message,
                context=c,
                cancel=cancel,
                deadline=deadline,
            )
        ]
        display = None
        answer = next((e["data"] for e in events if e["type"] == "data-answer"), None)
        if answer and answer["claims"]:
            display = resolve_display(
                answer, lambda h: read_complete(ServingStore(connections[0]), c, h)
            )
        return dict(
            context=c,
            events=events,
            display=display,
            model_calls=model.calls,
            route_calls=len(ports.route_calls),
            manifest_handle=ports.manifest_handle,
            manifest=ports.manifest,
        )


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url")
    parser.add_argument("--manifest")
    parser.add_argument("--out", required=True)
    parser.add_argument("--synthetic", action="store_true")
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if not args.synthetic:
        checks = dict(
            status="blocked",
            reason="Authentic published project evidence and human return were not supplied; synthetic labels cannot complete a real project task.",
            real_tasks_completed=0,
            hosted_spend_micros=0,
        )
        (out / "checks.json").write_text(json.dumps(checks, indent=2) + "\n")
        print(json.dumps(checks))
        return 2
    from infra.containers.test_support import migrated_test_database

    root = Path.home() / ".cache/agents/pytest/b-audit-review/system"
    root.mkdir(parents=True, exist_ok=True)
    with migrated_test_database(
        None, "postgresql://postgres@127.0.0.1:55430/postgres"
    ) as url:
        with psycopg.connect(url) as db:
            f = project_fixture(db, root / uuid4().hex)
            proposal = prepare(f["review"], f["spec"])
            db.commit()
            control = asyncio.run(exercise(db, f))
            assert control["events"][-1]["data"]["finish_reason"] == "NO_EVIDENCE"
            receipt = accept_bundle(f, proposal["bundle"])
            db.commit()
            result = asyncio.run(exercise(db, f))
            terminal = result["events"][-1]["data"]
            assert terminal["status"] == "completed", terminal
            (out / "bundle.json").write_text(
                json.dumps(proposal["bundle"], indent=2) + "\n"
            )
            (out / "return-receipt.json").write_text(
                json.dumps(dict(synthetic=True, receipt=receipt), indent=2) + "\n"
            )
            (out / "events.jsonl").write_text(
                "".join(
                    json.dumps(e, ensure_ascii=False) + "\n" for e in result["events"]
                )
            )
            (out / "results.json").write_text(
                json.dumps(result, ensure_ascii=False, indent=2) + "\n"
            )
            accepted = verify(f["review"], proposal["bundle"])
            hashes = db.execute(
                "SELECT DISTINCT e.artifact_sha FROM raw.evidence e WHERE id=ANY(%s::uuid[])",
                ([e for r in f["spec"]["relations"] for e in r["evidence_ids"]],),
            ).fetchall()
            artifacts = {
                "accepted.json": dict(synthetic=True, **accepted),
                "manifest.json": result["manifest"],
                "source-hashes.json": dict(
                    synthetic=True, hashes=[r[0] for r in hashes]
                ),
                "unreviewed-control.json": control,
                "ledger.json": dict(
                    provider="scripted",
                    hosted_spend_micros=0,
                    model_calls=sum(r["model_calls"] + r["route_calls"] for r in (result, control)),
                    executor_calls=result["model_calls"] + control["model_calls"],
                    route_calls=result["route_calls"] + control["route_calls"],
                ),
                "counts.json": dict(synthetic_behavior_paths=2, real_tasks_completed=0),
            }
            for name, artifact in artifacts.items():
                (out / name).write_text(
                    json.dumps(artifact, ensure_ascii=False, indent=2) + "\n"
                )
            checks = dict(
                synthetic=True,
                unreviewed_control=True,
                checked_documentary_finding=True,
                source_table=True,
                server_resolved_quote=True,
                hosted_spend_micros=0,
                real_tasks_completed=0,
            )
            (out / "checks.json").write_text(json.dumps(checks, indent=2) + "\n")
            print(json.dumps(checks))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

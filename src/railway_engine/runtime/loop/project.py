"""Bounded documentary project turn over reviewed evidence, with no totals."""

import asyncio
from copy import deepcopy
import json
import logging
import time
from pathlib import Path
import psycopg
from jsonschema import ValidationError
from railway_engine.calculations.contracts import validator
from railway_engine.runtime.prompts import load_prompt
from railway_engine.runtime.routing.project_checks import (
    project_request,
    validate_project_answer,
    money_template,
    NOTE,
)
from .ports import TurnFailure


def incomplete(message):
    return dict(
        status="partial",
        reason=None,
        answer_type="verdict",
        claims=[],
        verdicts=[],
        coverage=[],
        widget_refs=[],
        limitations=[message],
        question=None,
        next_actions=[],
    )


async def run_project(ports, user_message, *, context, cancel, deadline):
    start = time.monotonic()
    seq = 0
    widgets = []
    reads = []
    cost = 0
    known = True
    status, reason = "failed", "CHECK_FAILED"

    def event(kind, data, part):
        nonlocal seq
        seq += 1
        e = dict(seq=seq, part_id=part, type=kind, data=data)
        validator("schema/stream.schema.json").validate(e)
        return e

    run = context["agent_run_id"]
    ctx = dict(context, task="verdict")
    try:
        ports.check()
        try:
            name, question_kind = project_request(user_message["message"]["text"])
        except ValueError as exc:
            raise TurnFailure("NARROW_PROJECT", str(exc)) from None
        candidates = await ports.project_candidates(ctx, name)
        ids = list(dict.fromkeys(c["project_id"] for c in candidates))
        if len(ids) != 1:
            raise TurnFailure(
                "NO_EVIDENCE" if not ids else "NARROW_PROJECT",
                "No unique published project matches that exact name. Ask about one stored project name.",
            )
        project_id = ids[0]
        ctx = await ports.record(ctx, 1, "snapshot", dict(project_id=project_id))
        await ports.freeze_project(ctx, project_id)
        yield event(
            "data-progress",
            dict(
                operation_id=run,
                tool_call_id=None,
                slot_id=None,
                stage="evidence",
                status="running",
                label="Reading accepted project sources",
                elapsed_ms=0,
                completed=None,
                total=None,
                placement=None,
            ),
            "op:" + run,
        )
        from .service import definitions

        names = ("record_get", "docs_read", "render_widget", "final_answer")
        tools = definitions(names)
        descriptions = dict(
            record_get="Read the selected project record once; use the host supplied project ID and as_of null.",
            docs_read="Read an eligible passage by ID before quoting its exact claim span.",
            render_widget="Show the selected project source handle as a table, title null.",
            final_answer="Copy only the supplied quote or individual money templates. Verdicts, coverage, limitations and actions must be empty. Use checked widget refs.",
        )
        for t in tools:
            t["description"] = descriptions[t["name"]]
        messages = [
            dict(
                role="system",
                content=load_prompt(
                    Path(__file__).resolve().parents[4] / "config/prompts/project.md"
                ),
            ),
            dict(role="user", content=user_message["message"]["text"]),
            dict(role="system", content="Trusted selected project_id: " + project_id),
        ]
        detail_handle = None
        detail = None
        seen = set()
        templates = []
        for step in range(12):
            ports.check(6)
            try:
                reply = await ports.complete(messages, tools, ctx, step)
            except TurnFailure:
                known = False
                raise
            charge = reply.get("cost", {}).get("settled")
            known &= charge is not None
            if charge is None:
                raise TurnFailure(
                    "USAGE_UNKNOWN",
                    "Provider usage is unknown; the reservation is retained.",
                )
            cost += charge
            call = reply.get("tool_call")
            if not call or call["name"] not in names:
                raise TurnFailure(
                    "INVALID_MODEL_OUTPUT", "A permitted typed call is required."
                )
            name, args = call["name"], call["arguments"]
            validator("tools/" + name + ".model.schema.json").validate(args)
            signature = json.dumps([name, args], sort_keys=True)
            if signature in seen:
                raise TurnFailure(
                    "NO_PROGRESS", "Repeated tool call stopped exploration."
                )
            seen.add(signature)
            if name == "final_answer":
                if not widgets or args["widget_refs"] != widgets:
                    raise ValueError("The source table must be shown first")
                for claim in args["claims"]:
                    for ref in claim["quote_refs"]:
                        await ports.project_quote(ctx, ref, reads)
                checked = await asyncio.to_thread(
                    validate_project_answer,
                    args,
                    lambda h: ports.result(ctx, h),
                    manifest_handle=ports.manifest_handle,
                    project_id=project_id,
                    read_handles=reads,
                )
                if question_kind == "categorical":
                    checked["status"] = "partial"
                ports.check()
                yield event("data-answer", checked, "a:" + run)
                status = checked["status"]
                reason = (
                    "documentary_finding"
                    if question_kind == "documentary"
                    else "INSUFFICIENT_EVIDENCE"
                )
                break
            if name == "record_get" and (
                detail_handle
                or args["record_id"] != project_id
                or args["as_of"] is not None
            ):
                raise ValueError("Only the selected project expansion is available")
            if name == "docs_read" and (
                not detail or args["passage_id"] not in detail["passage_ids"]
            ):
                raise ValueError("Passage is outside accepted links")
            if name == "render_widget" and (
                not detail_handle
                or args != dict(handle=detail_handle, preset="table", title=None)
            ):
                raise ValueError("Only the selected project source table is available")
            ctx = await ports.record(ctx, step + 2, name, args)
            payload, meta = await ports.tool(name, args, ctx)
            if not payload["ok"]:
                raise TurnFailure(payload["code"], payload["message"])
            if name in ("record_get", "docs_read"):
                reads.append(payload["handle"])
            if name == "record_get":
                detail_handle = payload["handle"]
                stored = await asyncio.to_thread(ports.result, ctx, detail_handle)
                detail = stored["render_tables"]["project_detail"]
                for source in detail["sources"]:
                    yield event("data-source", source, "ev:" + source["evidence_id"])
                yield event(
                    "data-coverage",
                    dict(scope_key="project-cost", gaps=[]),
                    "cov:" + run,
                )
                if detail["blocked_links"]:
                    await ports.request_project_reviews(
                        ctx, [x["assertion_id"] for x in detail["blocked_links"]]
                    )
                for row in stored["data"]:
                    d = next(
                        d for d in detail["rows"] if d["record"]["id"] == row["row_id"]
                    )
                    row = row | {"detail": d}
                    if d["payload"]["table"] == "fact.money_flow":
                        templates.append(
                            dict(
                                id="amount-" + row["row_id"],
                                text=money_template(row),
                                relation="observed",
                                evidence_ids=row["evidence_ids"],
                                value_refs=[
                                    dict(
                                        ref="v1",
                                        handle=detail_handle,
                                        row_id=row["row_id"],
                                        column="amount",
                                    )
                                ],
                                quote_refs=[],
                                corroborated_by=[],
                                independence=None,
                            )
                        )
                if not detail["passage_ids"]:
                    raise TurnFailure(
                        "NO_EVIDENCE",
                        "No accepted documentary cost finding is held. Review links and ask again; reported grants alone cannot answer this question.",
                    )
                meta = meta | {
                    "project": dict(
                        passage_ids=detail["passage_ids"],
                        blocked_link_ids=[
                            x["assertion_id"] for x in detail["blocked_links"]
                        ],
                        claim_templates=templates,
                    )
                }
            if name == "docs_read":
                w = payload["data"]
                for d in detail["rows"]:
                    cl = d["payload"]["row"]
                    if (
                        d["payload"]["table"] != "fact.claim"
                        or cl["passage_id"] != w["passage_id"]
                    ):
                        continue
                    offset = w["text"].find(cl["quote_exact"])
                    if offset < 0:
                        continue
                    templates.append(
                        dict(
                            id="quote-" + d["record"]["id"],
                            text="{q1}",
                            relation="quoted",
                            evidence_ids=[w["evidence_id"]],
                            value_refs=[],
                            quote_refs=[
                                dict(
                                    ref="q1",
                                    passage_id=w["passage_id"],
                                    start=w["start"] + offset,
                                    end=w["start"] + offset + len(cl["quote_exact"]),
                                )
                            ],
                            corroborated_by=[],
                            independence=None,
                        )
                    )
                meta = meta | {"claim_templates": templates}
            if name == "render_widget":
                ref = dict(
                    widget_id=payload["data"]["widget_id"],
                    version=payload["data"]["version"],
                )
                full = await ports.widget(ctx, **ref)
                packet = full["presentation"]
                spec = deepcopy(full["spec"])
                spec["view"] = packet["view"]
                widgets.append(ref)
                ports.check()
                yield event(
                    "data-widget",
                    dict(
                        **ref,
                        slot_id=None,
                        state="ready",
                        spec=spec,
                        render_tables=packet["render_tables"],
                        cells=packet["cells"],
                        layout_hints=dict(
                            min_cols=4,
                            min_rows=3,
                            pref_cols=8,
                            pref_rows=5,
                            aspect=None,
                            compact_preset=None,
                            compact_below_cols=None,
                        ),
                        placement=dict(mode="append", anchor_widget_id=None),
                        diagnostics=full["execution"]["diagnostics"],
                    ),
                    "w:" + ref["widget_id"],
                )
                meta = meta | {"widget_refs": widgets, "claim_templates": templates}
            assistant = dict(
                role="assistant",
                content=None,
                tool_calls=[
                    dict(
                        id=call["call_id"],
                        type="function",
                        function=dict(name=name, arguments=json.dumps(args)),
                    )
                ],
            )
            if reply.get("provider_items"):
                assistant["provider_items"] = reply["provider_items"]
            messages.extend(
                [
                    assistant,
                    dict(
                        role="tool",
                        tool_call_id=call["call_id"],
                        content=json.dumps({"result": payload, "metadata": meta}),
                    ),
                ]
            )
        else:
            raise TurnFailure(
                "BUDGET_REACHED", "Project exploration reached its call bound."
            )
    except (
        TurnFailure,
        TimeoutError,
        ValueError,
        KeyError,
        ValidationError,
        psycopg.Error,
    ) as exc:
        logging.getLogger(__name__).debug("Project turn stopped", exc_info=True)
        reason = (
            exc.code
            if isinstance(exc, TurnFailure)
            else "CANCELLED"
            if cancel.is_set()
            else "TIMEOUT"
            if isinstance(exc, TimeoutError)
            else "CHECK_FAILED"
        )
        status = (
            "cancelled"
            if reason == "CANCELLED"
            else "failed"
            if reason in ("MODEL_UNAVAILABLE", "USAGE_UNKNOWN", "TOOL_UNAVAILABLE")
            else "partial"
        )
        if status == "partial":
            answer = incomplete(
                str(exc)
                if isinstance(exc, TurnFailure)
                else "The proposed finding failed the implemented checks. " + NOTE
            )
            answer["widget_refs"] = widgets
            yield event("data-answer", answer, "a:" + run)
    yield event(
        "data-run",
        dict(
            status=status,
            finish_reason=reason,
            widget_ids=[r["widget_id"] for r in widgets],
            latency_ms=int((time.monotonic() - start) * 1000),
            first_widget_ms=None,
            spend_micros=cost if known else None,
            budget="settled" if known else "reserved",
        ),
        "r:" + run,
    )

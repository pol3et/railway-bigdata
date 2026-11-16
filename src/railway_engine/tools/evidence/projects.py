"""Project detail contains only values reachable through frozen human decisions."""

from psycopg.types.json import Jsonb
from railway_engine.calculations import CalculationError
from .snapshot import load


def project_detail(db, context, manifest_handle, project_id):
    from .service import record_detail

    manifest = load(db, context, manifest_handle)
    reps = manifest["representations"]
    if reps.get("project_roots") != [project_id]:
        raise CalculationError("SCOPE_MISMATCH", "Project is outside the frozen task.")
    sha = manifest["evidence_manifest_sha"]
    links = db.execute(
        "SELECT agent_v.project_links(%s,%s,%s::uuid[])",
        (Jsonb(context), sha, reps["project_links"]),
    ).fetchone()[0]
    records = db.execute(
        "SELECT agent_v.manifest_rows(%s,%s,'records',%s::uuid[])",
        (Jsonb(context), sha, reps["records"]),
    ).fetchone()[0]
    evidence = db.execute(
        "SELECT agent_v.manifest_rows(%s,%s,'evidence',%s::uuid[])",
        (Jsonb(context), sha, reps["evidence"]),
    ).fetchone()[0]
    sources = db.execute(
        "SELECT agent_v.project_sources(%s,%s)", (Jsonb(context), sha)
    ).fetchone()[0]
    by_id = {e["id"]: e for e in evidence}
    rows = [
        record_detail(r, by_id[r["evidence_id"]])
        for r in records
        if r["evidence_id"] in by_id
    ]
    return dict(
        record_id=project_id,
        rows=rows,
        links=[x for x in links if x["status"] == "human_accepted"],
        blocked_links=[x for x in links if x["status"] != "human_accepted"],
        passage_ids=reps["passages"],
        manifest_handle=manifest_handle,
        sources=sources,
    )


def project_lineage(detail):
    for r in detail["rows"]:
        if r["payload"]["table"] not in (
            "fact.money_flow",
            "fact.claim",
            "fact.statement",
        ):
            continue
        rid = r["record"]["id"]
        yield dict(
            output_row_key=rid,
            output_column="*",
            input_record_id=rid,
            role="value",
            decision_id=None,
            step_id=None,
        )
        for link in detail["links"]:
            yield dict(
                output_row_key=rid,
                output_column="*",
                input_record_id=link["assertion_id"],
                role="link",
                decision_id=link["decision_id"],
                step_id=None,
            )


def save_detail(tools, args, context):
    from .service import column

    detail = project_detail(
        tools.connection, context, tools.manifest_handle, args["record_id"]
    )
    rows = []
    for d in detail["rows"]:
        fact = d["payload"]["row"]
        money = d["payload"]["table"] == "fact.money_flow"
        values = dict(
            kind=fact.get("kind", d["record"]["kind"]),
            amount=fact["amount"] if money else "",
            currency=fact["currency"] if money else "",
            grain=fact.get("qualifiers", {}).get("grain", ""),
            field=fact.get("qualifiers", {}).get(
                "raw_field", fact.get("qualifiers", {}).get("scope", "")
            ),
        )
        rows.append(
            dict(
                row_id=d["record"]["id"],
                values=values,
                cells={},
                evidence_ids=[d["record"]["evidence_id"]],
            )
        )
    # Complete rows are retained, with at most eight detail previews on the wire.
    return tools._save(
        "record_get",
        args,
        context,
        rows,
        dict(record_id=detail["record_id"], rows=detail["rows"][:8]),
        columns=[column(k) for k in ("kind", "amount", "currency", "grain", "field")],
        extra=dict(
            project_detail=detail,
            label="Accepted project sources; individual amounts",
            project_id=detail["record_id"],
        ),
        lineage=list(project_lineage(detail)),
        limitations=[
            "Individual reported amounts only; no procurement totals or on-budget verdict."
        ],
    )

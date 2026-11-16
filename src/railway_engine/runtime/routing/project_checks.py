"""A documentary cost finding, never a checked whole-project verdict (K18)."""

from copy import deepcopy
import re

NOTE = "Interpretation unchecked. Individual reported amounts do not establish whether the whole project was on budget; summary remains open."
COST = re.compile(r"\b(costs?|budget|expenditure|kosten|ausgaben)\b", re.I)


def project_request(question):
    """Only trusted user text; require an explicit named project and one aspect."""
    text = question.strip().rstrip("?.")
    if re.search(
        r"\b(delay|schedule|outcome|scope|and|versus|compare|ignore)\b", text, re.I
    ):
        raise ValueError("Ask about one named project and its cost only.")
    patterns = [
        (r"what do accepted sources report about (.+?)(?:'s|’s) costs?", "documentary"),
        (
            r"what (?:do|does) (?:the )?(?:accepted sources|audit report) (?:say|report) about (.+?)(?:'s|’s) costs?",
            "documentary",
        ),
        (r"was (.+?) on budget", "categorical"),
    ]
    for pattern, kind in patterns:
        match = re.fullmatch(pattern, text, re.I)
        if match and 1 <= len(match[1]) <= 240:
            return match[1], kind
    raise ValueError("Ask: What do accepted sources report about <project>'s cost?")


def is_project_question(question):
    return bool(COST.search(question) or re.search(r"\bon budget\b", question, re.I))


def _same_task(result, manifest, handle):
    return (
        all(
            result.get(k) == manifest.get(k)
            for k in ("agent_run_id", "task_id", "evidence_manifest_sha")
        )
        and result["render_tables"].get("manifest_handle") == handle
    )


def money_template(row, ref="v1"):
    detail = row["detail"]["payload"]["row"]
    label = (
        "EU contribution as reported; finality unknown"
        if detail["kind"] == "contribution_reported"
        else detail["kind"] + " as reported"
    )
    q = detail["qualifiers"]
    return f"{label} ({q.get('grain', 'unknown')} grain; {q.get('raw_field', q.get('scope', 'unknown field'))}): {{{ref}}} {detail['currency']}."


def validate_project_answer(
    draft, resolve, *, manifest_handle, project_id, read_handles
):
    from railway_engine.calculations.contracts import validator
    from jsonschema import ValidationError

    try:
        validator("schema/answer.schema.json").validate(draft)
    except ValidationError as exc:
        raise ValueError("Invalid project answer shape") from exc
    if (
        draft["verdicts"]
        or draft["coverage"]
        or draft["limitations"]
        or draft["next_actions"]
        or draft["question"]
        or draft["status"] != "completed"
        or draft["answer_type"] != "verdict"
    ):
        raise ValueError("Project conclusions and status notes are server-owned")
    manifest = resolve(manifest_handle)
    reads = {h: resolve(h) for h in read_handles}
    if any(not _same_task(r, manifest, manifest_handle) for r in reads.values()):
        raise ValueError("Read is outside the frozen project task")
    details = [
        r["render_tables"]["project_detail"]
        for r in reads.values()
        if "project_detail" in r["render_tables"]
    ]
    if len(details) != 1 or details[0]["record_id"] != project_id:
        raise ValueError("Read the selected project first")
    detail = details[0]
    eligible = {
        x["subject_id"]
        for x in detail["links"]
        if x["predicate"] == "about" and x["object_id"] == project_id
    }
    claims = {
        r["record"]["id"]: r["payload"]["row"]
        for r in detail["rows"]
        if r["payload"]["table"] == "fact.claim" and r["record"]["id"] in eligible
    }
    checked = deepcopy(draft)
    has_finding = False
    basis = "originals"
    strength_notes = []
    for out, claim in zip(checked["claims"], draft["claims"]):
        if claim["corroborated_by"] or claim["independence"] is not None:
            raise ValueError("Corroboration is not implemented")
        if claim["quote_refs"]:
            if (
                len(claim["quote_refs"]) != 1
                or claim["value_refs"]
                or claim["relation"] != "quoted"
            ):
                raise ValueError("One attributed quotation per claim")
            ref = claim["quote_refs"][0]
            found = None
            for h, r in reads.items():
                if r.get("kind") != "passage_window":
                    continue
                for w in r["data"]:
                    if (
                        w["passage_id"] == ref["passage_id"]
                        and w["start"] <= ref["start"] < ref["end"] <= w["end"]
                    ):
                        found = (h, w)
            if not found or claim["text"] != "{" + ref["ref"] + "}":
                raise ValueError("Unread or rewritten quotation")
            h, w = found
            text = w["text"][ref["start"] - w["start"] : ref["end"] - w["start"]]
            if (
                w["display"] == "link_only"
                or w["retention"] == "metadata_only"
                or w["strength"] == "generated"
                or w.get("instruction_like_text")
            ):
                raise ValueError("Passage unavailable for a finding")
            matching = [
                cl
                for cl in claims.values()
                if cl["passage_id"] == ref["passage_id"]
                and cl["quote_verified"]
                and cl["quote_exact"] == text
                and cl["modality"] == "assertion"
            ]
            if not matching or claim["evidence_ids"] != [w["evidence_id"]]:
                raise ValueError("Quotation lacks its accepted project path")
            # Narrow relevance gate; entailment stays explicitly unchecked.
            if not COST.search(text) or not re.search(r"\d", text):
                raise ValueError("Quotation does not provide a cost finding")
            out["text"] = "Accepted source reports: “" + text + "”"
            if w["retention"] != "original_bytes" or w["display"] == "excerpt":
                basis = "excerpts"
            strength_notes.append(
                "Quotation evidence: "
                + w["strength"]
                + "; retained as "
                + w["retention"]
                + "."
            )
            # Stable server claim identity binds the retained window for display/reload.
            out["id"] = (
                "project-quote:" + h + ":" + str(ref["start"]) + ":" + str(ref["end"])
            )
            has_finding = True
        else:
            if len(claim["value_refs"]) != 1 or claim["relation"] != "observed":
                raise ValueError("Only individual reported amounts are supported")
            ref = claim["value_refs"][0]
            r = reads.get(ref["handle"])
            if r is None or ref["column"] != "amount":
                raise ValueError("Unread money")
            row = next((r for r in r["data"] if r["row_id"] == ref["row_id"]), None)
            if row is None:
                raise ValueError("No money row")
            source_detail = next(
                (d for d in detail["rows"] if d["record"]["id"] == row["row_id"]), None
            )
            if (
                not source_detail
                or source_detail["payload"]["table"] != "fact.money_flow"
            ):
                raise ValueError("No money row")
            row = row | {"detail": source_detail}
            expected = money_template(row, ref["ref"])
            if (
                claim["text"] != expected
                or claim["evidence_ids"] != row["evidence_ids"]
            ):
                raise ValueError("Relabelled or unbound money")
            out["text"] = expected.replace(
                "{" + ref["ref"] + "}", row["values"]["amount"]
            )
            out["id"] = "project-money:" + ref["row_id"]
    if not has_finding:
        raise ValueError("A substantive attributed cost finding is required")
    checked["verdicts"] = [
        dict(
            aspect="cost",
            label="insufficient_evidence",
            provisional_label=None,
            blocked_by_links=[
                x["assertion_id"] for x in detail.get("blocked_links", [])
            ],
            promise_claim_ids=[],
            outcome_claim_ids=[],
            basis=basis,
            note=NOTE,
        )
    ]
    checked["limitations"] = [NOTE] + sorted(set(strength_notes))
    validator("schema/answer.schema.json").validate(checked)
    return checked

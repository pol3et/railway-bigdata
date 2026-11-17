"""Blind bundle/intake and reproducible reader qualification commands."""

import argparse
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
from time import monotonic
from uuid import uuid4

from labelling.build_pages import canonical_hash
from railway_engine.documents.parse.contracts import validate
from railway_engine.documents.tables.quality import policy_digest
from .labels import load_json, intake, bundle
from .runner import compare

DEFAULTS = dict(
    page_timeout_s=60,
    run_timeout_s=1200,
    hosted_enabled=False,
    max_cells_per_page=10000,
)
ROOT = Path(__file__).resolve().parents[4]


def replay_truth(truth):
    """Replay retained inputs, preserving sampled mode in the bound digest."""
    issued = load_json(truth["bundle_path"])
    returned = load_json(truth["return_path"])
    if returned.get("schema_version") == "railway-snippet-export/1":
        from .snippets import unpack_snippet_export

        return unpack_snippet_export(issued, returned)
    if any(item["payload"]["data"].get("regions") for item in issued["items"]):
        raise ValueError("full snippet export required; re-import the original download")
    pages = {p.stem: load_json(p) for p in Path(truth["pages_dir"]).glob("*.json")}
    return intake(issued, returned, pages)


def validate_manifest(manifest):
    validate("document-quality", manifest)
    if manifest["policy_digest"] != policy_digest():
        raise ValueError("numeric policy changed")
    if (
        manifest["contract_digest"]
        != load_json(ROOT / "contracts/digest.json")["contract_digest"]
    ):
        raise ValueError("contract changed")
    truth = manifest["truth"]
    accepted = replay_truth(truth)
    if canonical_hash(accepted) != truth["intake_sha256"]:
        raise ValueError("truth changed")
    confirmed = {p["page_id"]: canonical_hash(p) for p in accepted["confirmed_pages"]}
    seen = set()
    facts = set()
    for entry in manifest["pages"]:
        page = entry["gold"]
        if page["page_id"] in seen:
            raise ValueError("duplicate page")
        seen.add(page["page_id"])
        if not set(entry["required_quote_region_ids"]) <= {
            r["id"] for r in page["regions"]
        }:
            raise ValueError("quote region missing")
        if confirmed.get(page["page_id"]) != canonical_hash(page):
            raise ValueError("unbound gold payload")
        image = Path(entry["image_path"])
        if (
            image.stat().st_size > 100_000_000
            or hashlib.sha256(image.read_bytes()).hexdigest() != page["image_sha_view"]
        ):
            raise ValueError("page image changed")
        if len(page["cells"]) > manifest["settings"]["max_cells_per_page"]:
            raise ValueError("cell limit")
        if entry["primary_reading_id"] not in manifest["corpus_reading_ids"]:
            raise ValueError("source outside corpus")
        for fact in entry["required_facts"]:
            if fact["id"] in facts or fact["cell_index"] >= len(page["cells"]):
                raise ValueError("fact identity or index")
            facts.add(fact["id"])
    if len({q["id"] for q in manifest["questions"]}) != len(manifest["questions"]):
        raise ValueError("duplicate question")
    if any(not set(q["required_fact_ids"]) <= facts for q in manifest["questions"]):
        raise ValueError("question facts missing")
    return accepted


def write_report(out, manifest, report, *, invalid=None, publication=None, synthetic=False):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)

    def write(name, value):
        (out / name).write_text(
            json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n"
        )

    gate = {
        k: report.get(k)
        for k in (
            "comparison_executed",
            "answer_path_qualified",
            "labelled",
            "target",
            "paired",
            "eligible",
            "questions",
            "unflagged_errors",
            "usable_languages",
            "recommendation",
            "measurement_mode",
            "complete_tables",
            "full_page_followup",
        )
    }
    gate.update(
        input_status="invalid" if invalid else "valid",
        failure=invalid,
        publication=publication,
    )
    write("manifest.json", manifest)
    write("gate.json", gate)
    write(
        "metrics.json",
        [
            {k: v for k, v in row.items() if k != "prediction"}
            for row in report.get("rows", [])
        ],
    )
    write("retrieval.json", report.get("retrieval", {}))
    write("controls.json", {"native": report.get("native_controls", [])})
    write("spend.json", dict(hosted_calls=0, hosted_micro_usd=0))
    write(
        "permissions.json",
        dict(
            publication_role="doc_writer",
            read_role="admin_ro",
            executed=publication is not None,
        ),
    )
    (out / "reader-cells.jsonl").write_text(
        "".join(
            json.dumps(row, ensure_ascii=False) + "\n"
            for row in report.get("reader_cells", [])
        )
    )
    prefix = "synthetic " if synthetic else ""
    (out / "report.md").write_text(
        f"# Document qualification\n\n{'SYNTHETIC — every number below is synthetic; no human truth or release evidence. ' if synthetic else ''}Comparison executed: {bool(report.get('comparison_executed'))}. Answer path qualified: {bool(report.get('answer_path_qualified'))}.\nLabelled: {prefix}{report.get('labelled', 0)}/{prefix}{manifest.get('target', 10)}; paired: {prefix}{report.get('paired', 0)}/{prefix}{report.get('eligible', 8)}.\n\n"
        + (f"Input failure: {invalid}.\n" if invalid else "")
        + "R1 cell scores are conditional on gold boxes. Native controls are unsupported by PDF readers. No automatic promotion.\n"
        + measurement_note(report.get("measurement_mode"))
        + f"\nReader recommendation: {report.get('recommendation', 'insufficient_support')}.\n"
        + sampled_table(report, synthetic=synthetic)
    )


def sampled_table(report, *, synthetic=False):
    from collections import defaultdict

    totals = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for row in report.get("rows", []):
        for name, value in row["metrics"].items():
            if name.startswith("snippet") or name in ("associations", "diacritic_misses"):
                for i, key in enumerate(("numerator", "denominator")):
                    totals[row["reader"], row["language"]][name][i] += value[key]
    if not totals and report.get("measurement_mode") != "railway-snippets/1":
        return ""
    prefix = "synthetic " if synthetic else ""
    text = "\n| Reader | Language | Sampled metric | Hits / support |\n|---|---|---|---|\n"
    for (reader, language), metrics in sorted(totals.items()):
        for name, (n, d) in sorted(metrics.items()):
            text += f"| {reader} | {language} | {name} | {prefix}{n} / {prefix}{d} |\n"
    controls = report.get("native_controls", [])
    text += f"\nNative controls attempted: {prefix}{sum(c.get('attempted') is True for c in controls)} / {prefix}2, separate from PDF pairs.\n"
    for control in controls:
        for name, value in control.get("metrics", {}).items():
            if isinstance(value, dict):
                text += f"\nNative {control['page_id']} {name}: {prefix}{value['numerator']} / {prefix}{value['denominator']}.\n"
    return text


def measurement_note(mode):
    from .snippets import SAMPLER

    note = "\nT61: year_not_applicable has no persisted provenance; numeric eligibility still fails closed.\n"
    if mode == SAMPLER:
        note += ("\nSampled reader comparison: snippet hits, word/number recall, diacritics and sampled header associations only. "
                 "Recommendation uses snippet hits plus the existing per-page number-loss rule. "
                 "Complete tables: not measured. Reading order, units and quote locations: not measured. "
                 "Snippet-only evidence cannot qualify the document gate. "
                 "Option (b) slot: separately frozen full-page DE1 Table 2 pass, not supplied.\n")
    return note


def execute(path, out, *, ctx=None, payload=None):
    import psycopg
    from psycopg.rows import dict_row
    from railway_engine.documents.search.service import SearchService
    from railway_engine.documents.search.embeddings import LocalEmbedder
    from railway_engine.jobs.runner import Jobs, JobContext
    from railway_engine.jobs.worker import HandlerContext
    from .readers import TextLayerReader, StructuralReader
    from .retrieval import measure
    from .jobs import register_processors, publish, claim_submitted

    own_claim = ctx is None
    manifest = {}
    report = dict(
        comparison_executed=False,
        answer_path_qualified=False,
        labelled=0,
        target=10,
        paired=0,
        eligible=8,
        rows=[],
        reader_cells=[],
    )
    publication = None
    try:
        manifest = load_json(path)
        validate_manifest(manifest)
        readers = dict(
            text_layer=TextLayerReader(),
            structural=StructuralReader(
                Path(os.environ["RAIL_MODEL_CACHE_ROOT"]) / "docling"
            ),
        )
        if {k: r.revision for k, r in readers.items()} != manifest["reader_revisions"]:
            raise ValueError("reader revision changed")
        expected = dict(
            gold_set_digest=canonical_hash(manifest),
            left_reader_revision=readers["text_layer"].revision,
            right_reader_revision=readers["structural"].revision,
            page_ids=[p["gold"]["page_id"] for p in manifest["pages"]],
        )
        if not expected["page_ids"]:
            raise ValueError("no confirmed pages")
        if payload is not None and payload != expected:
            raise ValueError("registered comparison input changed")
        if ctx is None:
            jobs = Jobs(
                os.environ["RAIL_JOB_DATABASE_URL"],
                backend=os.environ.get("RAIL_JOB_BACKEND", "thin-ledger"),
            )
            register_processors(jobs)
            context = JobContext(
                workspace_id=os.environ["RAIL_WORKSPACE_ID"], request_id=uuid4()
            )
            submitted = jobs.submit(
                "doc.compare@1", expected, "scheduled", context=context
            )
            claim = claim_submitted(jobs, submitted["run_id"])
            if not claim or str(claim.run["id"]) != str(submitted["run_id"]):
                raise ValueError(
                    "comparison queued or previously completed; use registered run"
                )
            ctx = HandlerContext(jobs, claim)
        deadline = monotonic() + manifest["settings"]["run_timeout_s"]
        last_heartbeat = [monotonic()]

        def cancelled():
            if own_claim and monotonic() - last_heartbeat[0] >= 5:
                ctx.jobs.heartbeat(ctx.claim)
                last_heartbeat[0] = monotonic()
            with ctx.jobs.connection() as db:
                state = db.execute(
                    "SELECT cancel_requested,status FROM ops.run WHERE id=%s",
                    (ctx.claim.run["id"],),
                ).fetchone()
                return state["cancel_requested"] or state["status"] != "running"

        with psycopg.connect(
            os.environ["RAIL_ADMIN_RO_DATABASE_URL"],
            autocommit=True,
            row_factory=dict_row,
        ) as reader:
            search = SearchService(
                reader, embedder=LocalEmbedder(os.environ["RAIL_MODEL_CACHE_ROOT"])
            )
            measured = deepcopy(manifest)
            measured["rankings"] = measure(
                search,
                manifest["questions"],
                manifest["corpus_reading_ids"],
                deadline=deadline,
                cancel=cancelled,
            )
            report = compare(measured, readers, deadline=deadline, cancel=cancelled)
            publication = publish(
                ctx,
                manifest,
                report,
                raw_root=os.environ["RAIL_RAW_ROOT"],
                reader=reader,
                deadline=deadline,
                cancel=cancelled,
            )
        write_report(out, manifest, report, publication=publication)
        return (0 if report["answer_path_qualified"] else 2), publication
    except Exception as exc:
        # Input paths and provider messages can contain data: report a bounded category only.
        write_report(
            out, manifest, report, invalid=type(exc).__name__, publication=publication
        )
        if ctx is not None and not own_claim:
            raise
        if ctx is not None:
            from railway_engine.jobs.runner import LeaseLost

            try:
                ctx.jobs.fail(ctx.claim, "document_quality_failed")
            except LeaseLost:
                pass
        return 3, None


@contextmanager
def configured_review():
    if not all(
        os.environ.get(k)
        for k in ("RAIL_DATABASE_URL", "RAIL_USER_ID", "RAIL_WORKSPACE_ID")
    ):
        yield None
        return
    import psycopg
    from railway_engine.review import Review

    with psycopg.connect(os.environ["RAIL_DATABASE_URL"]) as connection:
        yield Review(
            connection,
            actor_id=os.environ["RAIL_USER_ID"],
            workspace_id=os.environ["RAIL_WORKSPACE_ID"],
        )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    b = commands.add_parser("bundle")
    b.add_argument("--selection", required=True)
    b.add_argument("--assignee", required=True)
    b.add_argument("--out", required=True)
    i = commands.add_parser("intake")
    i.add_argument("--bundle", required=True)
    i.add_argument("--return", dest="returned", required=True)
    i.add_argument("--pages", required=True)
    i.add_argument("--out", required=True)
    r = commands.add_parser("run")
    r.add_argument("--manifest", required=True)
    r.add_argument("--readers", default="text_layer,structural")
    r.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    if args.command == "bundle":
        with configured_review() as review:
            bundle(load_json(args.selection), args.assignee, args.out, review=review)
        return 0
    if args.command == "intake":
        out = Path(args.out)
        pages = {p.stem: load_json(p) for p in Path(args.pages).glob("*.json")}
        issued = load_json(args.bundle)
        returned = load_json(args.returned)
        result = intake(
            issued, returned, pages, existing=load_json(out) if out.exists() else None
        )
        with configured_review() as review:
            if review is not None:
                review.import_return(returned)
        archive = out.with_suffix(".inputs")
        archive.mkdir(parents=True, exist_ok=True)
        for name, value in [
            ("assignment.json", issued),
            ("return.json", returned),
            ("pages.json", pages),
        ]:
            (archive / name).write_text(
                json.dumps(value, ensure_ascii=False, indent=2) + "\n"
            )
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        return 0
    if args.readers != "text_layer,structural":
        parser.error("comparison requires text_layer,structural")
    return execute(args.manifest, args.out)[0]

"""Account for every target and separate execution from real release evidence."""

from collections import defaultdict
from copy import deepcopy
from pathlib import Path

from .labels import load_json
from .metrics import count
from .preparation import SLOTS
from .retrieval import LEGS


def verify_terminal(connection, publication):
    """Use a fresh database connection: a saved file alone is not terminal proof."""
    from psycopg.rows import tuple_row

    result = dict(publication or {}, terminal_verified=False)
    if not publication or not publication.get("artifact_sha"):
        return result
    with connection.cursor(row_factory=tuple_row) as cur:
        artifact = cur.execute(
            "SELECT artifact_class,stored_by_run_id FROM raw.artifact WHERE sha256=%s",
            (publication["artifact_sha"],),
        ).fetchone()
        if not artifact or artifact[0] != "trace_log" or not artifact[1]:
            return result
        run = cur.execute(
            "SELECT status,result FROM ops.run WHERE id=%s AND processor_key='doc.compare@1'",
            (artifact[1],),
        ).fetchone()
        if not run or run[0] != "succeeded" or not run[1]:
            return result
        saved = run[1]
        if saved.get("artifact_sha") != publication["artifact_sha"] or saved.get(
            "output_ids"
        ) != publication.get("output_ids"):
            return result
        if saved.get("record_count") != publication.get("record_count"):
            return result
        outputs = publication.get("output_ids", [])
        rows = cur.execute(
            "SELECT id,role,status,run_id FROM core.reading WHERE id=ANY(%s::uuid[])",
            (outputs,),
        ).fetchall()
        if len(rows) != len(outputs) or any(
            role != "shadow" or status != "published" or str(run_id) != str(artifact[1])
            for _, role, status, run_id in rows
        ):
            return result
        cells, bound = cur.execute(
            "SELECT count(*),bool_and(reading_id=ANY(%s::uuid[])) FROM doc.reader_cell WHERE comparison_run_id=%s",
            (outputs, artifact[1]),
        ).fetchone()
        if cells != saved.get("record_count") or (cells and bound is not True):
            return result
        result.update(terminal_verified=True, run_id=str(artifact[1]))
    return result


def native_control(entry, *, sampled=False):
    """Measure human quote locatability in the native WARC reader, separately."""
    from railway_engine.documents.news.html import read_warc, resolve_warc_region

    from .preparation import BYTE_LIMIT

    gold = entry["gold"]
    result = {
        "page_id": gold["page_id"],
        "attempted": True,
        "located": False,
        "geometry_metrics": "unsupported",
        "quotes": [],
    }
    try:
        path = Path(entry["source_path"])
        if path.stat().st_size > BYTE_LIMIT:
            raise ValueError("source byte limit")
        data = path.read_bytes()
        native = read_warc(
            data, entry["source_url"], expected_sha=gold["artifact_sha256"]
        )
        if sampled:
            from .snippets import score_snippets

            result["metrics"] = score_snippets(gold, {"regions": native["blocks"]}, native=True)
            result["quote_locations"] = "not measured"
            return result
        required = set(entry.get("required_quote_region_ids", []))
        if not required:
            raise ValueError("required quote regions missing")
        for region in gold["regions"]:
            if region["id"] not in required:
                continue
            quote = region["text"]
            matches = [
                (b, b["text"].find(quote))
                for b in native["blocks"]
                if quote and b["text"].count(quote) == 1
            ]
            located = len(matches) == 1
            if located:
                block, at = matches[0]
                locator = deepcopy(block["regions"][0])
                origin = locator["position"]["start"]
                locator["position"] = {
                    "start": origin + at,
                    "end": origin + at + len(quote),
                }
                locator["quote"] = {
                    "exact": quote,
                    "prefix": (locator["quote"]["prefix"] + block["text"][:at])[-32:],
                    "suffix": (
                        block["text"][at + len(quote) :] + locator["quote"]["suffix"]
                    )[:32],
                }
                located = (
                    resolve_warc_region(
                        data,
                        entry["source_url"],
                        locator,
                        expected_sha=gold["artifact_sha256"],
                    )
                    == quote
                )
            result["quotes"].append({"region_id": region["id"], "located": located})
        result["located"] = len(result["quotes"]) == len(required) and all(
            q["located"] for q in result["quotes"]
        )
    except Exception as exc:  # noqa: BLE001 - one measured control must retain a failed reader
        result["failure"] = type(exc).__name__
        if sampled:
            from .snippets import score_snippets

            result["metrics"] = score_snippets(gold, {}, native=True)
    return result


def summarize(run_dir, coverage, native_controls, ocr_control, prose_retrieval):
    root = Path(run_dir)

    def read(name, default):
        return load_json(root / name) if (root / name).exists() else default

    metrics = read("metrics.json", [])
    gate = read("gate.json", {})
    mode = coverage.get("measurement_mode", gate.get("measurement_mode", "full_page"))
    sampled = mode == "railway-snippets/1" or gate.get("measurement_mode") == "railway-snippets/1"
    retrieval = read("retrieval.json", {})
    pages = coverage.get("pages", [])
    by_id = {p["page_id"]: p for p in pages}
    duplicates = len(by_id) != len(pages) or len({p["slot"] for p in pages}) != len(
        pages
    )
    rows = {}
    for row in metrics:
        key = (row["page_id"], row["reader"])
        if key in rows:
            duplicates = True
        rows[key] = row
    confirmed = set(coverage.get("confirmed_slots", []))
    missing = sorted(set(SLOTS) - confirmed)
    pdfs = [p for p in pages if p["media_type"] == "application/pdf"]
    attempted = [
        p
        for p in pdfs
        if all(
            (p["page_id"], reader) in rows for reader in ("text_layer", "structural")
        )
    ]
    completed = [
        p
        for p in attempted
        if all(
            not rows[p["page_id"], reader].get("failure")
            for reader in ("text_layer", "structural")
        )
    ]
    # Add numerators and denominators. Averaging percentages gives the wrong
    # result when one page contains many more cells than another.
    totals = {
        kind: defaultdict(lambda: defaultdict(lambda: [0, 0]))
        for kind in ("by_reader", "by_language", "by_kind", "by_reader_language")
    }
    per_page = []
    for (page_id, reader), row in rows.items():
        page = by_id.get(page_id)
        if not page or page["media_type"] != "application/pdf":
            continue
        per_page.append(
            {
                "page_id": page_id,
                "reader": reader,
                "status": row.get("status", row.get("prediction", {}).get("status")),
                "failure": row.get("failure"),
                "metrics": row.get("metrics", {}),
            }
        )
        for name, value in row.get("metrics", {}).items():
            if isinstance(value, dict) and {"numerator", "denominator"} <= value.keys():
                for kind, group in (
                    ("by_reader", reader),
                    ("by_language", page["language"]),
                    ("by_kind", page["page_kind"]),
                    ("by_reader_language", (reader, page["language"])),
                ):
                    for n, key in enumerate(("numerator", "denominator")):
                        totals[kind][group][name][n] += value[key]
    aggregated = {
        kind: {
            group: {name: count(*v) for name, v in values.items()}
            for group, values in groups.items()
        }
        for kind, groups in totals.items()
    }
    nested = defaultdict(dict)
    for (reader, language), values in aggregated.pop("by_reader_language").items():
        nested[reader][language] = values
    aggregated["by_reader_language"] = dict(nested)
    controls = {r["page_id"]: r for r in native_controls}
    native_attempted = len(controls) == 2 and all(
        controls.get(p, {}).get("attempted") is True for p in ("WEB1", "WEB2")
    )
    publication = gate.get("publication") or {}
    terminal = publication.get("terminal_verified") is True and bool(
        publication.get("run_id") and publication.get("artifact_sha")
    )
    complete = (
        not coverage.get("synthetic", False)
        and not duplicates
        and not missing
        and len(pages) == 10
        and len(pdfs) == 8
        and len(attempted) == 8
        and native_attempted
        and terminal
        and gate.get("input_status") == "valid"
    )
    numeric = retrieval.get("questions", [])
    prose = prose_retrieval.get("questions", [])

    def question_gate(actual, expected):
        return (
            len({q["id"] for q in actual}) == len(actual)
            and set(expected) == {q["id"] for q in actual}
            and all(
                q.get("qualified") is True
                and not q.get("failures")
                and all(q.get(leg) is True for leg in LEGS)
                for q in actual
            )
        )

    questions_ok = (
        bool(coverage.get("numeric_question_ids"))
        and question_gate(numeric, coverage.get("numeric_question_ids", []))
        and question_gate(prose, coverage.get("passage_question_ids", []))
    )
    return dict(
        measurement_complete=complete,
        release_qualified=not sampled and complete
        and gate.get("answer_path_qualified") is True
        and questions_ok
        and all(r.get("located") is True for r in native_controls),
        synthetic=coverage.get("synthetic", False),
        measurement_mode=mode,
        complete_tables="not measured" if sampled else "measured",
        full_page_followup={"slot": "DE1 Table 2", "status": "not supplied"},
        limitations=["T61: year_not_applicable lacks persisted provenance; fails closed"],
        native_control_denominator=count(sum(r.get("attempted") is True for r in controls.values()), 2),
        confirmed=count(len(confirmed & set(SLOTS)), 10),
        missing_slots=missing,
        attempted_pairs=len(attempted),
        completed_pairs=len(completed),
        duplicate_rows=duplicates,
        pages=per_page,
        native_controls=native_controls,
        ocr_control=ocr_control,
        numeric_retrieval=retrieval,
        prose_retrieval=prose_retrieval,
        qualified_questions=count(
            sum(
                q.get("qualified") is True and all(q.get(leg) is True for leg in LEGS)
                for q in numeric + prose
            ),
            len(coverage.get("numeric_question_ids", []))
            + len(coverage.get("passage_question_ids", [])),
        ),
        **aggregated,
    )

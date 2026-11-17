"""Run frozen readers, retain failures, and qualify only explicit supported questions."""

import hashlib
from pathlib import Path
from time import monotonic
from .metrics import score_page, recommend, match
from .retrieval import score_retrieval


def checkpoint(deadline, cancel):
    if cancel():
        raise InterruptedError("comparison cancelled")
    if monotonic() >= deadline:
        raise TimeoutError("comparison deadline")


def compare(manifest, readers, *, deadline, cancel, sampler=None):
    checkpoint(deadline, cancel)
    from . import snippets
    from .preparation import measurement_mode

    mode = sampler or measurement_mode(manifest)
    if mode not in ("full_page", snippets.SAMPLER):
        raise ValueError("unknown sampler")
    sampled = mode == snippets.SAMPLER
    rows = []
    cells = []
    paired = []
    attempted = 0
    usable_languages = set()
    facts = set()
    unflagged = 0
    release = manifest.get("release_reader")
    confirmed = [
        p for p in manifest.get("pages", []) if p.get("gold", {}).get("human_confirmed")
    ]
    native_controls = []
    for entry in confirmed:
        gold = dict(entry["gold"])
        quote_ids = set(entry.get("required_quote_region_ids", []))
        gold["quotes"] = [r for r in gold["regions"] if r["id"] in quote_ids]
        results = {}
        if not gold.get("confirmed_by") or not gold.get("confirmed_at"):
            raise ValueError("unconfirmed truth")
        path = Path(entry["source_path"])
        if path.stat().st_size > 100_000_000:
            raise ValueError("source byte limit")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != gold["artifact_sha256"]:
            raise ValueError("source hash mismatch")
        if sampled and entry.get("media_type", "application/pdf") != "application/pdf":
            from .reporting import native_control

            native_controls.append(native_control(entry, sampled=True))
            continue
        for name, reader in readers.items():
            checkpoint(deadline, cancel)
            failure = None
            if entry.get("media_type", "application/pdf") == "application/pdf":
                attempted += 1
            try:
                if entry.get("media_type", "application/pdf") != "application/pdf":
                    raise ValueError("unsupported_reader_native_control")
                # R2 gets source metadata only, never gold cells or regions.
                selected = {k: gold[k] for k in ("page_no", "language")}
                if name == "text_layer":
                    selected["cells"] = [
                        {k: c[k] for k in ("table_id", "r", "c", "bbox_norm")}
                        for c in gold["cells"]
                    ]
                selected.update(
                    {
                        k: entry[k]
                        for k in ("source_url", "captured_at", "publisher_family")
                        if k in entry
                    }
                )
                prediction = reader.read(
                    data,
                    selected,
                    deadline=min(
                        deadline,
                        monotonic()
                        + manifest.get("settings", {}).get("page_timeout_s", 60),
                    ),
                )
                checkpoint(deadline, cancel)
            except (InterruptedError, KeyboardInterrupt):
                raise
            except Exception as exc:
                prediction = dict(
                    cells=[], regions=[], status="failed", retention="original_bytes"
                )
                failure = (
                    type(exc).__name__
                    + ":"
                    + (
                        "unsupported_reader"
                        if entry.get("media_type", "application/pdf")
                        != "application/pdf"
                        else "reader_failed"
                    )
                )
            metric = snippets.score_snippets(gold, prediction) if sampled else score_page(gold, prediction)
            results[name] = metric
            rows.append(
                dict(
                    page_id=gold["page_id"],
                    language=gold["language"],
                    page_kind=gold["page_kind"],
                    reader=name,
                    revision=getattr(reader, "revision", "unavailable"),
                    failure=failure,
                    metrics=metric,
                    prediction=prediction,
                )
            )
            matches = match(gold["cells"], prediction["cells"])
            for i, g in enumerate(gold["cells"]):
                c = (
                    prediction["cells"][matches[i]]
                    if i in matches
                    else dict(
                        text="",
                        value_num=None,
                        unit=None,
                        bbox_norm=None,
                        flags=["missing_prediction"],
                    )
                )
                cells.append(
                    dict(
                        c,
                        page_id=gold["page_id"],
                        reader=name,
                        gold_table_id=g["table_id"],
                        gold_r=g["r"],
                        gold_c=g["c"],
                        gold_bbox_norm=g["bbox_norm"],
                        missing_prediction=i not in matches,
                    )
                )
            for j, c in enumerate(prediction["cells"]):
                if j not in matches.values():
                    cells.append(
                        dict(
                            c,
                            page_id=gold["page_id"],
                            reader=name,
                            unmatched_native=True,
                        )
                    )
            if name == release and not sampled:
                if metric["usable_tables"]:
                    usable_languages.add(gold["language"])
                unflagged += metric["unflagged_errors"]
                for fact in entry.get("required_facts", []):
                    if fact["cell_index"] in metric["usable_gold_indices"]:
                        facts.add(fact["id"])
        if (
            {"text_layer", "structural"} <= results.keys()
            and entry.get("media_type", "application/pdf") == "application/pdf"
            and all(
                r["failure"] is None for r in rows if r["page_id"] == gold["page_id"]
            )
        ):
            paired.append(results)
    required_facts = {
        f["id"] for p in manifest.get("pages", []) for f in p.get("required_facts", [])
    }
    retrieval = score_retrieval(
        manifest.get("questions", []), manifest.get("rankings", {})
    )
    question_gates = []
    for q in manifest.get("questions", []):
        r = next(r for r in retrieval["questions"] if r["id"] == q["id"])
        required = set(q.get("required_fact_ids", []))
        question_gates.append(
            dict(
                id=q["id"],
                qualified=bool(required) and required <= facts and r["qualified"],
            )
        )
    qualified = (
        not sampled
        and bool(confirmed and required_facts and question_gates)
        and required_facts <= facts
        and set(manifest.get("required_languages", ["de", "hu", "en"]))
        <= usable_languages
        and not unflagged
        and all(q["qualified"] for q in question_gates)
    )
    supported_pairs = [
        pair for pair in paired
        if all(pair[r]["snippets_found"]["denominator"] for r in ("text_layer", "structural"))
    ] if sampled else paired
    return dict(
        comparison_executed=bool(attempted),
        answer_path_qualified=qualified,
        labelled=len(confirmed),
        target=manifest.get("target", 10),
        paired=len(paired),
        eligible=8,
        rows=rows,
        reader_cells=cells,
        retrieval=retrieval,
        questions=question_gates,
        unflagged_errors=None if sampled else unflagged,
        usable_languages=sorted(usable_languages),
        recommendation=snippets.recommend(supported_pairs) if sampled else recommend(paired),
        measurement_mode=mode,
        complete_tables="not measured" if sampled else "measured",
        full_page_followup={"slot": "DE1 Table 2", "status": "not supplied"},
        native_controls=native_controls,
        release_reader=release,
    )

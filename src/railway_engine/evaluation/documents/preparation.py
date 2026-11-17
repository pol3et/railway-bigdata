"""Check registered source selections before issuing a blind page assignment.

Selection is not truth: source inspection records concern layout and suitability,
never expected cells or reader predictions. Only H's assigned return confirms gold.
"""

import argparse
import hashlib
import io
import json
import os
from contextlib import closing
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from psycopg.rows import dict_row

from railway_engine.documents.images.render import _PDFIUM_LOCK, _png
from railway_engine.documents.parse.contracts import validate

from .labels import load_json

SLOTS = {
    "DE1": {"languages": ["de"], "kinds": ["table"]},
    "DE2": {"languages": ["de"], "kinds": ["text", "mixed"]},
    "HU1": {"languages": ["hu"], "kinds": ["table"]},
    "HU2": {"languages": ["hu"], "kinds": ["table"]},
    "EN1": {"languages": ["en"], "kinds": ["table"]},
    "EN2": {"languages": ["en"], "kinds": ["text", "mixed"]},
    "SC1": {"languages": ["de", "hu", "en"], "kinds": ["scan"]},
    "CH1": {"languages": ["hu", "de", "en"], "kinds": ["mixed"]},
    "WEB1": {"languages": ["de", "hu", "en"], "kinds": ["text", "mixed"]},
    "WEB2": {"languages": ["de", "hu", "en"], "kinds": ["text", "mixed"]},
}
BYTE_LIMIT = 100_000_000
PIXEL_LIMIT = 40_000_000


def inspect_pdf_page(data, page_no, slot):
    """Inspect source geometry, not outputs of either evaluated reader.

    Raster coverage and a missing text layer are necessary, not sufficient, for
    a genuine scan. A source-bound visual inspection must also attest raster text.
    """
    import math
    import re

    import pdfplumber
    import pypdfium2 as pdfium
    from PIL import ImageStat

    if len(data) > BYTE_LIMIT:
        raise ValueError("source_limit")
    if isinstance(page_no, bool) or not isinstance(page_no, int) or page_no < 1:
        raise ValueError("physical_page")
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        if not 1 <= len(pdf.pages) <= 10000 or page_no > len(pdf.pages):
            raise ValueError("physical_page")
        page = pdf.pages[page_no - 1]
        text = page.extract_text() or ""
        raster_share = max(
            (
                max(0, min(i["x1"], page.bbox[2]) - max(i["x0"], page.bbox[0]))
                * max(0, min(i["bottom"], page.bbox[3]) - max(i["top"], page.bbox[1]))
                / (page.width * page.height)
                for i in page.images
                if min(i["srcsize"]) >= 600
            ),
            default=0,
        )
        numeric_tables = 0
        if slot in {"DE1", "HU1", "HU2", "EN1"}:
            for settings in (
                {},
                {"vertical_strategy": "text", "horizontal_strategy": "text"},
            ):
                for table in page.extract_tables(settings):
                    if len(table) >= 2 and len(table[0]) >= 2:
                        values = [c for row in table[1:] for c in row if c]
                        numeric_tables += (
                            sum(bool(re.search(r"\d", c)) for c in values) >= 2
                        )
                if numeric_tables:
                    break
            if not numeric_tables:
                raise ValueError("numeric_table_not_found")
        if slot == "SC1" and (text.strip() or raster_share < 0.5):
            raise ValueError("not_image_only_scan")
        if slot != "SC1" and not text.strip():
            raise ValueError("text_layer_missing")
        details = {
            "text_characters": len(text),
            "raster_share": raster_share,
            "numeric_tables": numeric_tables,
            "physical_page": page_no,
        }
    # Reproduce D's full-page 150-dpi view. A registered image of another page
    # or a legacy 108-dpi preview must not enter the assignment.
    with _PDFIUM_LOCK, pdfium.PdfDocument(data) as pdf:
        pdf.init_forms()
        with closing(pdf[page_no - 1]) as page:
            width, height = page.get_size()
            if math.ceil(width * 150 / 72) * math.ceil(height * 150 / 72) > PIXEL_LIMIT:
                raise ValueError("image_pixel_limit")
            with (
                closing(
                    page.render(
                        scale=150 / 72,
                        fill_color=(255, 255, 255, 255),
                        draw_annots=True,
                    )
                ) as bitmap,
                bitmap.to_pil().convert("RGB") as image,
            ):
                if slot == "SC1":
                    with image.convert("L") as gray:
                        histogram = gray.histogram()
                        pixels = image.width * image.height
                        cumulative = 0
                        for paper, count in enumerate(histogram):
                            cumulative += count
                            if cumulative >= 0.9 * pixels:
                                break
                        # Historical paper is often yellow/grey. Measure ink
                        # relative to its background, not an assumed white.
                        ink = sum(histogram[: max(0, paper - 40)]) / pixels
                        if (
                            not 0.001 <= ink <= 0.8
                            or ImageStat.Stat(gray).stddev[0] < 3
                        ):
                            raise ValueError("blank_or_nontext_scan")
                details["image_sha_view"] = hashlib.sha256(_png(image)).hexdigest()
    return details


def _registered_bytes(connection, storage, sha, path, media_type, *, parent=None):
    with connection.cursor(row_factory=dict_row) as cursor:
        row = cursor.execute(
            "SELECT * FROM raw.artifact WHERE sha256=%s", (sha,)
        ).fetchone()
    if row is None:
        raise ValueError("unregistered_artifact")
    if row["media_type"] != media_type or row["byte_count"] > BYTE_LIMIT:
        raise ValueError("artifact_type_or_limit")
    if parent is not None and (
        row["source_artifact_sha"] != parent or row["artifact_class"] != "page_image"
    ):
        raise ValueError("image_lineage")
    path = Path(path)
    stores = storage if isinstance(storage, (list, tuple)) else [storage]
    canonical = [Path(store.root) / store.key(sha) for store in stores]
    if not path.is_absolute() or path.resolve() not in {p.resolve() for p in canonical}:
        raise ValueError("canonical_path_required")
    if path.stat().st_size != row["byte_count"]:
        raise ValueError("artifact_size")
    with path.open("rb") as stream:
        data = stream.read(BYTE_LIMIT + 1)
    if len(data) > BYTE_LIMIT or hashlib.sha256(data).hexdigest() != sha:
        raise ValueError("artifact_hash")
    return data


def _visual_check(entry, feature):
    inspection = entry.get("source_inspection", {})
    gold = entry["gold"]
    if any(
        inspection.get(k) != gold[k]
        for k in ("artifact_sha256", "page_no", "image_sha_view")
    ):
        raise ValueError("source_inspection_unbound")
    if inspection.get(feature) is not True or not inspection.get("note", "").strip():
        raise ValueError("source_inspection_required")


def validate_selection(selection, *, connection, storage):
    """Return checked blind inputs and explicit unresolved slots; never assign.

    The connection needs read access to raw.artifact/raw.fetch. No roles are
    granted, no predictions are loaded, and publication is not a prerequisite.
    """
    entries = selection.get("pages", [])
    if not isinstance(entries, list) or len(entries) > 10:
        return {
            "pages": [],
            "ready_for_assignment": False,
            "coverage": {
                "target": 10,
                "selected": 0,
                "pdf_targets": 0,
                "native_controls": 0,
                "missing_slots": list(SLOTS),
            },
            "unresolved": [{"slot": None, "reason": "selection_size"}],
        }
    checked, unresolved, seen_slots, seen_pages, seen_sources = (
        [],
        [],
        set(),
        set(),
        set(),
    )
    for original in entries:
        slot = original.get("slot") if isinstance(original, dict) else None
        try:
            if slot not in SLOTS or slot in seen_slots:
                raise ValueError("unknown_or_duplicate_slot")
            seen_slots.add(slot)
            entry = deepcopy(original)
            gold = entry["gold"]
            # Never carry prior annotations or confirmation into a blind bundle.
            gold.update(
                regions=[],
                cells=[],
                reading_order=[],
                human_confirmed=False,
                confirmed_by=None,
                confirmed_at=None,
                pool="dev",
            )
            validate("page-gold", gold)
            identity = (gold["artifact_sha256"], gold["page_no"])
            if gold["page_id"] in seen_pages or identity in seen_sources:
                raise ValueError("duplicate_page")
            seen_pages.add(gold["page_id"])
            seen_sources.add(identity)
            if (
                gold["language"] not in SLOTS[slot]["languages"]
                or gold["page_kind"] not in SLOTS[slot]["kinds"]
            ):
                raise ValueError("slot_language_or_kind")
            media = "application/warc" if slot.startswith("WEB") else "application/pdf"
            if entry["media_type"] != media or not entry["publisher_family"].strip():
                raise ValueError("source_predicate")
            captured = datetime.fromisoformat(entry["captured_at"])
            if captured.tzinfo is None:
                raise ValueError("capture_timezone")
            with connection.cursor(row_factory=dict_row) as cursor:
                fetch = cursor.execute(
                    "SELECT id FROM raw.fetch WHERE artifact_sha=%s AND requested_uri=%s AND captured_at=%s AND outcome<>'failed'",
                    (
                        gold["artifact_sha256"],
                        entry["source_url"],
                        entry["captured_at"],
                    ),
                ).fetchone()
            if fetch is None:
                raise ValueError("capture_not_registered")
            data = _registered_bytes(
                connection,
                storage,
                gold["artifact_sha256"],
                entry["source_path"],
                media,
            )
            _registered_bytes(
                connection,
                storage,
                gold["image_sha_view"],
                entry["image_path"],
                "image/png",
                parent=gold["artifact_sha256"],
            )
            if media == "application/pdf":
                inspected = inspect_pdf_page(data, gold["page_no"], slot)
                if inspected["image_sha_view"] != gold["image_sha_view"]:
                    raise ValueError("physical_page_image_mismatch")
                if slot in {"DE1", "HU1", "HU2", "EN1"}:
                    # Text alignment also appears in charts. A layout-only
                    # inspection must identify the source as a numeric table.
                    _visual_check(entry, "numeric_table")
                if slot in {"SC1", "EN2", "CH1"}:
                    _visual_check(
                        entry,
                        {"SC1": "raster_text", "EN2": "multi_column", "CH1": "chart"}[
                            slot
                        ],
                    )
            else:
                if gold["page_no"] != 1:
                    raise ValueError("native_control_page")
                from railway_engine.documents.news.html import (
                    _response,
                    _tree,
                    visible_text,
                )

                body, encoding, _ = _response(
                    data, entry["source_url"], expected_sha=gold["artifact_sha256"]
                )
                source = _tree(body, encoding)
                # ASP.NET wraps whole articles in a form. Unwrap it for source
                # inventory only; do not repair or score the native reader here.
                for form in source.xpath("//form"):
                    form.drop_tag()
                bodies = source.xpath("//body")
                if not bodies or not visible_text(bodies[0]).strip():
                    raise ValueError("native_text_missing")
                inspected = {
                    "native_control": True,
                    "geometry_metrics": "unsupported",
                    "source_text_present": True,
                }
            entry["source_checks"] = inspected
            entry["fetch_id"] = str(fetch["id"])
            checked.append(entry)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            # Avoid paths, source text or connection details in diagnostics.
            reason = (
                str(exc)
                if type(exc) is ValueError
                and len(str(exc)) < 100
                and " " not in str(exc)
                else type(exc).__name__
            )
            unresolved.append({"slot": slot, "reason": reason})
    present = {p["slot"] for p in checked}
    missing = [slot for slot in SLOTS if slot not in present]
    return {
        "pages": checked,
        "ready_for_assignment": not unresolved and not missing,
        "coverage": {
            "target": 10,
            "selected": len(checked),
            "pdf_targets": sum(not p["slot"].startswith("WEB") for p in checked),
            "native_controls": sum(p["slot"].startswith("WEB") for p in checked),
            "missing_slots": missing,
        },
        "unresolved": unresolved,
    }


def freeze_manifest(
    selection, requirements, truth_paths, *, connection, reader_revisions
):
    """Replay one cumulative blind return and pin published readings in one snapshot.

    Output is the existing closed DocumentQuality contract. Prose questions and
    coverage stay in a separate receipt; the release reader is fixed here.
    """
    from labelling.build_pages import canonical_hash
    from railway_engine.documents.tables.quality import policy_digest

    from .cli import DEFAULTS, ROOT, validate_manifest, replay_truth

    for key in ("bundle_path", "return_path", "pages_dir"):
        if not Path(truth_paths[key]).is_absolute():
            raise ValueError("absolute truth paths required")
    accepted = replay_truth(truth_paths)
    confirmed = {p["page_id"]: p for p in accepted["confirmed_pages"]}
    selected = selection["pages"]
    if len({p["gold"]["page_id"] for p in selected}) != len(selected):
        raise ValueError("duplicate selection page")
    if set(confirmed) - {p["gold"]["page_id"] for p in selected}:
        raise ValueError("truth outside selection")
    pages = []
    with connection.transaction():
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        active = sorted(
            str(r[0])
            for r in connection.execute(
                "SELECT id FROM agent_v.document_readings()"
            ).fetchall()
        )
        for entry in selected:
            page_id = entry["gold"]["page_id"]
            if page_id not in confirmed:
                continue
            gold = confirmed[page_id]
            if any(
                gold[k] != entry["gold"][k]
                for k in (
                    "artifact_sha256",
                    "page_no",
                    "image_sha_view",
                    "language",
                    "page_kind",
                )
            ):
                raise ValueError("truth selection identity changed")
            if entry["media_type"] == "application/pdf":
                rows = connection.execute(
                    """SELECT DISTINCT r.id FROM doc.document d
                    JOIN core.reading r ON r.edition_id=d.edition_id
                    JOIN doc.page p ON p.reading_id=r.id
                    WHERE d.artifact_sha=%s AND p.page_no=%s AND p.image_sha_view=%s
                    AND r.id=ANY(%s::uuid[]) AND r.role='primary' AND r.status='published'""",
                    (
                        gold["artifact_sha256"],
                        gold["page_no"],
                        gold["image_sha_view"],
                        active,
                    ),
                ).fetchall()
            else:
                rows = connection.execute(
                    """SELECT DISTINCT r.id FROM doc.document d JOIN core.reading r ON r.edition_id=d.edition_id
                    WHERE d.artifact_sha=%s AND r.id=ANY(%s::uuid[]) AND r.role='primary' AND r.status='published'""",
                    (gold["artifact_sha256"], active),
                ).fetchall()
            if len(rows) != 1:
                raise ValueError("unique published primary reading required")
            required = requirements.get("pages", {}).get(page_id, {})
            facts = deepcopy(required.get("required_facts", []))
            if any(
                f["cell_index"] >= len(gold["cells"])
                or gold["cells"][f["cell_index"]]["value_num"] is None
                for f in facts
            ):
                raise ValueError("required numeric fact missing")
            pages.append(
                {
                    **{
                        k: entry[k]
                        for k in (
                            "source_path",
                            "image_path",
                            "media_type",
                            "source_url",
                            "captured_at",
                            "publisher_family",
                        )
                    },
                    "gold": deepcopy(gold),
                    "primary_reading_id": str(rows[0][0]),
                    "required_facts": facts,
                    "required_quote_region_ids": required.get(
                        "required_quote_region_ids", []
                    ),
                }
            )
        questions = deepcopy(requirements.get("numeric_questions", []))
        prose = requirements.get("passage_questions", [])
        all_questions = questions + prose
        if len(all_questions) > 100 or len({q["id"] for q in all_questions}) != len(
            all_questions
        ):
            raise ValueError("question identities or limit")
        for q in all_questions:
            if not q.get("required_passage_groups") or any(
                not g for g in q["required_passage_groups"]
            ):
                raise ValueError("required passage judgments missing")
            ids = sorted({i for g in q["required_passage_groups"] for i in g})
            present = {
                str(r[0])
                for r in connection.execute(
                    "SELECT id FROM doc.passage WHERE id=ANY(%s::uuid[]) AND reading_id=ANY(%s::uuid[]) AND display<>'link_only' AND retention<>'metadata_only'",
                    (ids, active),
                ).fetchall()
            }
            if set(ids) != present:
                raise ValueError("required passages outside frozen corpus")
        manifest = {
            "schema_version": "document-quality/1",
            "target": 10,
            "release_reader": "structural",
            "reader_revisions": deepcopy(reader_revisions),
            "policy_digest": policy_digest(),
            "contract_digest": load_json(ROOT / "contracts/digest.json")[
                "contract_digest"
            ],
            "settings": deepcopy(DEFAULTS),
            "corpus_reading_ids": active,
            "required_languages": ["de", "hu", "en"],
            "pages": pages,
            "questions": questions,
            "truth": {**truth_paths, "intake_sha256": canonical_hash(accepted)},
        }
        validate_manifest(manifest)
    return manifest


def coverage_receipt(selection, manifest, requirements, *, synthetic=False):
    """Keep every target and question in scope even when only a subset is labelled."""
    confirmed = {e["gold"]["page_id"] for e in manifest["pages"]}
    return {
        "target": 10,
        "synthetic": synthetic,
        "measurement_mode": measurement_mode(manifest),
        "pages": [
            {
                "slot": e["slot"],
                "page_id": e["gold"]["page_id"],
                "language": e["gold"]["language"],
                "page_kind": e["gold"]["page_kind"],
                "media_type": e["media_type"],
            }
            for e in selection["pages"]
        ],
        "confirmed_slots": [
            e["slot"] for e in selection["pages"] if e["gold"]["page_id"] in confirmed
        ],
        "numeric_question_ids": [
            q["id"] for q in requirements.get("numeric_questions", [])
        ],
        "passage_question_ids": [
            q["id"] for q in requirements.get("passage_questions", [])
        ],
    }


def measurement_mode(manifest):
    from .cli import replay_truth

    return (replay_truth(manifest["truth"]).get("sampler", "full_page")
            if manifest.get("truth") else "full_page")


def build_assignment_page(issued, selection, out):
    """Render PageGold in LA's golden shell with its stylesheet and safe helpers."""
    import re

    from labelling import build_pages
    from labelling.portable import script_json
    from labelling.source_context import SCHEMA_VERSION

    from ._assignment import FLOW_HTML, PURPOSE_HTML, SCRIPT, STYLE, page_context

    build_pages._verify(issued, "pages")
    if issued["mode"] != "blind" or any("prelabel" in item for item in issued["items"]):
        raise ValueError("blind assignment required")
    by_id = {e["gold"]["page_id"]: e for e in selection["pages"]}
    context = {
        "schema_version": SCHEMA_VERSION,
        "bundle_sha256": issued["bundle_sha256"],
        "entries": {},
        "images": {},
    }
    for item in issued["items"]:
        page = item["payload"]["data"]
        entry = by_id[page["page_id"]]
        if any(
            page[k] != entry["gold"][k]
            for k in ("artifact_sha256", "image_sha_view", "page_no")
        ):
            raise ValueError("assignment source changed")
        data = Path(entry["image_path"]).read_bytes()
        if (
            len(data) > BYTE_LIMIT
            or hashlib.sha256(data).hexdigest() != page["image_sha_view"]
        ):
            raise ValueError("assignment image changed")
        context["images"][page["image_sha_view"]] = build_pages._raster(data)
        context["entries"][item["item_id"]] = page_context(entry, page)
    templates = build_pages.ROOT / "templates"
    html = (templates / "golden.html").read_text()
    html = html.replace("default-src 'none';", "default-src 'none'; img-src data:;")
    html = html.replace(
        "/* GOLDEN_STYLE */", (templates / "golden.css").read_text() + STYLE
    )
    # Page-specific wording in the shared shell. Each anchor must exist exactly
    # once, so a golden template change cannot silently drop the purpose block.
    for pattern, replacement in [
        (r"<title>[^<]*</title>", "<title>Railway document pages: your labels</title>"),
        (
            r'(<h1 id="golden-title">)[^<]*',
            r"\1Railway document pages: your careful copy",
        ),
        (
            r'(<p class="lede">)[^<]*',
            r"\1Copy 10 real source pages exactly. Your copy becomes the answer key for testing two document readers.",
        ),
        (r'<ol class="flow".*?</ol>', FLOW_HTML),
        (r'<details id="how">.*?</details>', PURPOSE_HTML),
        (r'aria-label="Cases"', 'aria-label="Pages"'),
        (r"(<span class=\"step\">1</span>) The question", r"\1 This page’s task"),
        (
            r"(<span class=\"step\">2</span>) Sources <small>\(the inputs\)</small>",
            r"\1 Source page <small>(draw your boxes here)</small>",
        ),
        (
            r"(<span class=\"step\">3</span>) Your answer <small>\(the correct output\)</small>",
            r"\1 Your copy <small>(becomes the answer key)</small>",
        ),
        (
            r"required when you mark a case unsure",
            "required when you mark a page unsure",
        ),
        (r'(<p id="recorded")', r'<div id="missing" role="status"></div>\1'),
    ]:
        html, count = re.subn(
            pattern, lambda m, r=replacement: m.expand(r), html, flags=re.DOTALL
        )
        if count != 1:
            raise ValueError(f"golden template anchor changed: {pattern}")
    # The canonical hash/parser helpers are shared with the golden adapter; its
    # checkpoint-only controller is replaced with the PageGold controller.
    helpers = (templates / "golden.js").read_text().split("(() => {", 1)[0]
    script = "\n".join(
        [
            (templates / "portable.js").read_text(),
            (templates / "validate.js").read_text(),
            helpers,
            SCRIPT,
        ]
    )

    values = {
        "ISSUED_BUNDLE": script_json(issued),
        "SOURCE_CONTEXT": script_json(context),
        "SCHEMAS": script_json(
            {s["$id"]: s for s in build_pages._registry_schemas().values()}
        ),
        "SCRIPT": script,
    }
    html = re.sub(
        "ISSUED_BUNDLE|SOURCE_CONTEXT|SCHEMAS|SCRIPT(?=</script>)",
        lambda m: values[m.group()],
        html,
    )
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html)
    return out


def unpack_page_export(issued, exported, *, existing=None):
    """One teammate download carries the original return and exact PageGold files."""
    from .labels import intake

    if (
        set(exported) != {"schema_version", "labels", "pages"}
        or exported["schema_version"] != "railway-page-export/1"
    ):
        raise ValueError("page export envelope")
    return intake(issued, exported["labels"], exported["pages"], existing=existing)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["selection", "freeze", "import"])
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    if not args.config.is_absolute() or not args.out.is_absolute():
        parser.error("absolute config/output paths required")
    import psycopg

    from railway_engine.storage import Storage

    config = load_json(args.config)
    if args.command == "import":
        from .cli import configured_review

        issued = load_json(config["bundle_path"])
        exported = load_json(config["export_path"])
        existing = load_json(args.out) if args.out.exists() else None
        if exported.get("schema_version") == "railway-snippet-export/1":
            from .snippets import unpack_snippet_export

            result = unpack_snippet_export(issued, exported, existing=existing)
        else:
            result = unpack_page_export(issued, exported, existing=existing)
        with configured_review() as review:
            if review is None:
                raise ValueError("registered review configuration required")
            receipt = review.import_return(exported["labels"])
            if receipt.get("rejected") or receipt.get("conflicting"):
                raise ValueError("registered review refused return")
        archive = args.out.with_suffix(".inputs")
        archive.mkdir(parents=True, exist_ok=True)
        (archive / "assignment.json").write_text(json.dumps(issued, indent=2) + "\n")
        (archive / "return.json").write_text(
            json.dumps(exported if result.get("sampler") else exported["labels"], indent=2) + "\n"
        )
        for item_id, gold in exported["pages"].items():
            from uuid import UUID

            UUID(item_id)
            (archive / (item_id + ".json")).write_text(
                json.dumps(gold, ensure_ascii=False, indent=2) + "\n"
            )
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        return 0
    path = Path(config["selection_path"])
    if not path.is_absolute():
        parser.error("absolute selection_path required")
    with psycopg.connect(os.environ["RAIL_DATABASE_URL"]) as connection:
        if args.command == "selection":
            stores = [
                Storage(root, connection)
                for root in config.get("raw_roots", [os.environ["RAIL_RAW_ROOT"]])
            ]
            result = validate_selection(
                load_json(path), connection=connection, storage=stores
            )
        else:
            requirements = load_json(config["requirements_path"])
            result = freeze_manifest(
                load_json(path),
                requirements,
                config["truth_paths"],
                connection=connection,
                reader_revisions=config["reader_revisions"],
            )
            coverage = coverage_receipt(
                load_json(path),
                result,
                requirements,
                synthetic=config.get("synthetic", False),
            )
            args.out.parent.mkdir(parents=True, exist_ok=True)
            (args.out.parent / "coverage.json").write_text(
                json.dumps(coverage, indent=2) + "\n"
            )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return 0 if args.command == "freeze" or result["ready_for_assignment"] else 3


if __name__ == "__main__":
    raise SystemExit(main())

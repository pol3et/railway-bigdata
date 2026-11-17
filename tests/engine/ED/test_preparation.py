"""Synthetic source-selection tests; these are never independent human labels."""

import hashlib
import io
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageDraw
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from railway_engine.documents.images.render import _png
from railway_engine.evaluation.documents import preparation


def pdf_bytes(slot, *, blank=False, text_scan=False, paper="white", borderless=False):
    if slot == "SC1" and not text_scan:
        image = Image.new("RGB", (800, 1100), paper)
        if not blank:
            draw = ImageDraw.Draw(image)
            for y in range(100, 900, 30):
                draw.text((80, y), "SYNTHETIC railway scan 2022", fill="black")
        out = io.BytesIO()
        image.save(out, format="PDF", resolution=150)
        return out.getvalue()
    writer = PdfWriter()
    page = writer.add_blank_page(360, 480)
    font = writer._add_object(
        DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )
    # A real synthetic grid, with a header and explicit years, not mocked parser output.
    commands = [f"BT /F1 10 Tf 20 460 Td ({slot}) Tj ET"]
    for y, texts in [
        (400, ["Rail km", "2021", "2022"]),
        (370, ["Passenger", "12", "13"]),
        (340, ["Freight", "24", "25"]),
    ]:
        for x, text in zip((25, 125, 225), texts):
            commands.append(f"BT /F1 10 Tf {x} {y} Td ({text}) Tj ET")
    if not borderless:
        for x in (20, 120, 220, 320):
            commands.append(f"{x} 330 m {x} 420 l S")
        for y in (330, 360, 390, 420):
            commands.append(f"20 {y} m 320 {y} l S")
    for y in range(100, 280, 20):
        for x in (20, 205):
            commands.append(f"BT /F1 10 Tf {x} {y} Td (Railway report prose) Tj ET")
    stream = DecodedStreamObject()
    stream.set_data("\n".join(commands).encode())
    page[NameObject("/Contents")] = writer._add_object(stream)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


class Registry:
    """Read-only raw-register stand-in. SQL integration is tested in db/tests/ED."""

    def __init__(self):
        self.artifacts = {}
        self.fetches = {}

    def cursor(self, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, query, params):
        assert query.lstrip().startswith("SELECT")
        if "raw.fetch" in query:
            self.row = self.fetches.get(tuple(params))
        else:
            self.row = self.artifacts.get(params[0])
        return self

    def fetchone(self):
        return self.row


@pytest.fixture
def selection(tmp_path):
    from railway_engine.storage import Storage

    registry = Registry()
    store = SimpleNamespace(root=tmp_path, key=Storage.key)

    def keep(data, media, parent=None):
        sha = hashlib.sha256(data).hexdigest()
        path = tmp_path / Storage.key(sha)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        registry.artifacts[sha] = {
            "sha256": sha,
            "media_type": media,
            "byte_count": len(data),
            "source_artifact_sha": parent,
            "storage_key": Storage.key(sha),
            "artifact_class": "page_image" if parent else "document_original",
        }
        return sha, str(path)

    pages = []
    for slot, spec in preparation.SLOTS.items():
        media = "application/warc" if slot.startswith("WEB") else "application/pdf"
        url = f"https://example.invalid/{slot}"
        if media == "application/warc":
            from warcio.statusandheaders import StatusAndHeaders
            from warcio.warcwriter import WARCWriter

            out = io.BytesIO()
            writer = WARCWriter(out, gzip=False)
            record = writer.create_warc_record(
                url,
                "response",
                payload=io.BytesIO(
                    b"<html><body><form><div>Railway opening report.</div><input value='not article'></form></body></html>"
                ),
                http_headers=StatusAndHeaders(
                    "200 OK", [("Content-Type", "text/html")], protocol="HTTP/1.1"
                ),
            )
            writer.write_record(record)
            data = out.getvalue()
            preview = Image.new("RGB", (360, 480), "white")
            ImageDraw.Draw(preview).text((10, 10), slot, fill="black")
            image = _png(preview)
        else:
            data = pdf_bytes(slot)
            with pdfium.PdfDocument(data) as pdf:
                page = pdf[0]
                bitmap = page.render(
                    scale=150 / 72, fill_color=(255, 255, 255, 255), draw_annots=True
                )
                image = _png(bitmap.to_pil().convert("RGB"))
                bitmap.close()
                page.close()
        sha, source = keep(data, media)
        image_sha, view = keep(image, "image/png", sha)
        captured = "2026-11-16T00:00:00+00:00"
        registry.fetches[(sha, url, captured)] = {"id": "synthetic-fetch"}
        gold = {
            "page_id": slot,
            "artifact_sha256": sha,
            "page_no": 1,
            "language": spec["languages"][0],
            "page_kind": spec["kinds"][0],
            "pool": "dev",
            "image_sha_view": image_sha,
            "regions": [],
            "cells": [],
            "reading_order": [],
            "human_confirmed": False,
            "confirmed_by": None,
            "confirmed_at": None,
            "revision": 1,
        }
        pages.append(
            {
                "slot": slot,
                "gold": gold,
                "image_path": view,
                "source_path": source,
                "media_type": media,
                "source_url": url,
                "captured_at": captured,
                "publisher_family": "synthetic",
                "source_inspection": {
                    "artifact_sha256": sha,
                    "page_no": 1,
                    "image_sha_view": image_sha,
                    "raster_text": slot == "SC1",
                    "multi_column": slot == "EN2",
                    "chart": slot == "CH1",
                    "numeric_table": slot in {"DE1", "HU1", "HU2", "EN1"},
                    "note": "Synthetic source fixture, not human truth",
                },
            }
        )
    return {"pages": pages}, registry, store


def check(selection):
    value, connection, storage = selection
    return preparation.validate_selection(value, connection=connection, storage=storage)


def test_u1_ten_slots_eight_pdfs_two_native_controls(selection):
    before = deepcopy(selection[0])
    result = check(selection)
    assert result["ready_for_assignment"] is True
    assert result["coverage"] == {
        "target": 10,
        "selected": 10,
        "pdf_targets": 8,
        "native_controls": 2,
        "missing_slots": [],
    }
    assert selection[0] == before
    assert not any(p["gold"]["human_confirmed"] for p in result["pages"])


@pytest.mark.parametrize("missing", [list(range(10)), [2]])
def test_u2_missing_slots_are_explicit(selection, missing):
    selection[0]["pages"] = [
        p for n, p in enumerate(selection[0]["pages"]) if n not in missing
    ]
    result = check(selection)
    assert not result["ready_for_assignment"]
    assert result["coverage"]["target"] == 10
    assert len(result["coverage"]["missing_slots"]) == len(missing)


@pytest.mark.parametrize(
    "mutation",
    [
        "hash",
        "page",
        "image",
        "unregistered",
        "capture",
        "duplicate",
        "chart_as_table",
        "chart_with_table_kind",
        "image_parent",
        "wrong_language",
        "relative_path",
        "oversized",
        "missing_visual_check",
    ],
)
def test_u3_identity_and_source_predicates_refuse(selection, mutation):
    value, registry, _ = selection
    entry = value["pages"][0]
    if mutation == "hash":
        Path(entry["source_path"]).write_bytes(b"changed")
    elif mutation == "page":
        entry["gold"]["page_no"] = 2
    elif mutation == "image":
        Path(entry["image_path"]).write_bytes(b"changed")
    elif mutation == "unregistered":
        registry.artifacts.pop(entry["gold"]["artifact_sha256"])
    elif mutation == "capture":
        entry["captured_at"] = "2020-01-01T00:00:00Z"
    elif mutation == "duplicate":
        value["pages"].append(deepcopy(entry))
    elif mutation == "chart_as_table":
        entry["gold"]["page_kind"] = "mixed"
    elif mutation == "chart_with_table_kind":
        entry["source_inspection"]["numeric_table"] = False
    elif mutation == "image_parent":
        registry.artifacts[entry["gold"]["image_sha_view"]]["source_artifact_sha"] = (
            "f" * 64
        )
    elif mutation == "wrong_language":
        entry["gold"]["language"] = "hu"
    elif mutation == "relative_path":
        entry["source_path"] = "relative.pdf"
    elif mutation == "oversized":
        registry.artifacts[entry["gold"]["artifact_sha256"]]["byte_count"] = 100_000_001
    elif mutation == "missing_visual_check":
        next(p for p in value["pages"] if p["slot"] == "SC1").pop("source_inspection")
    result = check(selection)
    assert not result["ready_for_assignment"]
    assert result["unresolved"]


@pytest.mark.parametrize("blank,text_scan", [(True, False), (False, True)])
def test_u4_blank_or_text_backed_scan_is_rejected(blank, text_scan):
    with pytest.raises(ValueError):
        preparation.inspect_pdf_page(
            pdf_bytes("SC1", blank=blank, text_scan=text_scan), 1, "SC1"
        )


def test_u4_aged_paper_is_not_treated_as_solid_ink():
    details = preparation.inspect_pdf_page(
        pdf_bytes("SC1", paper=(185, 170, 135)), 1, "SC1"
    )
    assert details["text_characters"] == 0
    assert details["raster_share"] > 0.9
    with pytest.raises(ValueError, match="blank"):
        preparation.inspect_pdf_page(
            pdf_bytes("SC1", blank=True, paper=(185, 170, 135)), 1, "SC1"
        )


def test_header_rules_are_not_required_on_every_table_row():
    result = preparation.inspect_pdf_page(pdf_bytes("HU1", borderless=True), 1, "HU1")
    assert result["numeric_tables"] > 0


def test_wrong_physical_image_even_with_valid_parent(selection):
    value, registry, _storage = selection
    first, second = value["pages"][:2]
    first["gold"]["image_sha_view"] = second["gold"]["image_sha_view"]
    first["image_path"] = second["image_path"]
    registry.artifacts[first["gold"]["image_sha_view"]]["source_artifact_sha"] = first[
        "gold"
    ]["artifact_sha256"]
    assert not check(selection)["ready_for_assignment"]


def test_u8_selection_is_not_confirmation_and_strips_annotations(selection):
    entry = selection[0]["pages"][0]
    entry["gold"].update(
        human_confirmed=True,
        confirmed_by="00000000-0000-0000-0000-000000000001",
        confirmed_at="2026-11-16T00:00:00Z",
    )
    result = check(selection)
    assert result["ready_for_assignment"]
    assert not result["pages"][0]["gold"]["human_confirmed"]
    assert result["pages"][0]["gold"]["confirmed_by"] is None


def test_registered_originals_can_stay_in_their_retained_roots(selection, tmp_path):
    value, registry, first_store = selection
    second_root = tmp_path / "retained"
    second_root.mkdir()
    entry = value["pages"][0]
    sha = entry["gold"]["artifact_sha256"]
    old = Path(entry["source_path"])
    destination = second_root / first_store.key(sha)
    destination.parent.mkdir(parents=True)
    old.rename(destination)
    entry["source_path"] = str(destination)
    second_store = SimpleNamespace(root=second_root, key=first_store.key)
    result = preparation.validate_selection(
        value, connection=registry, storage=[first_store, second_store]
    )
    assert result["ready_for_assignment"]


@pytest.fixture
def frozen_inputs(selection, tmp_path):
    import json
    from contextlib import contextmanager
    from uuid import uuid4

    from labelling.build_pages import canonical_hash
    from railway_engine.evaluation.documents.labels import bundle

    value, _, _ = selection
    assignee = str(uuid4())
    issued = bundle(value, assignee, tmp_path / "issued")
    pages_dir = tmp_path / "returns"
    pages_dir.mkdir()
    labels = []
    for item in issued["items"]:
        gold = deepcopy(item["payload"]["data"])
        gold.update(
            human_confirmed=True,
            confirmed_by=assignee,
            confirmed_at="2026-11-16T00:00:00Z",
        )
        (pages_dir / (item["item_id"] + ".json")).write_text(json.dumps(gold))
        labels.append(
            {
                "item_id": item["item_id"],
                "revision": 1,
                "label": "confirmed",
                "unsure_reason": None,
                "related_kind": None,
                "note": "SYNTHETIC",
                "evidence_opened": [],
                "time_spent_ms": 1,
                "blind": True,
                "confirmation": "correct",
                "human_confirmed": True,
                "annotation_sha256": canonical_hash(gold),
            }
        )
    returned = {
        "schema_version": "railway-label-return-v1",
        "bundle_sha256": issued["bundle_sha256"],
        "labeller": assignee,
        "exported_utc": "2026-11-16T00:00:00Z",
        "sessions": [
            {"kind": "pages", "input_sha256": issued["bundle_sha256"], "labels": labels}
        ],
        "conflicts": [],
    }
    path = tmp_path / "return.json"
    path.write_text(json.dumps(returned))
    reading = str(uuid4())

    class Snapshot:
        def __init__(self):
            self.active = [reading]
            self.matches = [reading]
            self.commands = []

        @contextmanager
        def transaction(self):
            yield self

        def execute(self, query, params=()):
            self.commands.append(query)
            if "agent_v.document_readings" in query:
                self.rows = [(r,) for r in self.active]
            elif "doc.document" in query:
                self.rows = [(r,) for r in self.matches]
            elif "doc.passage" in query:
                self.rows = [(str(i),) for i in params[0]]
            else:
                self.rows = []
            return self

        def fetchall(self):
            return self.rows

    return (
        value,
        {"pages": {}, "numeric_questions": [], "passage_questions": []},
        {
            "bundle_path": str(tmp_path / "issued/assignment.json"),
            "return_path": str(path),
            "pages_dir": str(pages_dir),
        },
        Snapshot(),
        {"text_layer": "synthetic/1", "structural": "synthetic/2"},
    )


def test_u9_freeze_replays_truth_and_pins_a_consistent_primary_corpus(frozen_inputs):
    value, requirements, truth, db, revisions = frozen_inputs
    manifest = preparation.freeze_manifest(
        value, requirements, truth, connection=db, reader_revisions=revisions
    )
    assert manifest["release_reader"] == "structural"
    assert len(manifest["pages"]) == 10
    assert manifest["corpus_reading_ids"] == db.active
    assert manifest["truth"]["intake_sha256"]
    assert "slot" not in manifest["pages"][0]
    assert db.commands[0] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
    assert preparation.freeze_manifest(
        value, requirements, truth, connection=db, reader_revisions=revisions
    ) == manifest


def test_snippet_freeze_and_validation_bind_sampled_mode(frozen_inputs, tmp_path):
    import json
    from labelling.build_pages import canonical_hash
    from railway_engine.evaluation.documents import cli, snippets
    from tests.engine.ED.test_snippets import typed_export

    value, requirements, truth, db, revisions = frozen_inputs
    # The reader handoff requires UTC's canonical Z spelling.
    for entry in value["pages"]:
        entry["captured_at"] = entry["captured_at"].replace("+00:00", "Z")
    issued = json.loads(Path(truth["bundle_path"]).read_text())
    for item in issued["items"]:
        item["payload"]["data"]["regions"] = [dict(id="sample", kind="text", bbox_norm=[0, 0, .2, .2], text="")]
        item["payload_sha256"] = canonical_hash(item["payload"])
    issued.pop("bundle_sha256")
    issued["bundle_sha256"] = canonical_hash(issued)
    Path(truth["bundle_path"]).write_text(json.dumps(issued))
    Path(truth["return_path"]).write_text(json.dumps(typed_export(issued, {})))
    manifest = preparation.freeze_manifest(value, requirements, truth, connection=db,
                                           reader_revisions=revisions)
    accepted = cli.validate_manifest(manifest)
    assert len(manifest["pages"]) == 1
    assert accepted["sampler"] == snippets.SAMPLER
    assert manifest["truth"]["intake_sha256"] == canonical_hash(accepted)
    assert preparation.coverage_receipt(value, manifest, requirements)["measurement_mode"] == snippets.SAMPLER
    from time import monotonic
    from railway_engine.evaluation.documents import reporting, runner
    from railway_engine.evaluation.documents.readers import TextLayerReader

    class ScriptedStructural:
        revision = "synthetic"
        def read(self, data, selected, *, deadline):
            return dict(cells=[], regions=manifest["pages"][0]["gold"]["regions"],
                        status="accepted", retention="original_bytes")

    report = runner.compare(manifest, {"text_layer": TextLayerReader(), "structural": ScriptedStructural()},
                            deadline=monotonic()+10, cancel=lambda: False)
    output = tmp_path / "snippet-system"
    cli.write_report(output, manifest, report, synthetic=True)
    coverage = preparation.coverage_receipt(value, manifest, requirements, synthetic=True)
    receipt = reporting.summarize(output, coverage, [], {}, {"questions": []})
    assert report["recommendation"] == "structural"
    assert receipt["by_reader_language"]["structural"]["de"]["snippets_found"]["numerator"] == 1
    assert receipt["native_control_denominator"]["denominator"] == 2
    assert not receipt["release_qualified"] and not receipt["measurement_complete"]


@pytest.mark.parametrize(
    "matches",
    [
        [],
        [
            "00000000-0000-0000-0000-000000000001",
            "00000000-0000-0000-0000-000000000002",
        ],
    ],
)
def test_u10_incomplete_or_ambiguous_publication_refuses(frozen_inputs, matches):
    value, requirements, truth, db, revisions = frozen_inputs
    db.matches = matches
    with pytest.raises(ValueError, match="primary"):
        preparation.freeze_manifest(
            value, requirements, truth, connection=db, reader_revisions=revisions
        )


def test_freeze_refuses_missing_required_cells_and_reader_changes(frozen_inputs):
    value, requirements, truth, db, revisions = frozen_inputs
    requirements["pages"]["DE1"] = {
        "required_facts": [{"id": "required", "cell_index": 0}]
    }
    with pytest.raises(ValueError, match="fact"):
        preparation.freeze_manifest(
            value, requirements, truth, connection=db, reader_revisions=revisions
        )


def test_synthetic_system_driver_runs_both_readers_and_preserves_failed_gate(
    frozen_inputs, tmp_path
):
    import importlib.util
    import json
    from time import monotonic

    from railway_engine.evaluation.documents.cli import write_report
    from railway_engine.evaluation.documents.readers import TextLayerReader
    from railway_engine.evaluation.documents.runner import compare

    value, requirements, truth, db, revisions = frozen_inputs
    selection_path = tmp_path / "selection.json"
    selection_path.write_text(json.dumps(value))
    req_path = tmp_path / "requirements.json"
    req_path.write_text(json.dumps(requirements))
    spec = importlib.util.spec_from_file_location(
        "qualification_system", Path(__file__).with_name("qualification_system.py")
    )
    driver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(driver)
    calls = []

    class SyntheticStructural:
        revision = "synthetic/no-model"

        def read(self, data, page, *, deadline):
            calls.append(page["page_no"])
            raise RuntimeError("SYNTHETIC structural failure")

    def execute(path, out):
        manifest = json.loads(path.read_text())
        report = compare(
            manifest,
            {"text_layer": TextLayerReader(), "structural": SyntheticStructural()},
            deadline=monotonic() + 30,
            cancel=lambda: False,
        )
        write_report(out, manifest, report)
        return 2, None

    output = tmp_path / "system"
    result = driver.run(
        {
            "selection_path": str(selection_path),
            "requirements_path": str(req_path),
            "truth_paths": truth,
            "reader_revisions": revisions,
            "synthetic": True,
        },
        output,
        connection=db,
        execute_comparison=execute,
        read_scan=lambda e: {"status": "failed", "words": [], "mean_conf": None},
    )
    assert result == 2
    receipt = json.loads((output / "receipt.json").read_text())
    assert receipt["status"] == "synthetic" and receipt["attempted_pairs"] == 8
    assert not receipt["measurement_complete"] and not receipt["release_qualified"]
    assert len(calls) == 8
    assert {
        "controls.json",
        "prose-retrieval.json",
        "gate.json",
        "coverage.json",
        "receipt.json",
    } <= {p.name for p in output.iterdir()}

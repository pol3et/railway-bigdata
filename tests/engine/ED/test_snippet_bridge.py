"""Bridge invariants; synthetic fixtures are never release evidence."""

import hashlib
import json
from time import monotonic

import pytest

from railway_engine.evaluation.documents import cli, runner, snippets
from tests.engine.ED.test_metrics import page, prediction
from tests.engine.ED.test_snippets import issued_and_selection, page_image, typed_export


def inputs(tmp_path):
    source = tmp_path / "source.pdf"
    source.write_bytes(b"SYNTHETIC reader input")
    gold = page()
    gold.update(human_confirmed=True, confirmed_by="fixture", confirmed_at="fixture",
                artifact_sha256=hashlib.sha256(source.read_bytes()).hexdigest(), page_no=1)
    return {"pages": [{"gold": gold, "source_path": str(source)}],
            "release_reader": "structural"}


class Reader:
    revision = "synthetic"

    def __init__(self, fail=False, empty=False):
        self.fail, self.empty = fail, empty

    def read(self, data, selected, *, deadline):
        if self.fail:
            raise RuntimeError("synthetic failure")
        return dict(cells=[], regions=[]) if self.empty else prediction()


@pytest.mark.parametrize("failed", [False, True])
def test_snippet_runner_uses_sampled_scores_and_never_complete_tables(tmp_path, failed):
    result = runner.compare(inputs(tmp_path), {"text_layer": Reader(empty=True),
                            "structural": Reader(fail=failed)},
                            sampler=snippets.SAMPLER, deadline=monotonic() + 5,
                            cancel=lambda: False)
    assert result["measurement_mode"] == snippets.SAMPLER
    assert not result["answer_path_qualified"]
    assert result["complete_tables"] == "not measured"
    assert result["recommendation"] == ("insufficient_support" if failed else "structural")
    assert result["rows"][0]["metrics"]["snippets_found"]["denominator"] == 1
    assert "usable_tables" not in result["rows"][0]["metrics"]
    cli.write_report(tmp_path / "report", {}, result)
    text = (tmp_path / "report/report.md").read_text()
    assert "not measured" in text and "T61" in text and "DE1 Table 2" in text


def test_freeze_replay_preserves_snippet_mode_and_rejects_changed_boxes(issued_and_selection, tmp_path):
    issued, _ = issued_and_selection
    exported = typed_export(issued, {})
    bundle = tmp_path / "bundle.json"
    returned = tmp_path / "export.json"
    bundle.write_text(json.dumps(issued))
    returned.write_text(json.dumps(exported))
    paths = dict(bundle_path=str(bundle), return_path=str(returned), pages_dir=str(tmp_path))
    accepted = cli.replay_truth(paths)
    assert accepted["sampler"] == snippets.SAMPLER
    assert accepted == snippets.unpack_snippet_export(issued, exported)
    exported["pages"][issued["items"][0]["item_id"]]["regions"][0]["bbox_norm"] = [0, 0, 1, 1]
    returned.write_text(json.dumps(exported))
    with pytest.raises(ValueError, match="box changed"):
        cli.replay_truth(paths)


def test_runner_discovers_mode_from_frozen_truth(tmp_path, monkeypatch):
    manifest = inputs(tmp_path)
    manifest["truth"] = {"test": "validated separately"}
    monkeypatch.setattr(cli, "replay_truth", lambda paths: {"sampler": snippets.SAMPLER})
    result = runner.compare(manifest, {"text_layer": Reader(), "structural": Reader()},
                            deadline=monotonic() + 5, cancel=lambda: False)
    assert result["measurement_mode"] == snippets.SAMPLER


def test_unknown_sampler_refuses(tmp_path):
    with pytest.raises(ValueError, match="sampler"):
        runner.compare(inputs(tmp_path), {}, sampler="unknown", deadline=monotonic()+5,
                       cancel=lambda: False)


def test_native_controls_never_call_pdf_readers_or_count_as_pairs(tmp_path, monkeypatch):
    from railway_engine.evaluation.documents import reporting
    manifest = inputs(tmp_path)
    manifest["pages"][0]["media_type"] = "application/warc"
    seen = []
    def control(entry, *, sampled):
        seen.append(sampled)
        return {"page_id": entry["gold"]["page_id"], "attempted": True}
    monkeypatch.setattr(reporting, "native_control", control)
    result = runner.compare(manifest, {"text_layer": Reader(), "structural": Reader()},
                            sampler=snippets.SAMPLER, deadline=monotonic()+5, cancel=lambda: False)
    assert seen == [True]
    assert result["paired"] == 0 and result["rows"] == []
    assert len(result["native_controls"]) == 1


def test_all_unreadable_has_no_recommendation_support(tmp_path):
    manifest = inputs(tmp_path)
    manifest["pages"][0]["gold"].update(regions=[], cells=[])
    result = runner.compare(manifest, {"text_layer": Reader(), "structural": Reader()},
                            sampler=snippets.SAMPLER, deadline=monotonic()+5, cancel=lambda: False)
    assert result["recommendation"] == "insufficient_support"
    assert result["rows"][0]["metrics"]["snippets_found"]["value"] is None


def test_legacy_archive_cannot_silently_treat_snippets_as_full_pages(issued_and_selection, tmp_path):
    issued, _ = issued_and_selection
    exported = typed_export(issued, {})
    (tmp_path / "bundle.json").write_text(json.dumps(issued))
    (tmp_path / "return.json").write_text(json.dumps(exported["labels"]))
    with pytest.raises(ValueError, match="snippet export"):
        cli.replay_truth(dict(bundle_path=str(tmp_path / "bundle.json"),
                              return_path=str(tmp_path / "return.json"), pages_dir=str(tmp_path)))

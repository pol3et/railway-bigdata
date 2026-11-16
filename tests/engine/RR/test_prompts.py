"""Unused prompts cannot silently become model instructions."""
import pytest

from railway_engine.runtime.routing import service
from railway_engine.runtime.prompts import load_prompt


def test_router_rejects_prompt_marked_unused(tmp_path, monkeypatch):
    prompts = tmp_path / "config/prompts"
    prompts.mkdir(parents=True)
    (prompts / "router.md").write_text(
        "# UNUSED: replaced by fixed routing in code.\nOld router instructions.\n"
    )
    monkeypatch.setattr(service, "ROOT", tmp_path)

    with pytest.raises(ValueError, match="[Uu]nused"):
        service.router_messages("Compare railway traffic", task=None, selection=[])


@pytest.mark.parametrize("name", ["router.md", "final.md"])
def test_archived_runtime_prompt_is_rejected(name):
    with pytest.raises(ValueError, match="Unused prompt"):
        load_prompt(service.ROOT / "config/prompts" / name)


def test_unused_marker_applies_to_any_prompt_filename(tmp_path):
    prompt = tmp_path / "analyst.md"
    prompt.write_text("# UNUSED: replaced by another role.\nOld instructions.\n")
    with pytest.raises(ValueError, match="Unused prompt"):
        load_prompt(prompt)


def test_active_prompt_is_loaded_without_rewriting(tmp_path):
    prompt = tmp_path / "active.md"
    text = "Active instructions.\n# UNUSED: quoted text below the header.\n"
    prompt.write_text(text)
    assert load_prompt(prompt) == text

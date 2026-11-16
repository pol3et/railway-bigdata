"""Canonical schema and exact Unicode span boundaries."""

import pytest

from railway_engine.evaluation.arms.lexical.prompt import definition, resolve_answer
from railway_engine.runtime.loop.service import definitions

from .conftest import answer, window


def test_schema_is_unmodified():
    original = next(t for t in definitions() if t["name"] == "final_answer")
    assert definition()["parameters"] == original["parameters"]


@pytest.mark.parametrize("start,end", [(2, 3), (4, 6), (0, 6)])
def test_unicode_codepoint_spans(start, end):
    p = window()
    a = answer(p)
    a["claims"][0]["quote_refs"][0].update(start=start, end=end)
    assert resolve_answer(a, [p])["claims"][0]["text"] == p["text"][start:end]


def test_no_second_substitution_inside_source():
    p = window(text="{q2} source")
    a = answer(p)
    assert resolve_answer(a, [p])["claims"][0]["text"] == "{q2} source"


def test_placeholder_punctuation_is_not_an_extra_fact():
    p = window()
    a = answer(p)
    a["claims"][0]["text"] = "{q1} {q1}"
    assert resolve_answer(a, [p])["claims"][0]["text"] == p["text"] + " " + p["text"]

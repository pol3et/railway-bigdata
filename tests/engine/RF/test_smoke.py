import json


def test_controlled_smoke_writes_reviewable_evidence(tmp_path):
    from .smoke import main
    assert main(["controlled", "--output", str(tmp_path)]) == 0
    report = json.loads((tmp_path / "controlled-window.json").read_text())
    assert report["origin"] == "recorded fixture replay; synthetic metadata and freight; no live HTTP"
    assert report["live_windows_proven"] == 0
    assert report["checks"] and all(report["checks"].values())
    assert len(report["parse_payloads"]) == 3
    assert report["review_dependent_corpus_cap"] == 0
    assert (tmp_path / "events.jsonl").read_text()


def test_python_sockets_are_blocked():
    import socket
    import pytest
    with pytest.raises(AssertionError, match="forbid"):
        socket.create_connection(("example.org", 443))

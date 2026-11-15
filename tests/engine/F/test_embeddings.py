import socket

import pytest


def test_local_model_offline_multilingual(real_embedder, monkeypatch):
    def denied(*args, **kwargs):
        raise AssertionError("embedding attempted network access")

    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket, "create_connection", denied)
    vectors = real_embedder.encode(
        [
            "The railway construction cost exceeded its budget.",
            "Die Baukosten der Eisenbahn überstiegen das Budget.",
            "A vasút építési költsége meghaladta a költségvetést.",
            "The weather forecast says rain and snow tomorrow.",
        ]
    )
    assert all(len(v) == 1024 for v in vectors)
    dot = lambda a, b: sum(x * y for x, y in zip(a, b, strict=True))
    assert dot(vectors[0], vectors[1]) > dot(vectors[0], vectors[3])
    assert dot(vectors[0], vectors[2]) > dot(vectors[0], vectors[3])
    assert all(abs(dot(v, v) - 1) < 1e-5 for v in vectors)


def test_local_revision_is_required(tmp_path):
    from railway_engine.documents.search.embeddings import LocalEmbedder

    (tmp_path / "offline-assets.json").write_text(
        '{"models":{"bge-m3":{"revision":"main","files":{}}}}'
    )
    with pytest.raises(ValueError, match="revision"):
        LocalEmbedder(tmp_path)


def test_no_silent_token_truncation(real_embedder, monkeypatch):
    from types import SimpleNamespace

    from transformers import AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(
        str(real_embedder.root / "bge-m3"), local_files_only=True
    )

    def denied(*args, **kwargs):
        raise AssertionError("oversize input reached inference")

    monkeypatch.setattr(
        real_embedder,
        "_encoder",
        SimpleNamespace(tokenizer=tokenizer, max_seq_length=8192, encode=denied),
    )
    with pytest.raises(ValueError, match="token limit"):
        real_embedder.encode(["railway " * 9000])

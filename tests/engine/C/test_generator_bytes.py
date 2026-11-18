"""Generated wire contracts keep the UTF-8/LF bytes used by published pins."""
import importlib.util
from pathlib import Path
import sys


def test_generator_writes_platform_independent_contract_bytes(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[3]
    spec = importlib.util.spec_from_file_location("contract_byte_generation", root/"contracts/generate.py")
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)
    content = '{\n  "title": "Vasúti közlekedés — Österreich"\n}\n'
    monkeypatch.setattr(generator, "ROOT", tmp_path)
    monkeypatch.setattr(generator, "outputs", lambda target: {"wire.schema.json": content})
    monkeypatch.setattr(sys, "argv", ["generate.py"])

    assert generator.main() == 0
    assert (tmp_path/"wire.schema.json").read_bytes() == content.encode("utf-8")

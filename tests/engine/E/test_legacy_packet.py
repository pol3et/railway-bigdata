"""Operator packets retain an actual conversion and never silently replace it."""
from pathlib import Path

import pytest

from .test_legacy_preparation import control


def test_packet_preserves_both_files_and_exact_conversion_recipe(tmp_path):
    from railway_engine.documents.legacy.packet import write_packet, read_packet
    raw, conversion, _ = control("doc")
    target = tmp_path / "packet"
    write_packet(target, raw, conversion)
    original, repeated = read_packet(target)
    assert original == raw and repeated == conversion
    with pytest.raises(ValueError, match="legacy_packet_exists"):
        write_packet(target, raw, conversion)
    assert read_packet(target) == (raw, conversion)


@pytest.mark.parametrize("file", ["original.bin", "converted.bin", "receipt.json", "manifest.json"])
def test_modified_packet_cannot_be_replayed(tmp_path, file):
    from railway_engine.documents.legacy.packet import write_packet, read_packet
    raw, conversion, _ = control("doc")
    write_packet(tmp_path / "packet", raw, conversion)
    path = tmp_path / "packet" / file
    path.write_bytes(path.read_bytes() + b"changed")
    with pytest.raises(ValueError, match="legacy_packet_"):
        read_packet(tmp_path / "packet")


def test_cli_reuses_retained_conversion_without_starting_another_converter(tmp_path, monkeypatch, capsys):
    from railway_engine.documents.legacy import cli
    from railway_engine.documents.legacy.packet import write_packet
    raw, conversion, _ = control("xls")
    original = tmp_path / "input.xls"
    original.write_bytes(raw)
    packet = tmp_path / "packet"
    write_packet(packet, raw, conversion)
    class Forbidden:
        def __init__(self, *args, **kwargs):
            raise AssertionError("A retained conversion must be reused")
    monkeypatch.setattr(cli, "LegacyConverter", Forbidden)
    arguments = ["convert", "--input", str(original), "--media-type", conversion.receipt["original_media_type"],
                 "--image", conversion.receipt["image_digest"], "--output", str(packet)]
    assert cli.main(arguments) == 0
    assert '"reused": true' in capsys.readouterr().out
    arguments[arguments.index("--image") + 1] = "sha256:" + "f" * 64
    assert cli.main(arguments) == 2
    assert "legacy_packet_request_mismatch" in capsys.readouterr().out


def test_invalid_receipt_cannot_be_saved_as_an_operator_packet(tmp_path):
    from copy import deepcopy
    from railway_engine.documents.legacy.boundary import Conversion
    from railway_engine.documents.legacy.packet import write_packet
    raw, conversion, _ = control("ppt")
    receipt = deepcopy(conversion.receipt)
    receipt["effective_strength"] = "native_verified"
    with pytest.raises(ValueError, match="legacy_packet_"):
        write_packet(tmp_path / "packet", raw, Conversion(conversion.converted, receipt))
    assert not (tmp_path / "packet").exists()

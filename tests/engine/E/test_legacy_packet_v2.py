"""Retained packets include the candidate whose native read failed."""
import pytest

from .legacy_pdf_controls import v2_control
from .legacy_pdf_controls import native_control


def test_version_two_packet_replays_all_three_byte_artifacts(tmp_path):
    from railway_engine.documents.legacy.packet import write_packet,read_packet
    original,conversion,handoff=v2_control()
    target=tmp_path/"packet"
    manifest=write_packet(target,original,conversion)
    assert manifest["version"]=="legacy-packet/2"
    assert (target/"native_attempt.bin").read_bytes()==conversion.native_attempt
    assert read_packet(target)==(original,conversion)


def test_version_one_packets_still_replay_without_an_extra_artifact(tmp_path):
    from railway_engine.documents.legacy.packet import write_packet,read_packet
    original,conversion=native_control()
    target=tmp_path/"packet"
    assert write_packet(target,original,conversion)["version"]=="legacy-packet/1"
    assert read_packet(target)==(original,conversion)


def test_changed_native_attempt_cannot_be_accepted_by_a_packet(tmp_path):
    from railway_engine.documents.legacy.packet import write_packet,read_packet
    original,conversion,handoff=v2_control()
    target=tmp_path/"packet"
    write_packet(target,original,conversion)
    path=target/"native_attempt.bin";path.write_bytes(path.read_bytes()+b"changed")
    with pytest.raises(ValueError,match="legacy_packet_"):read_packet(target)

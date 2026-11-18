"""Immutable operator packets. These are not publisher captures or DB imports."""
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory

from railway_engine.documents.legacy.boundary import Conversion, MAX_BYTES, POLICY, classify, sha


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def pinned_image(value):
    return isinstance(value, str) and re.fullmatch(r"(?:[a-zA-Z0-9./:_-]+@)?sha256:[0-9a-f]{64}", value) is not None


def read_file(path, maximum):
    path = Path(path)
    try:
        if path.is_symlink():
            raise ValueError("legacy_packet_file")
        with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) |
                               getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= maximum:
                raise ValueError("legacy_packet_size")
            data = stream.read(maximum + 1)
        if not 0 < len(data) <= maximum:
            raise ValueError("legacy_packet_size")
        return data
    except OSError:
        raise ValueError("legacy_packet_file") from None


def validate_conversion(original, conversion):
    receipt = conversion.receipt
    if isinstance(receipt,dict) and receipt.get("version")=="legacy-conversion/2":
        from .reader_conversion import validate_reader_fallback
        return validate_reader_fallback(original,conversion)
    if getattr(conversion,"native_attempt",None) is not None:
        raise ValueError("legacy_packet_receipt")
    fields = {"version", "original_sha256", "converted_sha256", "converted_media_type", "converter_version",
              "mode", "native_failure", "original_media_type", "image_digest", "policy", "effective_strength", "numeric_eligibility"}
    if (not isinstance(receipt, dict) or set(receipt) != fields or receipt["version"] != "legacy-conversion/1"
            or receipt["original_sha256"] != sha(original) or receipt["converted_sha256"] != sha(conversion.converted)
            or not 0 < len(conversion.converted) <= MAX_BYTES or not pinned_image(receipt["image_digest"])
            or receipt["policy"] != POLICY or receipt["effective_strength"] != "text_layer_unchecked"
            or receipt["numeric_eligibility"] != "unqualified"
            or not isinstance(receipt["converter_version"], str) or not receipt["converter_version"].startswith("LibreOffice ")
            or len(receipt["converter_version"]) > 200):
        raise ValueError("legacy_packet_receipt")
    try:
        extension, target, mime, _ = classify(original, receipt["original_media_type"])
        if receipt["mode"] == "native" and receipt["native_failure"] is None and receipt["converted_media_type"] == mime:
            from railway_engine.documents.native.admission import admit
            admit(conversion.converted, mime)
        elif (receipt["mode"] == "pdf_fallback" and receipt["native_failure"] == "native_conversion_failed"
              and receipt["converted_media_type"] == "application/pdf"):
            # Packet inspection verifies identity/signature only. The bounded
            # PDF child performs actual parsing before any publication.
            if not conversion.converted.startswith(b"%PDF-") or b"%%EOF" not in conversion.converted[-1024:]:
                raise ValueError()
        else:
            raise ValueError()
    except Exception:
        raise ValueError("legacy_packet_conversion") from None


def write_packet(directory, original, conversion):
    validate_conversion(original, conversion)
    directory = Path(directory).absolute()
    if directory.exists() or directory.is_symlink():
        raise ValueError("legacy_packet_exists")
    directory.parent.mkdir(parents=True, exist_ok=True)
    receipt = canonical(conversion.receipt)
    v2=conversion.receipt["version"]=="legacy-conversion/2"
    body = dict(version="legacy-packet/2" if v2 else "legacy-packet/1", original_sha256=sha(original),
                converted_sha256=sha(conversion.converted), receipt_sha256=sha(receipt))
    if v2:body["native_attempt_sha256"]=sha(conversion.native_attempt)
    with TemporaryDirectory(prefix=".legacy-packet-", dir=directory.parent) as temporary:
        root = Path(temporary).resolve()
        if root.parent != directory.parent.resolve():
            raise ValueError("legacy_packet_directory")
        files=[("original.bin", original), ("converted.bin", conversion.converted),
               ("receipt.json", receipt), ("manifest.json", canonical(body))]
        if v2:files.append(("native_attempt.bin",conversion.native_attempt))
        for name, data in files:
            with (root / name).open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        root.rename(directory)
    return body


def read_packet(directory):
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("legacy_packet_directory")
    try:
        body = json.loads(read_file(directory / "manifest.json", 4096))
        v2=body.get("version")=="legacy-packet/2"
        expected={"version","original_sha256","converted_sha256","receipt_sha256"}
        if v2:expected.add("native_attempt_sha256")
        if set(body)!=expected or body["version"] not in {"legacy-packet/1","legacy-packet/2"}:
            raise ValueError()
        original = read_file(directory / "original.bin", MAX_BYTES)
        converted = read_file(directory / "converted.bin", MAX_BYTES)
        receipt = read_file(directory / "receipt.json", 16384)
        if (sha(original) != body["original_sha256"] or sha(converted) != body["converted_sha256"]
                or sha(receipt) != body["receipt_sha256"]):
            raise ValueError()
        metadata=json.loads(receipt)
        if metadata.get("version")!=("legacy-conversion/2" if v2 else "legacy-conversion/1"):
            raise ValueError()
        if v2:
            from .reader_conversion import ReaderFallbackConversion
            native=read_file(directory/"native_attempt.bin",MAX_BYTES)
            if sha(native)!=body["native_attempt_sha256"]:raise ValueError()
            conversion=ReaderFallbackConversion(converted,metadata,native)
        else:conversion=Conversion(converted,metadata)
        validate_conversion(original, conversion)
        return original, conversion
    except (ValueError, TypeError, KeyError):
        raise ValueError("legacy_packet_integrity") from None

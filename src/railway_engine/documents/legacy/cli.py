"""Operator conversion/inspection and explicit queue intake; no model calls."""
import argparse
import json
import os
from pathlib import Path
import psycopg

from .boundary import MAX_BYTES, FORMATS, sha
from .operator_converter import OperatorConverter as LegacyConverter
from .packet import read_file, read_packet, write_packet, pinned_image


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    convert = commands.add_parser("convert", help="Produce or reuse one retained conversion packet")
    convert.add_argument("--input", type=Path, required=True)
    convert.add_argument("--media-type", choices=tuple(FORMATS), required=True)
    convert.add_argument("--image", required=True, help="Approved, preprovisioned immutable image digest")
    convert.add_argument("--output", type=Path, required=True)
    convert.add_argument("--allow-pdf", action="store_true", help="Native-first fallback on conversion/read failure; the read probe requires Linux")
    inspect = commands.add_parser("inspect", help="Verify packet bytes; does not publish or assert original text fidelity")
    inspect.add_argument("--packet", type=Path, required=True)
    queue=commands.add_parser("queue",help="Retain derived bytes and queue parsing of an already captured original")
    queue.add_argument("--packet",type=Path,required=True)
    queue.add_argument("--handoff",type=Path,required=True)
    queue.add_argument("--raw-root",type=Path,required=True)
    args = parser.parse_args(argv)
    try:
        reused = False
        if args.command=="queue":
            if os.environ.get("RAIL_LEGACY_FORMATS_ENABLED")!="1":
                raise ValueError("legacy_routing_disabled")
            from railway_engine.jobs import Jobs
            from railway_engine.storage import Storage
            from .jobs import read_config
            from .intake import queue_retained
            original,result=read_packet(args.packet)
            handoff=json.loads(read_file(args.handoff,65536))
            config=read_config()
            jobs=Jobs(os.environ["RAIL_LEGACY_INTAKE_DATABASE_URL"])
            with jobs.connection() as db,db.transaction():
                queued=queue_retained(jobs,Storage(args.raw_root,db),handoff,original,result,config,connection=db)
            print(json.dumps(dict(queued=queued,published=False),default=str))
            return 0
        if args.command == "inspect":
            original, result = read_packet(args.packet)
        else:
            if not pinned_image(args.image):
                raise ValueError("legacy_image_must_be_pinned")
            original = read_file(args.input, MAX_BYTES)
            if args.output.exists() or args.output.is_symlink():
                retained, result = read_packet(args.output)
                if (retained != original or result.receipt["original_media_type"] != args.media_type
                        or result.receipt["image_digest"] != args.image
                        or (result.receipt["mode"] == "pdf_fallback" and not args.allow_pdf)):
                    raise ValueError("legacy_packet_request_mismatch")
                reused = True
            else:
                result = LegacyConverter(args.image, output_root=args.output.parent / "converter-scratch").convert(
                    original, args.media_type, allow_pdf=args.allow_pdf)
                write_packet(args.output, original, result)
        print(json.dumps(dict(original_sha256=sha(original), converted_sha256=sha(result.converted),
                              receipt=result.receipt, reused=reused, published=False), ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, psycopg.Error) as exc:
        code = str(exc) if isinstance(exc, ValueError) and str(exc).startswith("legacy_") else "legacy_operator_failed"
        print(json.dumps(dict(status="unavailable", code=code)))
        return 2

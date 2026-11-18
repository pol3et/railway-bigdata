"""Replay actual owned LibreOffice PDF packets in the bounded Linux test image."""
import json
import hashlib
from pathlib import Path,PurePosixPath
import sys


def check_sources(inventory,checkout):
    checkout=Path(checkout).resolve()
    for name,expected in inventory.items():
        part=PurePosixPath(name)
        if not name or "\\" in name or part.is_absolute() or ".." in part.parts:
            raise ValueError("qualification_source_binding")
        path=(checkout/part).resolve()
        if (not path.is_relative_to(checkout) or not path.is_file()
            or hashlib.sha256(path.read_bytes()).hexdigest()!=expected):
            raise ValueError("qualification_source_binding")


def oracle_text_seen(reference,quotes):
    # Layout whitespace is irrelevant to this independent text-presence oracle.
    # The underlying stored passages and PDF span replay remain byte-exact.
    return " ".join(reference.split()) in " ".join("\n".join(quotes).split())


def qualify(packet_root):
    from railway_engine.documents.legacy.packet import read_packet
    from railway_engine.documents.legacy.pdf_fallback import prepare_pdf_fallback,replay_pdf_fallback
    root=Path(packet_root)
    manifest=json.loads((root/"controls.json").read_text(encoding="utf-8"))
    checkout=Path(__file__).resolve().parents[1]
    check_sources(manifest["source_hashes"],checkout)
    results=[]
    for entry in manifest["controls"]:
        if entry["format"] not in {"doc","xls","ppt"}:raise ValueError("qualification_control_format")
        result=dict(format=entry["format"],passed=False,stage="packet",model_calls=0)
        try:
            original,conversion=read_packet(root/entry["format"])
            receipt=conversion.receipt
            if (receipt["version"]!="legacy-conversion/2" or
                receipt["native_failure"]["reader_version"]!="synthetic-forced-failure/1"):
                raise ValueError("qualification_receipt_binding")
            result.update(original_sha=receipt["original_sha256"],pdf_sha=receipt["converted_sha256"],
                native_sha=receipt["native_failure"]["artifact_sha256"],stage="extraction")
            handoff=dict(artifact_sha256=receipt["original_sha256"],media_type=receipt["original_media_type"],
                source_url="https://example.invalid/owned-pdf-control."+entry["format"],captured_at="2026-11-01T00:00:00Z",
                language_hint="de",doc_type_hint="audit_report",retention="original_bytes",display="full",rights_case="R0",
                priority_class="scheduled",trigger="batch",pages=None,conversation_id=None,turn_id=None,
                context=dict(workspace_id="11111111-1111-4111-8111-111111111111",request_id="22222222-2222-4222-8222-222222222222",
                    user_id=None,conversation_id=None,agent_run_id=None,turn_id=None,root_run_id=None))
            prepared=prepare_pdf_fallback(original,handoff,conversion,"33333333-3333-4333-8333-333333333333",
                accepted_images={receipt["image_digest"]})
            result["stage"]="span_replay"
            quotes=replay_pdf_fallback(original,conversion.converted,prepared)
            result.update(observed_quotes=quotes,expected_quote=entry["expected_quote"],
                exact_quote_replayed=True,reader=prepared.source_map["pdf"]["reader"],
                converted_pages=prepared.source_map["pdf"]["page_count"],stage="oracle")
            if not oracle_text_seen(entry["expected_quote"],quotes):raise ValueError("qualification_text_oracle")
            if prepared.model["pages"] or prepared.model["tables"]:raise ValueError("qualification_geometry")
            if any(b["strength"]!="text_layer_unchecked" for b in prepared.model["blocks"]):
                raise ValueError("qualification_strength")
            result.update(passed=True,stage="complete")
        except Exception as exc:
            result.update(error_type=type(exc).__name__,
                error_code=str(exc) if isinstance(exc,ValueError) and str(exc).startswith(("qualification_","legacy_")) else "qualification_failed")
        results.append(result)
    if {r["format"] for r in results}!={"doc","xls","ppt"} or len(results)!=3:
        raise ValueError("qualification_control_set")
    return dict(qualification="Actual isolated PDF export and bounded extraction of three owned controls; native reader failure injected, not naturally observed",
        passed=all(r["passed"] for r in results),full_acceptance=False,production_enabled=False,source_hashes_matched=True,results=results)


if __name__=="__main__":
    try:
        report=qualify(sys.argv[1])
    except Exception as exc:
        code=str(exc) if isinstance(exc,ValueError) and str(exc).startswith(("qualification_","legacy_")) else "qualification_failed"
        Path(sys.argv[2]).write_text(json.dumps(dict(passed=False,error_type=type(exc).__name__,error_code=code))+"\n",encoding="utf-8")
        print(json.dumps(dict(version="legacy-error/1",code="legacy_worker_failed")))
        raise SystemExit(1)
    else:
        Path(sys.argv[2]).write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        if not report["passed"]:
            print(json.dumps(dict(version="legacy-error/1",code="legacy_worker_failed")))
            raise SystemExit(1)
        print(json.dumps(dict(passed=len(report["results"]),model_calls=0)))

"""Prepared HTML interpretation and the closed job result (no publication I/O)."""

from dataclasses import dataclass

from railway_engine.documents.parse.contracts import validate


@dataclass(frozen=True)
class PreparedNews:
    article: dict
    model: dict
    seconds: float


def parse_result(model, artifact_sha, seconds):
    """HTML has no pages, render cost or model calls; never invent them."""
    return validate("doc-model", {
        "parse_run_id": model["parse"]["parse_run_id"],
        "status": model["parse"]["status"],
        "doc_model_sha256": artifact_sha,
        "page_status": [],
        "counts": {key: len(model[key]) for key in ("blocks", "tables", "figures")},
        "text_unavailable_pages": [],
        "instruction_like_text": sum(
            "instruction_like" in block["flags"] for block in model["blocks"]
        ),
        "cost": {
            "model_calls": 0, "tokens_in": 0, "tokens_out": 0,
            "est_usd": "0", "seconds": seconds, "ledger_call_ids": [],
        },
        "flags": sorted({flag for block in model["blocks"] for flag in block["flags"]}),
    }, "ParseResult")

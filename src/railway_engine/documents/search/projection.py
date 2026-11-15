"""Exact source windows and closed C projections. Source text stays untrusted."""

from railway_engine.documents.parse.contracts import validate


class SearchError(ValueError):
    pass


def _available(p):
    return (
        p["display"] != "link_only"
        and p["retention"] != "metadata_only"
        and p["strength"] != "generated"
    )


def project_hit(p, keyword_engine):
    value = {
        "passage_id": str(p["id"]),
        "document_id": str(p["document_id"]),
        "title": p.get("title") or "",
        "issuer": p.get("issuer_label") or "",
        "issued_date": str(p["issued_date"]) if p.get("issued_date") else None,
        "language": p["language"] or "und",
        "heading_path": p["heading_path"],
        "page": p["page_no"],
        "snippet": p["text"][:240] if _available(p) else "",
        "strength": p["strength"],
        "evidence_id": str(p["evidence_id"]),
        "retention": p["retention"],
        "display": p["display"],
        "bbox_norm": [float(x) for x in p["bbox_norm"]] if p["bbox_norm"] else None,
        "keyword_engine": keyword_engine,
    }
    return validate("document-read", value, "SearchHit")


def project_passage(p, offset=0, max_chars=1500):
    if not _available(p):
        raise SearchError("TEXT_UNAVAILABLE")
    if type(offset) is not int or not 0 <= offset <= len(p["text"]):
        raise ValueError("offset outside passage")
    if type(max_chars) is not int or not 128 <= max_chars <= 1500:
        raise ValueError("max_chars must be 128..1500")
    end = min(len(p["text"]), offset + max_chars)
    locator = {
        "page": p["page_no"],
        "page_size_pt": {"width": float(p["width_pt"]), "height": float(p["height_pt"])}
        if p.get("width_pt")
        else None,
        "boxes_pt": [[float(x) for x in p["bbox"]]] if p["bbox"] else [],
        "boxes_norm": [[float(x) for x in p["bbox_norm"]]] if p["bbox_norm"] else [],
        "char_offsets": {"start": offset, "end": end},
        "selector": p["selector"],
    }
    return validate(
        "document-read",
        {
            "passage_id": str(p["id"]),
            "document_id": str(p["document_id"]),
            "page": p["page_no"],
            "text": p["text"][offset:end],
            "untrusted": True,
            "instruction_like_text": "instruction_like" in p["flags"],
            "start": offset,
            "end": end,
            "next_offset": end if end < len(p["text"]) else None,
            "extraction": "on_demand_text_layer"
            if p["strength"] == "text_layer_unchecked"
            else "parsed",
            "strength": p["strength"],
            "evidence_id": str(p["evidence_id"]),
            "retention": p["retention"],
            "display": p["display"],
            "heading_path": p["heading_path"],
            "language": p["language"] or "und",
            "locator": locator,
        },
    )


def verification(p):
    """Derived legacy marker; kept out of C's closed DocumentRead projection."""
    return (
        "verified"
        if p["strength"] in {"text_layer_verified", "native_verified"}
        and p.get("page_status") in {"accepted", "accepted_with_flags"}
        else "unverified"
    )

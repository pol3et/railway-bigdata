"""Deterministic structure-aligned representations; no numerical interpretation."""

import re
from uuid import NAMESPACE_URL, uuid5

CONFIGS = {"en": "english", "de": "german", "hu": "hungarian"}
FURNITURE = {"page_header", "page_footer", "header", "footer", "logo"}


def token_count(text):
    # Versioned sizing heuristic, not a claim about the embedding tokenizer.
    return len(re.findall(r"\w+|[^\w\s]", text))


def _table_groups(passage, table):
    rows = {}
    for cell in sorted(table["cells"], key=lambda c: (c["r"], c["c"])):
        label = " / ".join(cell.get("col_header") or [f"column {cell['c'] + 1}"])
        row = " / ".join(cell.get("row_header") or [])
        value = cell["text_raw"]
        unit = f" {cell['unit']}" if cell.get("unit") else ""
        rows.setdefault(cell["r"], []).append(f"{row} | {label}: {value}{unit}")
    lines = [" ; ".join(cells) for cells in rows.values()]
    title = table.get("title") or ""
    if not lines:
        return [passage["text"]]
    return [
        "\n".join([title, *lines[i : i + 60]]).strip() for i in range(0, len(lines), 60)
    ]


def chunk_passages(passages, *, tables=None):
    """Links use code-point offsets into search_text, including its heading prefix.

    Whole prose blocks may exceed the 450-token target. Tables are isolated and
    only split at 60-row boundaries, with column and row labels repeated.
    """
    tables = tables or {}
    chunks, pending = [], []

    def emit(parts):
        if not parts:
            return
        first = parts[0][0]
        prefix = " > ".join(first["heading_path"])
        text = prefix + "\n" if prefix else ""
        links = []
        for p, value in parts:
            if p["strength"] == "generated":
                text += "[generated figure description]\n"
            start = len(text)
            text += value
            links.append(
                {
                    "passage_id": str(p["id"]),
                    "ordinal": len(links),
                    "char_start": start,
                    "char_end": len(text),
                }
            )
            text += "\n"
        text = text.removesuffix("\n")
        ordinal = len(chunks)
        chunks.append(
            {
                "id": str(
                    uuid5(
                        NAMESPACE_URL,
                        f"rail-search/chunk-v1:{first['reading_id']}:{ordinal}",
                    )
                ),
                "document_id": str(first["document_id"]),
                "ordinal": ordinal,
                "search_text": text,
                "heading_path": list(first["heading_path"]),
                "language": first["language"] or "und",
                "search_cfg": "pg_catalog." + CONFIGS.get(first["language"], "simple"),
                "token_count": token_count(text),
                "links": links,
            }
        )

    def boundary(p):
        return (
            p["reading_id"],
            p["document_id"],
            tuple(p["heading_path"]),
            p["language"],
            p["display"],
            p["retention"],
            p["strength"] == "generated",
        )

    for p in sorted(passages, key=lambda x: x["ordinal"]):
        if (
            p["kind"] in FURNITURE
            or p["display"] == "link_only"
            or p["retention"] == "metadata_only"
            or not p["text"]
        ):
            emit(pending)
            pending = []
            continue
        table = tables.get(str(p["id"]))
        if p["kind"] == "table":
            emit(pending)
            pending = []
            for text in _table_groups(p, table) if table else [p["text"]]:
                emit([(p, text)])
            continue
        if pending and (
            boundary(p) != boundary(pending[0][0])
            or sum(token_count(t) for _, t in pending) + token_count(p["text"]) > 450
        ):
            emit(pending)
            pending = []
        pending.append((p, p["text"]))
    emit(pending)
    return chunks

"""No browser or network: bounded HTML response extraction from captured WARC."""

import hashlib
import re
from email.message import Message
from io import BytesIO

from lxml import etree, html
from warcio.archiveiterator import ArchiveIterator

from railway_engine.documents.parse.safety import instruction_like

MAX_WARC = 32 * 1024 * 1024
MAX_HTML = 8 * 1024 * 1024
VERSION = "news-html/2;lxml-" + etree.LXML_VERSION.__str__()
EXCLUDED = {
    "script",
    "style",
    "nav",
    "footer",
    "noscript",
    "template",
    # Some publishers wrap the entire article in a server-side form. Keep its
    # visible prose while excluding the interactive controls themselves.
    "input",
    "select",
    "textarea",
    "button",
    "svg",
}


def _tree(data, encoding=None):
    if len(data) > MAX_HTML:
        raise ValueError("html_size_limit")
    if encoding is None and not re.search(
        rb"<meta[^>]+charset\s*=", data[:8192], re.IGNORECASE
    ):
        try:
            data.decode("utf-8")
            encoding = "utf-8"
        except UnicodeDecodeError:
            pass
    return html.document_fromstring(
        data,
        parser=html.HTMLParser(
            no_network=True, remove_comments=True, huge_tree=False, encoding=encoding
        ),
    )


def visible_text(element):
    parts = []

    def visit(node):
        if (
            not isinstance(node.tag, str)
            or node.tag.lower() in EXCLUDED
            or "hidden" in node.attrib
            or node.get("aria-hidden") == "true"
        ):
            return
        if node.text:
            parts.append(node.text)
        for child in node:
            if isinstance(child.tag, str) and child.tag.lower() == "br":
                parts.append("\n")
            else:
                visit(child)
            if child.tail:
                parts.append(child.tail)

    visit(element)
    return "".join(parts)


def resolve_html_region(data, region, *, encoding=None):
    tree = _tree(data, encoding)
    # Only generated absolute element paths. No XPath functions/axes/extensions.
    if not re.fullmatch(r"(?:/[a-z][a-z0-9]*(?:\[\d+\])?)+", region["xpath"]):
        raise ValueError("unsafe_xpath")
    nodes = tree.xpath(region["xpath"])
    if len(nodes) != 1:
        raise ValueError("xpath_not_unique")
    text = visible_text(nodes[0])
    pos = region["position"]
    a, b = pos["start"], pos["end"]
    quote = region["quote"]
    if (
        not 0 <= a < b <= len(text)
        or text[a:b] != quote["exact"]
        or text[max(0, a - 32) : a] != quote["prefix"]
        or text[b : b + 32] != quote["suffix"]
    ):
        raise ValueError("html_quote_mismatch")
    return text[a:b]


def _response(data, source_url, *, expected_sha=None):
    if len(data) > MAX_WARC:
        raise ValueError("warc_size_limit")
    digest = hashlib.sha256(data).hexdigest()
    if expected_sha and digest != expected_sha:
        raise ValueError("warc_hash_mismatch")
    bodies = []
    for i, record in enumerate(ArchiveIterator(BytesIO(data))):
        if i >= 1000:
            raise ValueError("warc_record_limit")
        if (
            record.rec_type != "response"
            or record.rec_headers.get_header("WARC-Target-URI") != source_url
        ):
            continue
        if not record.http_headers or record.http_headers.get_statuscode() != "200":
            raise ValueError("html_response_status")
        media = record.http_headers.get_header("Content-Type") or ""
        if media.split(";")[0].lower() not in ("text/html", "application/xhtml+xml"):
            continue
        body = record.content_stream().read(MAX_HTML + 1)
        if len(body) > MAX_HTML:
            raise ValueError("html_size_limit")
        header = Message()
        header["content-type"] = media
        bodies.append((body, header.get_content_charset()))
    if len(bodies) != 1:
        raise ValueError(
            "ambiguous_html_response" if bodies else "missing_html_response"
        )
    return *bodies[0], digest


def read_warc(data, source_url, *, expected_sha=None):
    body, encoding, digest = _response(data, source_url, expected_sha=expected_sha)
    result = parse_html(body, encoding=encoding)
    result.update(artifact_sha=digest, source_url=source_url)
    return result


def resolve_warc_region(data, source_url, region, *, expected_sha=None):
    body, encoding, _ = _response(data, source_url, expected_sha=expected_sha)
    return resolve_html_region(body, region, encoding=encoding)


def parse_html(data, *, encoding=None):
    tree = _tree(data, encoding)
    root = tree.getroottree()

    def meta(*names):
        for name in names:
            found = tree.xpath(
                "//meta[@name=$name or @property=$name]/@content", name=name
            )
            if found:
                return found[0]
        return None

    lang = tree.get("lang") or meta("language", "og:locale") or "und"
    lang = lang.replace("_", "-").split("-")[0].lower()
    issued = meta("article:published_time", "date", "datePublished")
    if not issued:
        values = tree.xpath("//time/@datetime")
        issued = values[0] if values else None
    title = meta("og:title") or "".join(tree.xpath("//title/text()")) or None
    metadata = {
        "title": title,
        "byline": meta("author", "article:author"),
        "published_raw": issued,
        "language": lang,
    }
    candidates = tree.xpath("//article") or tree.xpath("//main") or tree.xpath("//body")
    main = max(candidates, key=lambda n: len(visible_text(n)))
    blocks = []
    tables = []
    headings = []
    global_offset = 0
    for node in main.iter():
        if not isinstance(node.tag, str):
            continue
        tag = node.tag.lower()
        if any(
            a.tag in EXCLUDED or "hidden" in a.attrib or a.get("aria-hidden") == "true"
            for a in [node, *node.iterancestors()]
        ):
            continue
        if tag not in {
            "p",
            "li",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "td",
            "th",
            "caption",
        }:
            continue
        if any(a.tag in {"p", "li", "td", "th"} for a in node.iterancestors()):
            continue
        text = visible_text(node)
        if not text.strip():
            continue
        if tag.startswith("h") and tag[1:].isdigit():
            level = int(tag[1])
            headings = headings[: level - 1] + [text]
        else:
            level = None
        for start in range(0, len(text), 1800):
            exact = text[start : start + 1800]
            end = start + len(exact)
            path = root.getpath(node)
            region = {
                "kind": "html",
                "xpath": path,
                "css": None,
                "quote": {
                    "prefix": text[max(0, start - 32) : start],
                    "exact": exact,
                    "suffix": text[end : end + 32],
                },
                "position": {"start": start, "end": end},
            }
            blocks.append(
                {
                    "block_id": f"b{len(blocks)}",
                    "kind": "heading"
                    if level
                    else "caption"
                    if tag == "caption"
                    else "list_item"
                    if tag == "li"
                    else "paragraph",
                    "level": level,
                    "text": exact,
                    "text_raw": exact,
                    "lang": lang,
                    "order": len(blocks),
                    "heading_path": list(headings),
                    "parent_block_id": None,
                    "regions": [region],
                    "char_span": {
                        "start": global_offset,
                        "end": global_offset + len(exact),
                    },
                    "source_reader": "lxml",
                    "reader_version": VERSION,
                    "strength": "native_verified",
                    "ocr_conf": None,
                    "flags": ["instruction_like"] if instruction_like(exact) else [],
                    "table_id": None,
                    "figure_id": None,
                }
            )
            global_offset += len(exact)
    for table in main.xpath(".//table"):
        rows = []
        cells = []
        occupied = set()
        for r, row in enumerate(table.xpath(".//tr")):
            if row.xpath("ancestor::table")[-1] is not table:
                continue
            row_text = []
            c = 0
            for cell in row.xpath("./th|./td"):
                while (r, c) in occupied:
                    c += 1
                try:
                    rowspan = int(cell.get("rowspan", "1"))
                    colspan = int(cell.get("colspan", "1"))
                except ValueError:
                    raise ValueError("invalid_table_span") from None
                if not 1 <= rowspan <= 1000 or not 1 <= colspan <= 1000:
                    raise ValueError("table_span_limit")
                for rr in range(r, r + rowspan):
                    for cc in range(c, c + colspan):
                        if (rr, cc) in occupied:
                            raise ValueError("overlapping_table_span")
                        occupied.add((rr, cc))
                if len(occupied) > 50000:
                    raise ValueError("table_cell_limit")
                text = visible_text(cell)
                row_text.append(text)
                cells.append(
                    {
                        "r": r,
                        "c": c,
                        "rowspan": rowspan,
                        "colspan": colspan,
                        "text_raw": text,
                        "is_header": cell.tag == "th",
                    }
                )
                c += colspan
            rows.append(row_text)
        tables.append({"xpath": root.getpath(table), "rows": rows, "cells": cells})
    return {"metadata": metadata, "blocks": blocks, "tables": tables}

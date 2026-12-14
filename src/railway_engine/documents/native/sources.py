"""Deterministic original-text atoms and replay, without rendering or execution.

Offsets count Unicode code points in an original element's decoded text (or a
decoded Markdown source span). XML escapes, split runs, tabs and ODF spaces have
explicit semantics here. A source map records those semantics; it is not a new
field in the closed doc-model. No fuzzy/global quote search establishes evidence.
"""

from copy import deepcopy
import hashlib
from html import escape
import json
import posixpath
import re

from lxml import etree, html

from .admission import (
    NativeInputError, admit, csv_rows, epub_spine, package_members,
    relative_member, safe_xml, text_bytes,
)

VERSION = "native-source/1"
CELL_VERSION = "native-cell/1"
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
T = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
O = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
TAB = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"
MAX_CELLS = 50_000
EXCLUDED = {"script", "style", "nav", "footer", "noscript", "template", "form", "button", "svg"}


def digest(value):
    return hashlib.sha256(value).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def local(node):
    return etree.QName(node).localname if isinstance(node.tag, str) else ""


def _text(node, family):
    parts = []

    def visit(element):
        name = local(element)
        if family == "html" and (name in EXCLUDED or "hidden" in element.attrib
                                  or element.get("aria-hidden") == "true"):
            return
        if family == "office" and name in {"del", "instrText", "delText"}:
            return
        if name in {"tab", "line-break", "br", "cr"}:
            parts.append("\t" if name == "tab" else "\n")
        elif element.tag == f"{{{T}}}s":
            count = bounded_integer(element.get(f"{{{T}}}c", "1"), MAX_CELLS, "native_expanded_text_limit")
            parts.append(" " * count)
        elif family != "office" or name == "t":
            if element.text:
                parts.append(element.text)
        for child in element:
            visit(child)
            if family != "office" and child.tail:
                parts.append(child.tail)

    visit(node)
    result = "".join(parts)
    if len(result) > 1_000_000:
        raise NativeInputError("native_element_text_limit")
    return result


def _column(index):
    result = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        result = chr(65 + remainder) + result
    return result


def bounded_integer(value, maximum, reason):
    if not re.fullmatch(r"[0-9]{1,7}", value or ""):
        raise NativeInputError(reason)
    result = int(value)
    if not 1 <= result <= maximum:
        raise NativeInputError(reason)
    return result


def _relationships(members, part):
    name = posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")
    if name not in members:
        raise NativeInputError("native_missing_relationships")
    result = {}
    for entry in safe_xml(members[name]):
        key = entry.get("Id")
        if key in result:
            raise NativeInputError("native_duplicate_relationship")
        if entry.get("TargetMode") == "External":
            continue
        target = entry.get("Target", "")
        # OPC root-relative targets are legal, unlike a filesystem absolute path.
        target = target[1:] if target.startswith("/") else relative_member(part, target)
        if target not in members:
            raise NativeInputError("native_missing_relationship_target")
        result[key] = target
    return result


def extract_source(data, media_type):
    spec = admit(data, media_type)
    source = {"schema_version": VERSION, "artifact_sha256": digest(data),
              "media_type": spec.media_type, "format": spec.name, "fragments": [], "tables": []}
    fragments, tables = source["fragments"], source["tables"]

    def add(member, node, text, *, ordinal, kind="paragraph", level=None,
            cell=None, typed=None, start=None, path=None, table=None):
        if len(fragments) >= MAX_CELLS:
            raise NativeInputError("native_fragment_limit")
        if member is not None and len(member) > 120 and cell is None:
            raise NativeInputError("native_office_member_locator_limit")
        path = path or node.getroottree().getpath(node)
        if len(path) > 2048:
            raise NativeInputError("native_element_path_limit")
        fragment = dict(member=member, path=path, ordinal=ordinal, text=text,
                        kind=kind, level=level, cell=cell, typed=typed, start=start,
                        table=table)
        fragments.append(fragment)
        return fragment

    def xml_paragraphs(member, tags, family):
        root = safe_xml(members[member])
        paragraphs = [n for n in root.iter() if n.tag in tags]
        for i, node in enumerate(paragraphs):
            value = _text(node, family)
            if not value.strip() and not any(local(a) in {"tc", "table-cell"} for a in node.iterancestors()):
                continue
            level = None
            if node.tag == f"{{{T}}}h":
                level = min(6, bounded_integer(node.get(f"{{{T}}}outline-level", "1"),
                                              100, "native_outline_level"))
            elif spec.name == "docx":
                style = node.find(f"{{{W}}}pPr/{{{W}}}pStyle")
                if style is not None:
                    match = re.fullmatch(r"Heading([1-6])", style.get(f"{{{W}}}val", ""))
                    level = int(match[1]) if match else None
            add(member, node, value, ordinal=i, kind="heading" if level else "paragraph", level=level)

    def html_fragments(member, content, xml=False):
        root = safe_xml(content) if xml else html.document_fromstring(
            text_bytes(content), parser=html.HTMLParser(no_network=True, remove_comments=True, huge_tree=False))
        count = 0
        for node in root.iter():
            name = local(node)
            if name not in {"p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "td", "th", "caption", "pre"}:
                continue
            ancestors = list(node.iterancestors())
            if any(local(a) in EXCLUDED or "hidden" in a.attrib or a.get("aria-hidden") == "true"
                   for a in [node, *ancestors]):
                continue
            if any(local(a) in {"p", "li", "td", "th", "pre"} for a in ancestors):
                continue
            value = _text(node, "html")
            if not value.strip() and name not in {"td", "th"}:
                continue
            level = int(name[1]) if re.fullmatch("h[1-6]", name) else None
            add(member, node, value, ordinal=count, kind="heading" if level else
                "list_item" if name == "li" else "caption" if name == "caption" else "paragraph", level=level)
            count += 1

    members = package_members(data) if spec.packaging in {"opc", "odf", "epub"} else {}
    if spec.name == "docx":
        # Original part identity is retained even when paragraphs share text.
        parts = ["word/document.xml"] + sorted(n for n in members if re.fullmatch(
            r"word/(?:header\d+|footer\d+|footnotes|endnotes)\.xml", n))
        for part in parts:
            xml_paragraphs(part, {f"{{{W}}}p"}, "office")
    elif spec.name == "pptx":
        part = "ppt/presentation.xml"
        rels = _relationships(members, part)
        root = safe_xml(members[part])
        for slide in root.findall(f"{{{P}}}sldIdLst/{{{P}}}sldId"):
            key = slide.get(f"{{{R}}}id")
            if key not in rels:
                raise NativeInputError("native_missing_slide")
            xml_paragraphs(rels[key], {f"{{{A}}}p"}, "office")
    elif spec.name in {"odt", "odp"}:
        xml_paragraphs("content.xml", {f"{{{T}}}p", f"{{{T}}}h"}, "odf")
    elif spec.name == "xlsx":
        part = "xl/workbook.xml"
        rels = _relationships(members, part)
        root = safe_xml(members[part])
        shared = []
        if "xl/sharedStrings.xml" in members:
            shared = [_text(node, "office") for node in safe_xml(members["xl/sharedStrings.xml"])]
        names = set()
        for sheet in root.findall(f"{{{S}}}sheets/{{{S}}}sheet"):
            name, key = sheet.get("name"), sheet.get(f"{{{R}}}id")
            if not name or len(name) > 120 or name in names or key not in rels:
                raise NativeInputError("native_sheet_identity")
            names.add(name)
            member = rels[key]
            table = "sheet:" + str(len(tables))
            tables.append(dict(table_id=table, member=member, sheet=name))
            seen = set()
            for node in safe_xml(members[member]).iter(f"{{{S}}}c"):
                address = node.get("r", "")
                match = re.fullmatch(r"([A-Z]{1,3})([1-9]\d{0,6})", address)
                if not match or address in seen:
                    raise NativeInputError("native_cell_identity")
                seen.add(address)
                row = int(match[2]) - 1
                col = 0
                for char in match[1]:
                    col = col * 26 + ord(char) - 64
                typ = node.get("t", "n")
                value = node.findtext(f"{{{S}}}v") or None
                formula = node.findtext(f"{{{S}}}f")
                if typ == "s":
                    try:
                        index = int(value)
                        if index < 0:
                            raise ValueError
                        text = shared[index]
                    except (TypeError, ValueError, IndexError):
                        raise NativeInputError("native_shared_string_index") from None
                elif typ == "inlineStr":
                    inline = node.find(f"{{{S}}}is")
                    text = "".join(inline.itertext()) if inline is not None else ""
                else:
                    text = value or (formula if formula is not None else "")
                add(member, node, text, ordinal=len(seen) - 1,
                    cell=dict(sheet=name, address=address, r=row, c=col - 1),
                    typed=dict(type=typ, value=value, formula=formula), table=table)
    elif spec.name == "ods":
        member = "content.xml"
        root = safe_xml(members[member])
        names = set()
        for sheet in root.iter(f"{{{TAB}}}table"):
            name = sheet.get(f"{{{TAB}}}name")
            if not name or len(name) > 120 or name in names:
                raise NativeInputError("native_sheet_identity")
            names.add(name)
            table = "sheet:" + str(len(tables))
            tables.append(dict(table_id=table, member=member, sheet=name))
            r = 0
            for row in sheet.iter(f"{{{TAB}}}table-row"):
                repeat_r = bounded_integer(row.get(f"{{{TAB}}}number-rows-repeated", "1"),
                                           MAX_CELLS, "native_sheet_expansion_limit")
                for rr in range(r, r + repeat_r):
                    c = 0
                    for node in row:
                        if node.tag not in {f"{{{TAB}}}table-cell", f"{{{TAB}}}covered-table-cell"}:
                            continue
                        repeat_c = bounded_integer(node.get(f"{{{TAB}}}number-columns-repeated", "1"),
                                                   MAX_CELLS, "native_sheet_expansion_limit")
                        for cc in range(c, c + repeat_c):
                            text = "\n".join(_text(p, "odf") for p in node if p.tag in {f"{{{T}}}p", f"{{{T}}}h"})
                            typ = node.get(f"{{{O}}}value-type", "string")
                            value = next((node.get(f"{{{O}}}{key}") for key in
                                          ["value", "date-value", "time-value", "boolean-value", "string-value"]
                                          if node.get(f"{{{O}}}{key}") is not None), None)
                            add(member, node, text, ordinal=len(fragments),
                                cell=dict(sheet=name, address=_column(cc + 1) + str(rr + 1), r=rr, c=cc),
                                typed=dict(type=typ, value=value, formula=node.get(f"{{{TAB}}}formula")), table=table)
                        c += repeat_c
                r += repeat_r
    elif spec.name in {"html", "xhtml"}:
        html_fragments(None, data, xml=spec.name == "xhtml")
    elif spec.name == "epub":
        for member in epub_spine(members):
            html_fragments(member, members[member], xml=True)
    elif spec.name == "csv":
        rows, delimiter = csv_rows(text_bytes(data))
        source["csv"] = dict(delimiter=delimiter, encoding="utf-8-sig", rows_include_header=True,
                             header_digest=digest(canonical(rows[0])))
        headers = rows[0]
        if len(set(headers)) != len(headers) or any(not h or len(h) > 120 for h in headers):
            raise NativeInputError("native_csv_header_identity")
        tables.append(dict(table_id="csv:0", member=None, sheet=None))
        for r, row in enumerate(rows):
            for c, text in enumerate(row):
                add(None, None, text, ordinal=len(fragments), path=f"/rows/{r}/cells/{c}",
                    cell=dict(sheet=None, address=headers[c], r=r, c=c), table="csv:0")
    elif spec.name == "md":
        # Lossless source-mode Markdown: preserve syntax, never claim a rendered
        # character existed verbatim in the source. The projection is inert XHTML.
        text = text_bytes(data)
        source["text_sha256"] = digest(text.encode())
        offset = 0
        for i, line in enumerate(text.splitlines(keepends=True)):
            value = line.rstrip("\r\n")
            if value.strip():
                match = re.match(r"^(#{1,6})\s", value)
                add(None, None, value, ordinal=i, path=f"/lines/{i}", start=offset,
                    kind="heading" if match else "paragraph", level=len(match[1]) if match else None)
            offset += len(line)
    from .grids import attach_grids
    attach_grids(source, data, members)
    if spec.name in {"html", "xhtml"}:
        # XPath+quote alone cannot distinguish identical long chunks within one
        # element. C's existing text_span binds a deterministic decoded-text
        # stream; the sidecar still carries the original element and local span.
        source["text_sha256"] = digest("\n".join(f["text"] for f in fragments).encode())
        offset = 0
        for fragment in fragments:
            fragment["start"] = offset
            offset += len(fragment["text"]) + 1
    return source


def anchor(source, fragment, start=0, end=None):
    text = fragment["text"]
    end = len(text) if end is None else end
    if not 0 <= start <= end <= len(text) or end - start > 2000:
        raise NativeInputError("native_anchor_span_limit")
    quote = dict(prefix=text[max(0, start - 32):start], exact=text[start:end], suffix=text[end:end + 32])
    member, cell = fragment["member"], fragment["cell"]
    if cell and source["format"] in {"xlsx", "ods"}:
        selector = dict(selector_type="sheet_cell", workbook_member=member,
                        sheet=cell["sheet"], cell=cell["address"])
    elif source["format"] == "csv":
        selector = dict(selector_type="csv_cell", key={}, column=cell["address"], row_ordinal=cell["r"],
                        header_digest=source["csv"]["header_digest"], encoding=source["csv"]["encoding"])
    elif source["format"] in {"md", "html", "xhtml"}:
        selector = dict(selector_type="text_span", char_start=fragment["start"] + start,
                        char_end=fragment["start"] + end, text_sha=source["text_sha256"], quote=text[start:end])
    else:
        selector = dict(selector_type="office_paragraph", part=member, paragraph_index=fragment["ordinal"],
                        char_start=start, char_end=end)
    return dict(schema_version=VERSION, artifact_sha256=source["artifact_sha256"],
                media_type=source["media_type"], member=member, path=fragment["path"],
                ordinal=fragment["ordinal"], span=dict(start=start, end=end), quote=quote,
                text_sha256=digest(text.encode()), parser_version=VERSION, selector=selector,
                cell=deepcopy(cell), typed=deepcopy(fragment["typed"]), table_id=fragment["table"],
                is_header=source["format"] == "csv" and cell is not None and cell["r"] == 0)


def cell_anchor(source, table, cell):
    """Pin actual cell identity and an explicit paragraph/subspan composition."""
    parts = [anchor(source, source["fragments"][p["fragment_index"]], p["start"], p["end"])
             for p in cell["parts"]]
    text = cell["join"].join(p["quote"]["exact"] for p in parts)
    if len(text) > 2000:
        raise NativeInputError("native_cell_text_limit")
    selector = parts[0]["selector"] if len(parts) == 1 else None
    return dict(schema_version=CELL_VERSION, parser_version=VERSION,
                artifact_sha256=source["artifact_sha256"], media_type=source["media_type"],
                table_id=table["table_id"], member=cell["member"], path=cell["path"],
                r=cell["r"], c=cell["c"], rowspan=cell["rowspan"], colspan=cell["colspan"],
                is_header=cell["is_header"], parts=parts, join=cell["join"],
                quote=dict(prefix="", exact=text, suffix=""), selector=selector)


def replay_many(data, locations):
    """One bounded package decode per publication/view, never one per quote."""
    if not locations:
        return []
    sha = digest(data)
    media = locations[0]["media_type"]
    if any(l.get("schema_version") not in {VERSION, CELL_VERSION} or l.get("parser_version") != VERSION
           or l.get("artifact_sha256") != sha or l.get("media_type") != media for l in locations):
        raise NativeInputError("native_binding_mismatch")
    source = extract_source(data, media)
    def key(value):
        return (value["member"], value["path"], value["ordinal"], canonical(value["cell"]))
    index = {key(f): f for f in source["fragments"]}
    if len(index) != len(source["fragments"]):
        raise NativeInputError("native_element_mismatch")
    cells = {(t["table_id"], c["r"], c["c"]):(t,c)
             for t in source["tables"] for c in t.get("cells", [])}
    result = []
    for locator in locations:
        if locator["schema_version"] == CELL_VERSION:
            pair = cells.get((locator.get("table_id"), locator.get("r"), locator.get("c")))
            if pair is None or cell_anchor(source, *pair) != locator:
                raise NativeInputError("native_cell_mismatch")
            result.append(locator["quote"]["exact"])
            continue
        fragment = index.get(key(locator))
        if fragment is None:
            raise NativeInputError("native_element_mismatch")
        try:
            expected = anchor(source, fragment, **locator["span"])
        except (KeyError, TypeError, ValueError):
            raise NativeInputError("native_span_mismatch") from None
        if expected != locator:
            raise NativeInputError("native_quote_mismatch")
        result.append(expected["quote"]["exact"])
    return result


def replay(data, locator):
    return replay_many(data, [locator])[0]


def projection(source):
    """Inert lossless XHTML, with one original-bound mapping per text atom."""
    tags, mappings = [], []
    for i, fragment in enumerate(source["fragments"]):
        text = fragment["text"]
        for start in range(0, len(text), 1800):
            location = anchor(source, fragment, start, min(start + 1800, len(text)))
            identity = f"f{i}s{start}"
            tags.append(f'<p id="{identity}">{escape(location["quote"]["exact"])}</p>')
            mappings.append(dict(projection_path=f'/html/body/p[@id="{identity}"]', original=location))
    raw = ('<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Source projection</title></head><body>'
           + "".join(tags) + "</body></html>").encode()
    return dict(xhtml=raw, source_map=dict(schema_version="native-projection/1",
                artifact_sha256=source["artifact_sha256"], projection_sha256=digest(raw),
                parser_version=VERSION, entries=mappings))

"""Original-element grids. Layout coordinates are never substituted for cells."""
import re

from lxml import html

from .admission import NativeInputError, epub_spine, safe_xml, text_bytes


def attach_grids(source, data, members):
    from .sources import W, A, T, TAB, MAX_CELLS, EXCLUDED, bounded_integer, local

    fragments, tables = source["fragments"], source["tables"]
    fmt = source["format"]
    if fmt in {"xlsx", "ods", "csv"}:
        # Explicit cell atoms already carry their expanded cell identity. An
        # ODS repeat can legitimately map several addresses to one XML path.
        return
    by_path = {(f["member"], f["path"]): i for i, f in enumerate(fragments)}
    if len(by_path) != len(fragments):
        raise NativeInputError("native_grid_fragment_identity")
    if fmt == "md":
        _markdown(source)
        return
    if fmt in {"html", "xhtml"}:
        roots = [(None, safe_xml(data) if fmt == "xhtml" else html.document_fromstring(
            text_bytes(data), parser=html.HTMLParser(no_network=True, remove_comments=True, huge_tree=False)))]
    elif fmt == "epub":
        roots = [(name, safe_xml(members[name])) for name in epub_spine(members)]
    else:
        roots = [(name, safe_xml(members[name])) for name in dict.fromkeys(f["member"] for f in fragments)]
    count = 0
    for member, root in roots:
        table_tag = f"{{{W}}}tbl" if fmt == "docx" else f"{{{A}}}tbl" if fmt == "pptx" else f"{{{TAB}}}table"
        candidates = [n for n in root.iter() if local(n) == "table"] if fmt in {"html", "xhtml", "epub"} else list(root.iter(table_tag))
        candidate_set = set(candidates)
        if any(any(a in candidate_set for a in node.iterancestors()) for node in candidates):
            raise NativeInputError("native_nested_table_unqualified")
        for node in candidates:
            if any(local(a) in EXCLUDED or "hidden" in a.attrib or a.get("aria-hidden") == "true"
                   for a in [node, *node.iterancestors()]):
                continue
            tid = "table:" + str(len(tables))
            cells, occupied = [], set()
            rows = [r for r in node.iterdescendants() if local(r) in {"tr", "table-row"}]
            for r, row in enumerate(rows):
                if row.get(f"{{{TAB}}}number-rows-repeated", "1") != "1":
                    raise NativeInputError("native_table_repetition_unqualified")
                c = 0
                for element in row:
                    if local(element) not in {"tc", "td", "th", "table-cell", "covered-table-cell"}:
                        continue
                    while (r, c) in occupied:
                        c += 1
                    if (local(element) == "covered-table-cell"
                            or element.get(f"{{{TAB}}}number-columns-repeated", "1") != "1"
                            or element.find(f"{{{W}}}tcPr/{{{W}}}vMerge") is not None
                            or any(element.get(k) in {"1", "true"} for k in ("hMerge", "vMerge"))):
                        raise NativeInputError("native_table_merge_unqualified")
                    gs = element.find(f"{{{W}}}tcPr/{{{W}}}gridSpan")
                    cs = element.get("colspan", element.get("gridSpan", element.get(f"{{{TAB}}}number-columns-spanned", "1")))
                    if gs is not None:
                        cs = gs.get(f"{{{W}}}val", "1")
                    rs = element.get("rowspan", element.get("rowSpan", element.get(f"{{{TAB}}}number-rows-spanned", "1")))
                    cs = bounded_integer(cs, MAX_CELLS, "native_table_span_limit")
                    rs = bounded_integer(rs, MAX_CELLS, "native_table_span_limit")
                    if count + cs * rs > MAX_CELLS:
                        raise NativeInputError("native_table_grid_limit")
                    slots = {(rr, cc) for rr in range(r, r + rs) for cc in range(c, c + cs)}
                    if occupied & slots:
                        raise NativeInputError("native_table_grid_overlap")
                    occupied |= slots
                    count += len(slots)
                    path = element.getroottree().getpath(element)
                    if len(path) > 2048:
                        raise NativeInputError("native_element_path_limit")
                    if fmt in {"html", "xhtml", "epub"}:
                        identities = [(member, path)]
                    else:
                        identities = [(member, p.getroottree().getpath(p)) for p in element.iter()
                                      if p.tag in {f"{{{W}}}p", f"{{{A}}}p", f"{{{T}}}p", f"{{{T}}}h"}]
                    parts = []
                    for key in identities:
                        if key not in by_path:
                            raise NativeInputError("native_table_source_unmapped")
                        i = by_path[key]
                        fragments[i]["table"] = tid
                        parts.append(dict(fragment_index=i, start=0, end=len(fragments[i]["text"])))
                    header = local(element) == "th" or row.find(f"{{{W}}}trPr/{{{W}}}tblHeader") is not None
                    cells.append(dict(r=r, c=c, rowspan=rs, colspan=cs, is_header=header,
                                      member=member, path=path, parts=parts, join="\n"))
                    c += cs
            if any(rr >= len(rows) for rr, cc in occupied):
                raise NativeInputError("native_table_span_outside_grid")
            tables.append(dict(table_id=tid, member=member, sheet=None, cells=cells))


def _markdown(source):
    """Conservative literal pipe tables; complex inline syntax stays source prose."""
    from .sources import MAX_CELLS
    fragments, tables = source["fragments"], source["tables"]
    i, count = 0, 0
    blocked, fence = set(), None
    for j, fragment in enumerate(fragments):
        line = fragment["text"]
        match = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if fence is not None:
            blocked.add(j)
            if match and match[1][0] == fence[0] and len(match[1]) >= fence[1] and not match[2].strip():
                fence = None
        elif match:
            fence = (match[1][0], len(match[1]))
            blocked.add(j)
    def fields(fragment):
        text = fragment["text"]
        if not text.startswith("|") or not text.endswith("|") or "\\" in text or "`" in text:
            return None
        bars = [j for j, char in enumerate(text) if char == "|"]
        result = []
        for a, b in zip(bars, bars[1:]):
            raw = text[a + 1:b]
            start = a + 1 + len(raw) - len(raw.lstrip())
            end = b - len(raw) + len(raw.rstrip())
            result.append((start, max(start, end)))
        return result
    while i + 1 < len(fragments):
        if i in blocked or i + 1 in blocked:
            i += 1
            continue
        head, separator = fields(fragments[i]), fields(fragments[i + 1])
        if (not head or not separator or len(head) != len(separator)
                or fragments[i + 1]["ordinal"] != fragments[i]["ordinal"] + 1
                or not all(re.fullmatch(r":?-{3,}:?", fragments[i + 1]["text"][a:b]) for a, b in separator)):
            i += 1
            continue
        tid, cells, r, j = "table:" + str(len(tables)), [], 0, i
        while j < len(fragments):
            if j in blocked:
                break
            if j == i + 1:
                j += 1
                continue
            spans = fields(fragments[j])
            if not spans or len(spans) != len(head) or (j > i and fragments[j]["ordinal"] != fragments[j - 1]["ordinal"] + 1):
                break
            count += len(spans)
            if count > MAX_CELLS:
                raise NativeInputError("native_table_grid_limit")
            fragments[j]["table"] = tid
            for c, (a, b) in enumerate(spans):
                cells.append(dict(r=r, c=c, rowspan=1, colspan=1, is_header=r == 0,
                                  member=None, path=fragments[j]["path"], join="\n",
                                  parts=[dict(fragment_index=j, start=a, end=b)]))
            r += 1
            j += 1
        tables.append(dict(table_id=tid, member=None, sheet=None, cells=cells))
        i = j

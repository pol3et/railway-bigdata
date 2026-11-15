"""Bounded readers of the held frozen inputs. No network or float conversion."""

import csv
import hashlib
import io
import json
import re
import xml.etree.ElementTree as ET
from decimal import Decimal
from zipfile import ZipFile


def exact_json(data):
    def invalid(value):
        raise ValueError("nonfinite JSON number")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    return json.loads(
        data, parse_float=Decimal, parse_constant=invalid, object_pairs_hook=unique
    )


def decimal(value):
    if value is None:
        return None
    if isinstance(value, (float, bool)):
        raise TypeError("binary float/bool is not a source decimal")
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("nonfinite source number")
    return result


def xml(data):
    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise ValueError("XML declarations are not permitted")
    return ET.fromstring(data)


def member(archive, name):
    info = archive.getinfo(name)
    if info.file_size > 20_000_000:
        raise ValueError("oversized office member")
    return archive.read(name)


def xlsx_cells(data):
    ns = {
        "s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
        "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    }
    with ZipFile(io.BytesIO(data)) as z:
        relationships = {
            n.attrib["Id"]: n.attrib["Target"]
            for n in xml(member(z, "xl/_rels/workbook.xml.rels"))
        }
        result = {}
        for sheet in xml(member(z, "xl/workbook.xml")).findall("s:sheets/s:sheet", ns):
            target = relationships[sheet.attrib["{" + ns["r"] + "}id"]]
            path = target.lstrip("/") if target.startswith("/") else "xl/" + target
            if ".." in path.split("/"):
                raise ValueError("unsafe workbook member path")
            cells = {}
            for c in xml(member(z, path)).findall(".//s:sheetData/s:row/s:c", ns):
                v = c.find("s:v", ns)
                if v is not None and c.get("t", "n") == "n":
                    cells[c.attrib["r"]] = v.text
            result[sheet.attrib["name"]] = (path, cells)
        return result


def ods_cells(data):
    ns = {
        "t": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
        "o": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    }
    with ZipFile(io.BytesIO(data)) as z:
        root = xml(member(z, "content.xml"))
    t = "{" + ns["t"] + "}"
    result = {}
    for table in root.findall(".//t:table", ns):
        cells, row_no = {}, 1
        for row in table.findall("t:table-row", ns):
            repeats = int(row.get(t + "number-rows-repeated", "1"))
            col_no = 0
            for cell in row:
                if cell.tag not in {t + "table-cell", t + "covered-table-cell"}:
                    continue
                repeat = int(cell.get(t + "number-columns-repeated", "1"))
                raw = cell.get("{" + ns["o"] + "}value")
                if raw is not None:
                    if repeat * repeats > 100000:
                        raise ValueError("oversized repeated office range")
                    for rr in range(row_no, row_no + repeats):
                        for cc in range(col_no, col_no + repeat):
                            q, label = cc + 1, ""
                            while q:
                                q, rem = divmod(q - 1, 26)
                                label = chr(65 + rem) + label
                            cells[label + str(rr)] = raw
                col_no += repeat
            row_no += repeats
        result[table.attrib[t + "name"]] = ("content.xml", cells)
    return result


def sheet_value(sheets, locator):
    sheet, cell = locator.rsplit("!", 1)
    path, cells = sheets[sheet]
    raw = cells[cell]
    return (
        decimal(raw),
        raw,
        {
            "selector_type": "sheet_cell",
            "workbook_member": path,
            "sheet": sheet,
            "cell": cell,
        },
    )


def xpath_value(data, locator):
    root = xml(data)
    local = root.tag.split("}")[-1]
    namespace = root.tag[1:].split("}")[0] if root.tag.startswith("{") else None
    path = locator.removeprefix("/" + local + "/")
    nodes = root.findall(path, {"": namespace} if namespace else {})
    if len(nodes) != 1 or nodes[0].text is None:
        raise ValueError("original XPath does not resolve uniquely")
    raw = nodes[0].text
    selector_path = (
        re.sub(r"(?<=/)([A-Za-z_][A-Za-z0-9_]*)", r"ted:\1", locator)
        if namespace
        else locator
    )
    return (
        decimal(raw),
        raw,
        {
            "selector_type": "xpath",
            "path": selector_path,
            "namespaces": {"ted": namespace} if namespace else {},
            "attribute": None,
            "quote": {"prefix": "", "exact": raw, "suffix": ""},
        },
    )


def csv_rows(data):
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    header = hashlib.sha256(
        json.dumps(
            reader.fieldnames, ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()
    result = {}
    for ordinal, row in enumerate(reader):
        key = row["observation_id"]
        if key in result:
            raise ValueError("duplicate CSV observation id")
        result[key] = (
            row,
            {
                "selector_type": "csv_cell",
                "key": {"observation_id": key},
                "column": "value",
                "row_ordinal": ordinal,
                "header_digest": header,
                "encoding": "utf-8",
            },
        )
    return result


def jsonstat(data):
    obj = exact_json(data)
    ids, sizes = obj["id"], obj["size"]
    axes = []
    for dim in ids:
        index = obj["dimension"][dim]["category"]["index"]
        axis = index if isinstance(index, list) else sorted(index, key=index.get)
        axes.append(axis)
    if [len(a) for a in axes] != sizes:
        raise ValueError("JSON-stat axis size mismatch")
    total = 1
    for size in sizes:
        total *= size
    if total > 100000:
        raise ValueError("oversized JSON-stat input")

    def cell(field, i):
        field = obj.get(field, {})
        return field[i] if isinstance(field, list) else field.get(str(i))

    for i in range(total):
        coords, remainder = {}, i
        for dim, size, axis in reversed(list(zip(ids, sizes, axes))):
            remainder, offset = divmod(remainder, size)
            coords[dim] = axis[offset]
        raw = cell("value", i)
        flags = cell("status", i) or ""
        yield {
            "value": decimal(raw),
            "value_raw": None if raw is None else str(raw),
            "dimensions": coords,
            "period": coords["time"],
            "flags": list(flags),
            "selector": {
                "selector_type": "json_pointer",
                "pointer": "/value/" + str(i),
            },
            "missing_reason": ("suppressed" if "c" in flags else "not_observed")
            if raw is None
            else None,
        }

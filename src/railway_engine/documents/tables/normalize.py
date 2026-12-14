"""Reconstruct typed structural cells without altering the parser's draft."""

import io
import re
from copy import deepcopy
from decimal import Decimal, localcontext

from railway_engine.documents.images.geometry import convert_box
from railway_engine.documents.parse.contracts import validate
from railway_engine.documents.parse.geometry import PageGeometry
from railway_engine.documents.parse.publication import stable_id

from .numbers import column_has_context, nfc, parse_number, scaled, unit_hint
from .quality import numeric_quality, verdict_eligible, whole_visible_word

TOTALS = {"summe", "gesamt", "insgesamt", "total", "összesen", "együtt"}
DERIVED_FLAGS = {
    "symbol_zero",
    "rounded_to_zero",
    "symbol_dot",
    "not_applicable",
    "empty_cell",
    "low_reliability",
    "revised",
    "symbol_unresolved",
    "locale_unresolved",
    "ambiguous_number",
    "number_unresolved",
    "unit_unknown",
    "bbox_clipped",
    "bbox_unavailable",
    "grounding_unchecked",
    "number_ungrounded",
    "read_ocr",
    "page_needs_review",
    "total_mismatch",
    "percent_mismatch",
    "unit_conflict",
    "header_unresolved",
    "year_unresolved",
}


def _check(code, status, detail):
    return {"code": code, "status": status, "detail": detail}


class TableNormalizer:
    def __init__(self, storage=None, *, actor_context=None, native_grounding=None):
        self.storage, self.actor_context = storage, actor_context
        self.native_grounding = native_grounding

    def _words(self, draft):
        if self.storage is None or draft["source"]["media_type"] != "application/pdf":
            return {}
        import pdfplumber

        with self.storage.open(
            draft["document_key"],
            {
                "purpose": "parse",
                "evidence_id": None,
                "actor_context": self.actor_context,
            },
        ) as stream:
            data = stream.read(100_000_001)
        if len(data) > 100_000_000:
            raise ValueError("document byte limit")
        words = {}
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for page in pdf.pages:
                geometry = PageGeometry(page)
                words[page.page_number] = []
                for word in page.extract_words():
                    if not whole_visible_word(word, geometry):
                        continue
                    try:
                        box, _ = geometry.box(
                            [word["x0"], word["top"], word["x1"], word["bottom"]],
                            "PDFPLUMBER",
                        )
                    except ValueError:
                        continue
                    words[page.page_number].append((nfc(word["text"]), box))
        return words

    def normalize_tables(self, draft, options):
        validate(
            "internal-ports", dict(draft=draft, **options), "NormalizeTablesRequest"
        )
        if options["symbol_policy_version"] != "1":
            raise ValueError("unsupported symbol policy version")
        tables = deepcopy(draft["tables"])
        pages = {p["page_no"]: p for p in draft["pages"]}
        blocks = {b["block_id"]: b for b in draft["blocks"]}
        words = self._words(draft)
        native = draft["source"]["media_type"] != "application/pdf" and not draft["pages"]
        if native and tables and self.native_grounding is None:
            raise ValueError("native table grounding is required")
        native_cells = self.native_grounding(draft) if native and self.native_grounding is not None else {}
        selectors, all_checks = [], []
        for table in tables:
            if len(table["pages"]) != (0 if native else 1):
                raise ValueError(
                    "multi-page table merging is deferred; retain separate structural tables"
                )
            page_no = None if native else table["pages"][0]
            page = None if native else pages[page_no]
            block = blocks[table["block_id"]]
            cells, checks = table["cells"], []
            def native_cell(cell):
                return native_cells.get(f"{table['table_id']}:{cell['r']}:{cell['c']}", {})
            def native_verified(cell):
                proof = native_cell(cell)
                return (proof.get("selector") is not None and proof.get("quote") == cell["text_raw"]
                        and proof.get("numeric_allowed") is True)
            occupied = set()
            for cell in cells:
                if len(occupied) + cell["rowspan"] * cell["colspan"] > 50000:
                    raise ValueError("expanded table grid limit")
                if cell["rowspan"] * cell["colspan"] > 50000:
                    raise ValueError("table span limit")
                slots = {
                    (r, c)
                    for r in range(cell["r"], cell["r"] + cell["rowspan"])
                    for c in range(cell["c"], cell["c"] + cell["colspan"])
                }
                if slots & occupied:
                    raise ValueError("overlapping structural cells")
                occupied |= slots
            headers = [c for c in cells if c["is_header"]]
            for header in headers:
                header["text_norm"] = nfc(header["text_raw"])
            def grounded_header(header):
                if native:
                    return native_verified(header)
                if header["bbox"] is None or page_no not in words:
                    return False
                x0, y0, x1, y1 = header["bbox"]
                text = " ".join(t for t, box in words[page_no]
                                if x0 <= box[0] and box[2] <= x1
                                and y0 <= box[1] and box[3] <= y1)
                return " ".join(header["text_norm"].split()) == text
            half_steps = {}
            for cell in cells:
                cell["text_norm"] = nfc(cell["text_raw"])
                # Rebuild header paths from spanning cells; preserve explicit reader paths.
                if not cell["row_path"]:
                    cell["row_path"] = [
                        h["text_norm"]
                        for h in sorted(headers, key=lambda h: h["c"])
                        if h["c"] < cell["c"]
                        and h["r"] <= cell["r"] < h["r"] + h["rowspan"]
                    ]
                if not cell["col_path"]:
                    cell["col_path"] = [
                        h["text_norm"]
                        for h in sorted(headers, key=lambda h: h["r"])
                        if h["r"] < cell["r"]
                        and h["c"] <= cell["c"] < h["c"] + h["colspan"]
                    ]
                if cell["is_header"]:
                    continue
                text = cell["text_norm"]
                # Only explicit reader footnote references are removed; never guess digits away.
                for ref in cell["footnote_refs"]:
                    for marker in (
                        "[" + ref + "]",
                        "(" + ref + ")",
                        "*" if ref == "*" else "[" + ref + "]",
                    ):
                        if text.endswith(marker):
                            text = text[: -len(marker)].rstrip()
                column = [
                    c["text_raw"]
                    for c in cells
                    if c["c"] == cell["c"] and not c["is_header"]
                ]
                parsed = parse_number(
                    text,
                    options["locale"],
                    options["publisher_family"],
                    column_context=column_has_context(column, options["locale"]),
                )
                old_flags = [
                    flag for flag in cell["flags"] if flag not in DERIVED_FLAGS
                ]
                cell.update(parsed, locale=options["locale"])
                cell["flags"] = list(dict.fromkeys(old_flags + cell["flags"]))
                candidates = [
                    ("cell", text),
                    ("column_header", " ".join(cell["col_path"])),
                    ("row_header", " ".join(cell["row_path"])),
                    ("title", table["title"]),
                ]
                candidates.extend(
                    ("caption", b["text"])
                    for b in draft["blocks"]
                    if b["kind"] == "caption"
                    and b["parent_block_id"] == block["block_id"]
                )
                candidates.extend(
                    ("footnote", blocks[ref]["text"])
                    for ref in cell["footnote_refs"]
                    if ref in blocks
                )
                cell.update(unit="unknown", scale="1", unit_source="unknown")
                for source, candidate in candidates:
                    hint = unit_hint(candidate)
                    if hint:
                        cell.update(unit=hint[0], scale=hint[1], unit_source=source)
                        break
                if cell["unit"] == "unknown":
                    cell["flags"].append("unit_unknown")
                hints = {hint for _, candidate in candidates if (hint := unit_hint(candidate))}
                currencies = set(re.findall(r"\b(?:EUR|HUF|USD|GBP|CHF)\b", " ".join(candidate or "" for _, candidate in candidates)))
                if len(currencies) > 1 or len({unit for unit, _ in hints if unit != "unknown"}) > 1 or len({scale for _, scale in hints if scale != "1"}) > 1:
                    cell["flags"].append("unit_conflict")
                # Associations must have a located header with the same text.
                located_rows = [h["text_norm"] for h in headers if grounded_header(h) and h["c"] < cell["c"] and h["r"] <= cell["r"] < h["r"] + h["rowspan"]]
                located_cols = [h["text_norm"] for h in headers if grounded_header(h) and h["r"] < cell["r"] and h["c"] <= cell["c"] < h["c"] + h["colspan"]]
                if not any(s.strip() for s in cell["row_path"]) or any(s not in located_rows for s in cell["row_path"]) or any(s not in located_cols for s in cell["col_path"]):
                    cell["flags"].append("header_unresolved")
                years = set(re.findall(r"(?<!\d)(?:18|19|20|21)\d{2}(?!\d)", " ".join(located_rows + located_cols)))
                if len(years) != 1:
                    cell["flags"].append("year_unresolved")
                if cell["value_num"] is not None:
                    printed = cell["value_num"]
                    with localcontext() as context:
                        context.prec = max(64, len(printed) + 16)
                        half_steps[(cell["r"], cell["c"])] = (
                            Decimal(10) ** Decimal(printed).as_tuple().exponent
                            * Decimal(cell["scale"])
                            / 2
                        )
                    cell["value_num"] = scaled(printed, cell["scale"])
                    if cell["unit"] == "%":
                        cell["value_kind"] = "percent"
                if native:
                    cell["bbox"] = cell["bbox_norm"] = None
                elif cell["bbox"] is not None:
                    region = convert_box(
                        cell["bbox"],
                        cropbox=[0, 0, page["width_pt"], page["height_pt"]],
                        page_no=page_no,
                        origin="display_top_left",
                    )
                    if region["bbox"] != cell["bbox"]:
                        cell["flags"].append("bbox_clipped")
                    cell["bbox"], cell["bbox_norm"] = (
                        region["bbox"],
                        region["bbox_norm"],
                    )
                else:
                    cell["bbox_norm"] = None
                    cell["flags"].append("bbox_unavailable")
                # Require the entire raw value inside its own cell; matching digits elsewhere is insufficient.
                if native:
                    if native_verified(cell):
                        cell["strength"] = "native_verified"
                    else:
                        cell.update(value_num=None, missing_reason=None, publisher_status=None, value_kind="text",
                                    strength="text_layer_unchecked")
                        cell["flags"].append("grounding_unchecked")
                elif cell["source"] == "text_layer":
                    cell["strength"] = "text_layer_unchecked"
                    if page_no not in words or cell["bbox"] is None:
                        cell["flags"].append("grounding_unchecked")
                    else:
                        x0, y0, x1, y1 = cell["bbox"]
                        inside = " ".join(
                            text
                            for text, box in words[page_no]
                            if x0 - 0.5 <= box[0]
                            and box[2] <= x1 + 0.5
                            and y0 - 0.5 <= box[1]
                            and box[3] <= y1 + 0.5
                        )
                        target = " ".join(nfc(cell["text_raw"]).split())
                        if target == inside and page["status"] in {
                            "accepted",
                            "accepted_with_flags",
                        }:
                            cell["strength"] = "text_layer_verified"
                        else:
                            cell["flags"].append("number_ungrounded")
                elif cell["source"] == "ocr":
                    cell["strength"] = "ocr_read"
                    cell["flags"].append("read_ocr")
                else:
                    cell["flags"].append("grounding_unchecked")
                if not native and page["status"] in {"needs_review", "failed"}:
                    cell["flags"].append("page_needs_review")
                if native:
                    if native_cell(cell).get("selector") is not None:
                        selectors.append(deepcopy(native_cell(cell)["selector"]))
                else:
                    selectors.append(
                    {
                        "selector_type": "table_cell",
                        "document_key": draft["document_key"],
                        "reading_id": draft["parse"]["parse_run_id"],
                        "table_id": stable_id(
                            draft["parse"]["parse_run_id"], "table", table["table_id"]
                        ),
                        "r": cell["r"],
                        "c": cell["c"],
                        "page": page_no,
                        "bbox": cell["bbox"],
                        "bbox_norm": cell["bbox_norm"],
                        "text_raw": cell["text_raw"],
                    }
                )
            checks.extend(_arithmetic_checks(cells, half_steps))
            # Arithmetic and association checks run before the final strength gate.
            for cell in cells:
                if not cell["is_header"]:
                    cell["strength"] = numeric_quality(cell, None if native else page["status"],
                        draft["source"]["retention"], native_grounded=native and native_verified(cell))["effective_strength"]
            if native:
                checks.append(_check("native_source_replay_v1", "pass", "original cells and headers replayed; no page geometry"))
            checks.append(_check("numeric_quality_v1", "pass", "fresh normalization; critical flags downgrade numeric strength"))
            for code in (
                "unit_unknown",
                "number_ungrounded",
                "grounding_unchecked",
                "bbox_unavailable",
            ):
                count = sum(code in c["flags"] for c in cells)
                if count:
                    checks.append(_check(code, "flag", f"{count} cells"))
            checks.append(
                _check(
                    "table_normalization",
                    "pass",
                    "publisher policy 1; exact decimal strings",
                )
            )
            table["checks"] = checks
            table["unit_source"] = ",".join(
                sorted({c["unit_source"] for c in cells if not c["is_header"]})
            )
            all_checks.extend(checks)
        cells = [c for table in tables for c in table["cells"]]
        result = {
            "tables": tables,
            "cells": cells,
            "evidence_selectors": selectors,
            "checks": all_checks,
            "counts": {
                "tables": len(tables),
                "cells": len(cells),
                "flags": sum(len(c["flags"]) for c in cells),
            },
        }
        return validate("internal-ports", result, "NormalizedTables")


def _is_total(path):
    return bool(path) and nfc(path[-1]).strip().casefold().rstrip(":") in TOTALS


def _arithmetic_checks(cells, half_steps):
    checks = []
    data = [c for c in cells if not c["is_header"]]

    def compare(parts, expected, target=None, code="total_mismatch"):
        if (
            not parts
            or any(c["value_num"] is None for c in parts)
            or (target and target["value_num"] is None)
        ):
            checks.append(
                _check(
                    "total_incomplete" if target else "percent_incomplete",
                    "not_run",
                    "missing or unresolved members",
                )
            )
            return
        units = {c["unit"] for c in parts + ([target] if target else [])}
        if len(units) != 1 or "unknown" in units:
            checks.append(
                _check("total_incompatible", "not_run", "unknown or differing units")
            )
            return
        with localcontext() as context:
            context.prec = 1024
            total = sum((Decimal(c["value_num"]) for c in parts), Decimal(0))
            tolerance = sum((half_steps[(c["r"], c["c"])] for c in parts), Decimal(0))
            mismatch = abs(total - Decimal(expected)) > tolerance
        checks.append(
            _check(
                code if mismatch else code.replace("mismatch", "check"),
                "flag" if mismatch else "pass",
                f"{len(parts)} members; difference {abs(total - Decimal(expected))}; tolerance {tolerance}",
            )
        )
        if mismatch:
            for c in [target] if target else parts:
                c["flags"].append(code)

    for total in data:
        for axis, path, other in (("r", "row_path", "c"), ("c", "col_path", "r")):
            if not _is_total(total[path]):
                continue
            previous = [
                c[axis]
                for c in data
                if c[other] == total[other]
                and c[axis] < total[axis]
                and _is_total(c[path])
            ]
            start = max(previous, default=-1)
            parts = [
                c
                for c in data
                if c[other] == total[other]
                and start < c[axis] < total[axis]
                and not _is_total(c[path])
            ]
            compare(parts, total["value_num"] or "0", total)
    for column in sorted({c["c"] for c in data if c["unit"] == "%"}):
        parts = [c for c in data if c["c"] == column and not _is_total(c["row_path"])]
        compare(parts, "100", code="percent_mismatch")
    for c in data:
        c["flags"] = list(dict.fromkeys(c["flags"]))
    return checks


def normalize_tables(draft, options):
    # The frozen pure port has no byte-source parameter. Flag unverified grounding;
    # bound production composition supplies TableNormalizer(storage) instead.
    return TableNormalizer().normalize_tables(draft, options)

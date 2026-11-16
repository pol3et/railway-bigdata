"""Frozen publisher decoders. Missing positions never become numeric values."""

import csv
import hashlib
import io
import itertools
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

VERSION = "1"
HEADER = [
    "DATAFLOW",
    "LAST UPDATE",
    "freq",
    "unit",
    "geo",
    "TIME_PERIOD",
    "OBS_VALUE",
    "OBS_FLAG",
    "CONF_STATUS",
]
NATIONAL_HEADER = [
    "Year",
    "Number of passengers carried, million train",
    "Number of passengers carried, million bus",
    "Number of passengers carried, ship, thousand passengers",
    "Number of passengers carried, airplane, thousand passengers",
    "Number of passengers carried, million altogether",
    "Passenger kilometres, million train",
    "Passenger kilometres, million bus",
    "Passenger kilometres, million ship",
    "Passenger kilometres, million airplane",
    "Passenger kilometres, million altogether",
]
NATIONAL_TITLE = "24.1.1.16. Interurban passenger transport by mode of transport"
DATASETS = {"rail_pa_total": "A", "rail_pa_quartal": "Q", "sza0016": "A", "rail_go_total": "A"}
POPULATION = {
    "rail_go_total": None,
    "rail_pa_total": None,
    "rail_pa_quartal": "Detailed reporting only",
    "sza0016": "Interurban passenger transport",
}
UNITS = {"MIO_PKM": "1000000", "THS_PAS": "1000", "MIO_PAS": "1000000", "THS_T": "1000", "MIO_TKM": "1000000"}


class SchemaDrift(ValueError):
    code = "SOURCE_SCHEMA_CHANGED"
    pause_source = True


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()


def xml_root(data):
    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise SchemaDrift("XML declarations are not supported")
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise SchemaDrift("Invalid metadata XML") from exc


def read_toc(data):
    entries = {}
    for node in xml_root(data).iter():
        fields = {x.tag.split("}")[-1]: x.text for x in node}
        code = fields.get("code")
        if code in DATASETS and code != "sza0016":
            try:
                entries[code] = {
                    "values": int(fields["values"]),
                    "last_update": fields["lastUpdate"],
                    "last_modified": fields["lastModified"],
                    "start": fields["dataStart"],
                    "end": fields["dataEnd"],
                }
            except (KeyError, ValueError, TypeError) as exc:
                raise SchemaDrift("TOC fields changed") from exc
    if not entries:
        raise SchemaDrift("Statistics datasets absent from TOC")
    return entries


def structure_codes(data, dataset):
    root = xml_root(data)
    ds = [
        x
        for x in root.iter()
        if x.tag.split("}")[-1] == "DataStructure"
        and x.attrib.get("id", "").lower() == dataset
    ]
    if len(ds) != 1:
        raise SchemaDrift("Expected data structure is absent")
    dimensions = [
        x.attrib.get("id")
        for x in ds[0].iter()
        if x.tag.split("}")[-1] in ("Dimension", "TimeDimension")
    ]
    if dimensions != ["freq", "unit", "geo", "TIME_PERIOD"]:
        raise SchemaDrift("Publisher dimension order changed")
    return {
        x.attrib["id"]: {c.attrib["id"] for c in x if c.tag.split("}")[-1] == "Code"}
        for x in root.iter()
        if x.tag.split("}")[-1] == "Codelist"
    }


def period_range(period):
    if not re.fullmatch(r"\d{4}(-Q[1-4])?", period):
        raise SchemaDrift("Invalid native period")
    year = int(period[:4])
    month = 1 if len(period) == 4 else (int(period[-1]) - 1) * 3 + 1
    try:
        start = date(year, month, 1)
        end = (
            date(year + 1, 1, 1)
            if month == 10 or len(period) == 4
            else date(year, month + 3, 1)
        )
    except ValueError as exc:
        raise SchemaDrift("Invalid period range") from exc
    return {"start": start.isoformat(), "end": end.isoformat()}


def period_axis(first, last):
    frequency = "A" if len(first) == 4 else "Q"
    if len(first) != len(last):
        raise SchemaDrift("Mixed native grain")
    return [
        str(y) if frequency == "A" else f"{y}-Q{q}"
        for y in range(int(first[:4]), int(last[:4]) + 1)
        for q in ([1] if frequency == "A" else range(1, 5))
        if first <= (str(y) if frequency == "A" else f"{y}-Q{q}") <= last
    ]


def map_value(raw, obs_flag="", conf_status="", *, national=False):
    flags = list(dict.fromkeys(obs_flag.split() + conf_status.split()))
    normalized = (
        raw.strip().replace("\xa0", " ").replace(" ", "").replace(",", ".")
        if national
        else raw.strip()
    )
    letters = set("".join(flags).lower())
    missing = normalized in ("", ":", "..")
    if ("z" in letters or "c" in letters) and not missing:
        raise SchemaDrift("Numeric value conflicts with missing flag")
    if missing:
        reason = (
            "not_applicable"
            if "z" in letters
            else "suppressed"
            if "c" in letters
            else "not_observed"
        )
        return {
            "value_num": None,
            "value_raw": raw,
            "value_status": None,
            "missing_reason": reason,
            "missing_detail": None,
            "cell_flags": [],
            "flags": flags + ([":"] if normalized == ":" and ":" not in flags else []),
        }
    if (
        not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", normalized)
        or len(normalized) > 256
    ):
        raise SchemaDrift("Expected finite publisher decimal")
    number = format(Decimal(normalized), "f")
    number = number.removeprefix("+")
    if not re.fullmatch(r"-?(0|[1-9][0-9]*)(\.\d+)?", number):
        raise SchemaDrift("Decimal transport is invalid")
    status = (
        "estimated_publisher"
        if letters & {"e", "s", "f"}
        else "provisional"
        if "p" in letters
        else "observed"
    )
    return {
        "value_num": number,
        "value_raw": raw,
        "value_status": status,
        "missing_reason": None,
        "missing_detail": None,
        "cell_flags": ["break"] if "b" in letters else [],
        "flags": flags,
    }


@dataclass
class Cell:
    dimensions: dict
    period: str
    value_num: str | None
    value_raw: str | None
    value_status: str | None
    missing_reason: str | None
    missing_detail: str | None
    cell_flags: list
    flags: list
    attributes: dict
    locator: dict
    population_note: str | None

    @property
    def series_key(self):
        return ".".join(self.dimensions[k] for k in ("freq", "unit", "geo"))

    @property
    def valid_period(self):
        return period_range(self.period)

    def values(self):
        return {
            k: getattr(self, k)
            for k in (
                "value_num",
                "value_raw",
                "value_status",
                "missing_reason",
                "missing_detail",
                "cell_flags",
                "flags",
                "attributes",
            )
        }


@dataclass
class Batch:
    dataset: str
    artifact_sha: str
    byte_count: int
    cells: list[Cell]
    counters: dict
    diagnostics: list
    config_digest: str


def _table(data, dataset):
    national = dataset == "sza0016"
    encoding = "iso-8859-2" if national else "utf-8-sig"
    try:
        rows = list(
            csv.reader(
                io.StringIO(data.decode(encoding), newline=""),
                delimiter=";" if national else ",",
                strict=True,
            )
        )
    except (UnicodeError, csv.Error) as exc:
        raise SchemaDrift("Publisher encoding or CSV changed") from exc
    if national:
        if (
            len(rows) < 3
            or rows[0] != [NATIONAL_TITLE] + [""] * 10
            or rows[1] != NATIONAL_HEADER
        ):
            raise SchemaDrift("KSH title or column schema changed")
        header = rows[1]
        rows = rows[2:]
    else:
        if not rows or rows[0] != HEADER:
            raise SchemaDrift("Eurostat SDMX-CSV header changed")
        header = rows[0]
        rows = rows[1:]
    if not rows or any(len(row) != len(header) for row in rows):
        raise SchemaDrift("Empty dataset or changed row width")
    return header, rows, encoding


def configuration_digest(dataset):
    return digest(
        {
            "parser_version": VERSION,
            "dataset": dataset,
            "header": NATIONAL_HEADER if dataset == "sza0016" else HEADER,
            "dimensions": ["freq", "unit", "geo"],
            "missing": "complete-snapshot-domain/1",
            "status_policy": "M-3.18-F5/1",
            "break_threshold": "0.25",
        }
    )


def parse_bytes(data, dataset):
    if dataset not in DATASETS:
        raise SchemaDrift("Dataset outside checkpoint slice")
    header, rows, encoding = _table(data, dataset)
    cells = []
    seen = set()
    counters = Counter(
        source_rows=len(rows),
        source_values=0,
        source_missing=0,
        absent_cells=0,
        flags_collected=1,
    )
    header_digest = digest(header)
    for ordinal, row in enumerate(rows, 1):
        if dataset == "sza0016":
            year = row[0]
            if not re.fullmatch(r"\d{4}", year):
                raise SchemaDrift("Invalid KSH year")
            records = [
                (
                    {"freq": "A", "unit": unit, "geo": "HU"},
                    year,
                    row[index],
                    "",
                    "",
                    header[index],
                    {},
                )
                for index, unit in ((1, "MIO_PAS"), (6, "MIO_PKM"))
            ]
        else:
            d = dict(zip(header, row))
            dims = {k: d[k] for k in ("freq", "unit", "geo")}
            if (
                d["DATAFLOW"] != f"ESTAT:{dataset.upper()}(1.0)"
                or dims["freq"] != DATASETS[dataset]
            ):
                raise SchemaDrift("Dataflow or frequency changed")
            if dims["unit"] not in ("MIO_PKM", "THS_PAS", "THS_T", "MIO_TKM") or not re.fullmatch(
                r"[A-Z][A-Z0-9_]{1,30}", dims["geo"]
            ):
                raise SchemaDrift("Unknown unit or geography encoding")
            records = [
                (
                    dims,
                    d["TIME_PERIOD"],
                    d["OBS_VALUE"],
                    d["OBS_FLAG"],
                    d["CONF_STATUS"],
                    "OBS_VALUE",
                    {
                        "LAST UPDATE": d["LAST UPDATE"],
                        "OBS_FLAG": d["OBS_FLAG"],
                        "CONF_STATUS": d["CONF_STATUS"],
                    },
                )
            ]
        for dims, period, raw, obs, conf, column, attributes in records:
            period_range(period)
            if (len(period) == 4) != (dims["freq"] == "A"):
                raise SchemaDrift("Period differs from frequency")
            key = tuple(dims.values()) + (period,)
            if key in seen:
                raise SchemaDrift("Duplicate series/period cell")
            seen.add(key)
            values = map_value(raw, obs, conf, national=dataset == "sza0016")
            counters[
                "source_values" if values["value_num"] is not None else "source_missing"
            ] += 1
            locator = {
                "selector_type": "csv_cell",
                "key": (
                    {"Year": period}
                    if dataset == "sza0016"
                    else dict(dims, TIME_PERIOD=period)
                ),
                "column": column,
                "row_ordinal": ordinal,
                "header_digest": header_digest,
                "encoding": encoding,
            }
            cells.append(
                Cell(
                    dims,
                    period,
                    **values,
                    attributes=attributes,
                    locator=locator,
                    population_note=POPULATION[dataset],
                )
            )
    if dataset != "sza0016":
        periods = period_axis(
            min(c.period for c in cells), max(c.period for c in cells)
        )
        series = {c.series_key: c.dimensions for c in cells}
        for dims in series.values():
            for period in periods:
                if tuple(dims.values()) + (period,) in seen:
                    continue
                locator = {
                    "selector_type": "csv_cell",
                    "key": dict(dims, TIME_PERIOD=period),
                    "column": "OBS_VALUE",
                    "row_ordinal": 0,
                    "header_digest": header_digest,
                    "encoding": encoding,
                }
                cells.append(
                    Cell(
                        dict(dims),
                        period,
                        None,
                        None,
                        None,
                        "not_observed",
                        "No row in complete publisher snapshot",
                        [],
                        [],
                        {"row_absent": True},
                        locator,
                        POPULATION[dataset],
                    )
                )
                counters["absent_cells"] += 1
    else:
        counters["source_rows"] = len(rows) * 2
    counters.update(
        observations=len(cells),
        not_applicable=sum(c.missing_reason == "not_applicable" for c in cells),
        gaps=sum(c.missing_reason == "not_observed" for c in cells),
        expected_cells=sum(c.missing_reason != "not_applicable" for c in cells),
        series=len({c.series_key for c in cells}),
        publisher_rows=len(rows),
    )
    diagnostics = []
    if dataset == "sza0016":
        for unit in ("MIO_PKM", "MIO_PAS"):
            train = sorted(
                (c for c in cells if c.dimensions["unit"] == unit),
                key=lambda c: c.period,
            )
            for old, new in itertools.pairwise(train):
                if (
                    int(new.period) - int(old.period) == 1
                    and old.value_num
                    and new.value_num
                    and Decimal(old.value_num) != 0
                ):
                    before, after = Decimal(old.value_num), Decimal(new.value_num)
                    if abs(after - before) > abs(before) * Decimal("0.25"):
                        diagnostics.append(
                            {
                                "code": "possible_break",
                                "period": new.period,
                                "series_key": new.series_key,
                                "previous_value": old.value_num,
                                "value": new.value_num,
                                "locator": new.locator,
                            }
                        )
    return Batch(
        dataset,
        hashlib.sha256(data).hexdigest(),
        len(data),
        cells,
        dict(counters),
        diagnostics,
        configuration_digest(dataset),
    )


def reconcile(batch, declared_values):
    return {
        "source_rows": batch.counters["source_rows"],
        "source_values": batch.counters["source_values"],
        "source_missing": batch.counters["source_missing"],
        "declared_values": declared_values,
        "matches": batch.counters["source_values"] == declared_values,
    }


def decode_window(stream, locator, options):
    data = stream.read()
    dataset = (
        "sza0016"
        if locator["encoding"] == "iso-8859-2"
        else (
            "rail_pa_quartal" if b"RAIL_PA_QUARTAL" in data[:500] else "rail_pa_total"
        )
    )
    header, rows, _ = _table(data, dataset)
    if locator["header_digest"] != digest(header) or locator["column"] not in header:
        raise SchemaDrift("Locator does not match publisher header")
    key = locator["key"]
    matches = [
        i
        for i, row in enumerate(rows)
        if all(dict(zip(header, row)).get(k) == v for k, v in key.items())
    ]
    if len(matches) != 1:
        raise ValueError("Publisher row is absent or not unique")
    focus = matches[0]
    if locator["row_ordinal"] != focus + 1:
        raise ValueError("Locator ordinal differs from key")
    columns = options["columns"] or header
    if not set(columns) <= set(header) or locator["column"] not in columns:
        raise ValueError("Window must include known columns and focused column")
    indexes = [header.index(c) for c in columns]
    start = max(0, focus - options["rows_before"])
    end = min(len(rows), focus + options["rows_after"] + 1)
    return {
        "header": columns,
        "rows": [[r[i] for i in indexes] for r in rows[start:end]],
        "focus": {"r": focus - start, "c": columns.index(locator["column"])},
        "flags_legend": {
            "b": "Break in series",
            "p": "Provisional",
            "e": "Publisher estimate",
            "C": "Confidential",
            "z": "Not applicable",
        },
    }

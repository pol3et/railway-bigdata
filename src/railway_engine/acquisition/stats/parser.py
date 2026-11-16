"""Compatibility facade over reviewed profiles and shared lexical decoders.

Acquisition metadata and legacy window dispatch stay here until PR 3. The
immutable pre-registry decoder lives in legacy.py solely as a regression lock.
"""
import xml.etree.ElementTree as ET

from .common import (Batch, Cell, SchemaDrift, digest, map_value, period_axis, period_range)
from .registry import decode, get_profile
from .tabular import table

VERSION = "1"
# Preserve the public v1 inventory/order; adding a registry profile does not
# opt it into the old acquisition and publication identity.
DATASETS = {name: get_profile(name).config["period"]["frequency"]
            for name in ("rail_pa_total", "rail_pa_quartal", "sza0016", "rail_go_total")}
POPULATION = {name: get_profile(name).config["population_note"]
              for name in ("rail_go_total", "rail_pa_total", "rail_pa_quartal", "sza0016")}
_scales = {unit: scale for name in DATASETS
           for unit, scale in get_profile(name).config["unit_multipliers"].items()}
UNITS = {unit: _scales[unit] for unit in ("MIO_PKM", "THS_PAS", "MIO_PAS", "THS_T", "MIO_TKM")}
HEADER = get_profile("rail_pa_total").config["table"]["header"]
NATIONAL_HEADER = get_profile("sza0016").config["table"]["header"]
NATIONAL_TITLE = get_profile("sza0016").config["table"]["title_rows"][0][0]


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


def _profile(dataset):
    profile = get_profile(dataset)
    if not profile.compatibility:
        raise SchemaDrift("Revised profiles require profile-aware publication and job binding")
    return profile


def _table(data, dataset):
    return table(data, _profile(dataset))


def configuration_digest(dataset):
    return _profile(dataset).config_digest


def parse_bytes(data, dataset):
    return decode(data, None, _profile(dataset))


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

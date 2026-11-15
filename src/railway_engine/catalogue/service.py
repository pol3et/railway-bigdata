"""Deterministic catalogue search, native binding choice and honest coverage."""

import base64
import hashlib
import json
import re
import unicodedata
from decimal import Decimal

from psycopg.rows import tuple_row


class CatalogueError(ValueError):
    def __init__(self, code, message="", candidates=()):
        self.code, self.candidates = code, list(candidates)
        super().__init__(code + (": " + message if message else ""))


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _words(text):
    return re.findall(r"\w+", normalize(text))


def _contains(text, phrase):
    words, target = _words(text), _words(phrase)
    return bool(target) and any(
        words[i : i + len(target)] == target for i in range(len(words))
    )


def periods(frequency, first, last):
    def number(value):
        patterns = {
            "A": r"([0-9]{4})",
            "Q": r"([0-9]{4})-Q([1-4])",
            "M": r"([0-9]{4})-(0[1-9]|1[0-2])",
        }
        match = re.fullmatch(patterns.get(frequency, r"(?!)"), value)
        if not match or int(match[1]) == 0:
            raise CatalogueError("INVALID_PERIOD")
        factor = {"A": 1, "Q": 4, "M": 12}[frequency]
        return int(match[1]) * factor + (int(match[2]) - 1 if frequency != "A" else 0)

    start, stop = number(first), number(last)
    factor = {"A": 1, "Q": 4, "M": 12}[frequency]
    if stop < start or stop - start + 1 > 100 * factor:
        raise CatalogueError("INVALID_PERIOD_SPAN")
    return [
        str(n)
        if frequency == "A"
        else f"{n // factor:04d}-Q{n % factor + 1}"
        if frequency == "Q"
        else f"{n // factor:04d}-{n % factor + 1:02d}"
        for n in range(start, stop + 1)
    ]


class Catalogue:
    def __init__(self, snapshot):
        self.snapshot = snapshot
        if len(snapshot["observations"]) > 50000:
            raise CatalogueError(
                "COVERAGE_LIMIT", "Coverage snapshot exceeds 50000 native cells"
            )
        self.metrics = {
            m["metric_key"]: m for m in snapshot["metrics"] if m["status"] == "accepted"
        }
        mids = {m["id"] for m in self.metrics.values()}
        self.semantics = {
            s["id"]: s for s in snapshot["semantics"] if s["status"] == "accepted"
        }
        self.bindings = {
            b["binding_key"]: b
            for b in snapshot["bindings"]
            if b["status"] == "accepted"
            and b["metric_id"] in mids
            and b["semantics_id"] in self.semantics
        }
        self.observations = {
            (o["series_id"], o["period_key"]): o for o in snapshot["observations"]
        }
        self.terms = [t for t in snapshot["terms"] if t["status"] == "accepted"]

    @classmethod
    def from_connection(cls, db, *, system_asof=None, source_asof=None):
        """Trusted host clocks only; public search/as_of remains null-only."""
        with db.cursor(row_factory=tuple_row) as cur:
            row = cur.execute(
                """SELECT catalog.read_reference(
                coalesce(%s::timestamptz,statement_timestamp()),
                coalesce(%s::timestamptz,statement_timestamp()))""",
                (system_asof, source_asof),
            ).fetchone()
        return cls(row[0])

    def _binding(self, key):
        if key in self.bindings:
            return self.bindings[key]
        for b in self.bindings.values():
            if b["id"] == key:
                return b
        raise CatalogueError(
            "BINDING_UNAVAILABLE", "Binding is unknown, unaccepted or retired"
        )

    def _metric(self, key):
        for m in self.metrics.values():
            if key in (m["metric_key"], m["id"]):
                return m
        raise CatalogueError("METRIC_UNAVAILABLE")

    def _series(self, binding):
        return [
            s
            for s in self.snapshot["series"]
            if s["dataset_id"] == binding["dataset_id"]
            and s["frequency"] == binding["frequency"]
            and all(
                s["dimensions"].get(k) == v for k, v in binding["native_filter"].items()
            )
        ]

    def _geos(self, binding):
        return sorted(
            {
                s["dimensions"][binding["dimension_map"]["geo"]]
                for s in self._series(binding)
            }
        )

    @staticmethod
    def _validate_geos(geos):
        if (
            not isinstance(geos, list)
            or not 1 <= len(geos) <= 30
            or any(not isinstance(g, str) or not g or len(g) > 120 for g in geos)
            or len(set(geos)) != len(geos)
        ):
            raise CatalogueError("INVALID_GEOGRAPHIES")

    def coverage(self, binding_id, geos, period_from, period_to):
        b = self._binding(binding_id)
        self._validate_geos(geos)
        axis = periods(b["frequency"], period_from, period_to)
        series = self._series(b)
        cells, gaps, not_applicable, missing, by_geo = 0, 0, 0, [], {}
        for geo in geos:
            matches = [
                s for s in series if s["dimensions"][b["dimension_map"]["geo"]] == geo
            ]
            if len(matches) > 1:
                raise CatalogueError(
                    "AMBIGUOUS_GRAIN",
                    "Binding filter leaves more than one series per geography",
                )
            native = {
                p: o
                for (sid, p), o in self.observations.items()
                if matches and sid == matches[0]["id"]
            }
            present = sorted(p for p, o in native.items() if o["has_value"])
            geo_values, geo_missing = 0, []
            for period in axis:
                o = native.get(period)
                if o and o["has_value"]:
                    cells += 1
                    geo_values += 1
                    continue
                reason = (
                    o["missing_reason"]
                    if o
                    else "not_covered"
                    if not matches
                    else "outside_span"
                    if native and (period < min(native) or period > max(native))
                    else "not_observed"
                )
                if reason == "not_applicable":
                    not_applicable += 1
                    continue
                gaps += 1
                item = {
                    "geo": geo,
                    "period": period,
                    "missing_reason": reason or "not_observed",
                }
                missing.append(item)
                geo_missing.append(item)
            by_geo[geo] = {
                "cells_observed": geo_values,
                "gap_count": len(geo_missing),
                "first_observed": present[0] if present else None,
                "last_observed": present[-1] if present else None,
            }
        return {
            "requested_geos": geos,
            "period_from": period_from,
            "period_to": period_to,
            "cells_expected": len(geos) * len(axis),
            "cells_observed": cells,
            "gap_count": gaps,
            "not_applicable": not_applicable,
            "missing": missing,
            "by_geo": by_geo,
        }

    def _entry(self, b):
        sem = self.semantics[b["semantics_id"]]
        ids = {s["id"] for s in self._series(b)}
        obs = [o for o in self.snapshot["observations"] if o["series_id"] in ids]
        axis = sorted({o["period_key"] for o in obs})
        return {
            "binding_id": b["binding_key"],
            "binding_version_id": b["id"],
            "publisher_id": b["publisher_id"],
            "publisher_label": b["publisher_label"],
            "comparability_class": b["comparability_class"],
            "compiled_from": b["compiled_from_source_ids"],
            "native_frequencies": [b["frequency"]],
            "rollups": [],
            "geos": self._geos(b),
            "period_min": axis[0] if axis else None,
            "period_max": axis[-1] if axis else None,
            "flags_used": sorted({f for o in obs for f in o["flags"]}),
            "unit": sem["unit_code"],
            "scale_to_base": sem["scale_to_base"],
            "conversion_scale": b["conversion_scale"],
            "conversion_offset": b["conversion_offset"],
            "dimension_map": b["dimension_map"],
            "population_note": b["population_note"],
            "definition_note": b["definition_note"],
        }

    def select_binding(
        self,
        metric_id,
        geos,
        frequency,
        period_from,
        period_to,
        *,
        binding_id=None,
        rollup_to=None,
        other_publishers="none",
        as_of=None,
    ):
        if rollup_to is not None or other_publishers != "none" or as_of is not None:
            raise CatalogueError(
                "DEFERRED_FEATURE",
                "Roll-ups, publisher checks and public as-of are unavailable",
            )
        self._validate_geos(geos)
        periods(frequency, period_from, period_to)
        named = self._binding(binding_id) if binding_id is not None else None
        metric = self._metric(metric_id)
        candidates = [
            b
            for b in self.bindings.values()
            if b["metric_id"] == metric["id"] and b["frequency"] == frequency
        ]
        if named:
            if named["metric_id"] != metric["id"]:
                raise CatalogueError("BINDING_METRIC_MISMATCH")
            if named["frequency"] != frequency:
                raise CatalogueError("UNSUPPORTED_FREQUENCY")
            chosen, reason = named, "Named binding; missing cells remain missing."
        else:
            policies = [
                p
                for p in self.snapshot["policies"]
                if p["metric_id"] == metric["id"] and p["status"] == "accepted"
            ]
            if len(policies) != 1:
                raise CatalogueError(
                    "AMBIGUOUS_PRIMARY", "No single accepted preference policy"
                )
            policy = policies[0]
            class_key = policy["scope"].get("primary_classes", {}).get(frequency)
            rules = {
                r["binding_id"]: r
                for r in self.snapshot["rules"]
                if r["policy_id"] == policy["id"]
                and r["status"] == "accepted"
                and r["use_when"] == "always"
                and r["conditions"].get("frequency") == frequency
            }
            available = [
                b
                for b in candidates
                if b["comparability_class"] == class_key
                and b["id"] in rules
                and set(geos) <= set(self._geos(b))
            ]
            if not available:
                raise CatalogueError(
                    "AMBIGUOUS_PRIMARY",
                    "No comparable binding covers all requested places",
                    [b["binding_key"] for b in candidates],
                )

            def rank(b):
                coverage = self.coverage(b["binding_key"], geos, period_from, period_to)
                ids = {
                    s["id"]
                    for s in self._series(b)
                    if s["dimensions"][b["dimension_map"]["geo"]] in geos
                }
                span = len(
                    {
                        o["period_key"]
                        for o in self.snapshot["observations"]
                        if o["series_id"] in ids
                    }
                )
                return (
                    -coverage["cells_observed"],
                    -span,
                    -int(len(geos) > 1 and b["source_key"] == "eurostat-statistics"),
                    rules[b["id"]]["ordinal"],
                )

            available.sort(key=lambda b: (rank(b), b["binding_key"]))
            if len(available) > 1 and rank(available[0]) == rank(available[1]):
                raise CatalogueError(
                    "AMBIGUOUS_PRIMARY",
                    "Preference tie requires a choice",
                    [b["binding_key"] for b in available],
                )
            chosen = available[0]
            reason = "One accepted comparable native binding covers all places; ranked by requested coverage, history, EU cross-country preference and policy order."
        result = self._entry(chosen)
        result.update(
            metric_id=metric["metric_key"],
            frequency=frequency,
            binding_choice_reason=reason,
            coverage=self.coverage(chosen["binding_key"], geos, period_from, period_to),
            rolled_up_from=None,
            rollup_method=None,
            publishers_check=None,
            corroboration=None,
            related_bindings=[
                self._entry(b) for b in candidates if b["id"] != chosen["id"]
            ],
            limitations=[
                "Other publishers not checked.",
                "Related definitions are never spliced into missing cells.",
            ],
        )
        return result

    def search(
        self,
        *,
        query,
        kind="metrics",
        metric_id=None,
        binding_id=None,
        dimension_id=None,
        limit=10,
        cursor=None,
        as_of=None,
    ):
        if (
            not isinstance(query, str)
            or not 1 <= len(query) <= 240
            or kind not in ("metrics", "bindings", "dimensions")
            or type(limit) is not int
            or not 1 <= limit <= 50
        ):
            raise CatalogueError("INVALID_CATALOG_REQUEST")
        if as_of is not None:
            raise CatalogueError("DEFERRED_FEATURE")
        for value in (metric_id, binding_id, dimension_id):
            if value is not None and (
                not isinstance(value, str) or not 1 <= len(value) <= 120
            ):
                raise CatalogueError("INVALID_CATALOG_REQUEST")
        if kind == "dimensions":
            return {
                "available": False,
                "code": "DIMENSIONS_UNAVAILABLE",
                "entries": [],
                "limitations": [
                    "Dimension tables are deferred; use binding dimension maps."
                ],
            }
        if dimension_id is not None:
            raise CatalogueError("DIMENSIONS_UNAVAILABLE")
        geos = sorted(
            {
                t["target_key"]
                for t in self.terms
                if t["target_kind"] == "code" and _contains(query, t["term"])
            }
        )
        entries = []
        for metric in self.metrics.values():
            if metric_id and metric_id not in (metric["id"], metric["metric_key"]):
                continue
            score = sum(
                (Decimal(t["weight"]) + 5 * int(t["is_default"]))
                * len(_words(t["term"]))
                for t in self.terms
                if t["target_kind"] == "metric"
                and t["target_key"] == metric["metric_key"]
                and _contains(query, t["term"])
            )
            score += len(set(_words(query)) & set(_words(metric["label"])))
            if score == 0 and not metric_id and not binding_id:
                continue
            bindings = [
                self._entry(b)
                for b in self.bindings.values()
                if b["metric_id"] == metric["id"]
                and (not binding_id or binding_id in (b["binding_key"], b["id"]))
            ]
            bindings.sort(key=lambda b: b["binding_id"])
            for entry in bindings:
                requested = geos or entry["geos"][:30]
                if requested and entry["period_min"] and entry["period_max"]:
                    c = self.coverage(
                        entry["binding_id"],
                        requested,
                        entry["period_min"],
                        entry["period_max"],
                    )
                    entry["coverage"] = c | {
                        "missing": c["missing"][:8],
                        "missing_truncated": len(c["missing"]) > 8,
                    }
            if not bindings:
                continue
            item = {
                "metric_id": metric["metric_key"],
                "metric_version_id": metric["id"],
                "label": metric["label"],
                "definition": metric["definition"],
                "unit": self.semantics[metric["semantics_id"]]["unit_code"],
                "bindings": bindings,
            }
            for value in (
                [item]
                if kind == "metrics"
                else [b | {"metric_id": metric["metric_key"]} for b in bindings]
            ):
                entries.append((score, value))
        entries.sort(
            key=lambda pair: (-pair[0], pair[1].get("binding_id", pair[1]["metric_id"]))
        )
        values = [e for _, e in entries]
        fingerprint = hashlib.sha256(
            json.dumps(
                [query, kind, metric_id, binding_id, dimension_id, values],
                sort_keys=True,
            ).encode()
        ).hexdigest()
        offset = 0
        if cursor is not None:
            try:
                if not isinstance(cursor, str) or len(cursor) > 1024:
                    raise ValueError()
                state = json.loads(base64.urlsafe_b64decode(cursor))
                offset = state["offset"]
                if (
                    state["digest"] != fingerprint
                    or type(offset) is not int
                    or not 0 <= offset <= len(values)
                ):
                    raise ValueError()
            except (ValueError, KeyError, TypeError, UnicodeError) as exc:
                raise CatalogueError("INVALID_CURSOR") from exc
        next_offset = offset + limit
        token = (
            base64.urlsafe_b64encode(
                json.dumps({"digest": fingerprint, "offset": next_offset}).encode()
            ).decode()
            if next_offset < len(values)
            else None
        )
        return {
            "available": True,
            "entries": values[offset:next_offset],
            "geos": geos,
            "matched_count": len(values),
            "next_cursor": token,
            "limitations": [
                "Keyword catalogue search; term embeddings are unavailable.",
                "Other publishers not checked.",
            ],
        }

    def resolve_project_alias(self, text):
        targets = {
            t["target_key"]
            for t in self.terms
            if t["target_kind"] == "entity_type"
            and normalize(t["term"]) == normalize(text)
        }
        candidates = sorted(
            {
                p["project_id"]
                for p in self.snapshot["projects"]
                if p["target_key"] in targets
            }
        )
        status = (
            "unknown"
            if not targets
            else "unavailable"
            if not candidates
            else "resolved"
            if len(candidates) == 1
            else "ambiguous"
        )
        return {
            "status": status,
            "project_id": candidates[0] if len(candidates) == 1 else None,
            "candidates": candidates,
        }

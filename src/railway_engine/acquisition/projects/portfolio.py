"""CINEA CSVs: native identities, exact amounts, independent money grains."""

import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass
from decimal import Decimal, localcontext
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

HEADERS = {
    "projects": [
        "PROJECT_NUMBER",
        "PROJECT_ACRONYM",
        "PROJECT_TITLE",
        "PROJECT_DESCRIPTION",
        "CALL_ACRONYM",
        "CALL_DESCRIPTION",
        "CALL_YEAR",
        "FINANCIAL_FRAMEWORK",
        "PROGRAMME_DESCRIPTION",
        "PROGRAMME",
        "PROJECT_STATUS",
        "SUBPROGRAMME",
        "PROJECT_TERMINATION_DATE",
        "PROJECT_CLOSURE_DATE",
        "PROJECT_START_DATE",
        "PROJECT_END_DATE",
        "PROJECT_DURATION",
        "PROJECT_EU_FUNDING",
        "PROJECT_FICHE_LINK",
        "PROJECT_URL",
        "LOAD_DATE",
    ],
    "beneficiaries": [
        "PROJECT_NUMBER",
        "PROJECT_ACRONYM",
        "FINANCIAL_FRAMEWORK",
        "PROGRAMME",
        "SUBPROGRAMME",
        "PARTICIPANT_LEGAL_NAME",
        "PARTICIPANT_ROLE",
        "PARTICIPANT_LEGAL_STATUS",
        "SME_FLAG",
        "PARTICIPANT_CITY",
        "PARTICIPANT_NUTS_CODE",
        "PARTICIPANT_COUNTRY_CODE",
        "PARTICIPANT_COUNTRY_NAME",
        "EU_CONTRIBUTION",
        "LOAD_DATE",
    ],
    "locations": [
        "PROJECT_NUMBER",
        "PROGRAMME",
        "COUNTRY",
        "NUTS1_REGION",
        "NUTS2_REGION",
        "NUTS3_REGION",
        "LOAD_DATE",
    ],
}
PARSER_VERSION = "2"


class SchemaDrift(ValueError):
    """A source must be paused rather than publishing a guessed interpretation."""


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def identity(*parts):
    return str(
        uuid5(
            NAMESPACE_URL, json.dumps(parts, ensure_ascii=False, separators=(",", ":"))
        )
    )


def rows(data, kind):
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""))
    if reader.fieldnames != HEADERS[kind]:
        raise SchemaDrift(f"{kind}: publisher header changed")
    for number, row in enumerate(reader):
        if (
            None in row
            or any(v is None for v in row.values())
            or not row["PROJECT_NUMBER"]
        ):
            raise SchemaDrift(f"{kind}: invalid row {number}")
        yield number, row


def semantic_hash(data, kind):
    # Sorting row digests makes harmless reordering stable, preserving duplicates.
    values = sorted(
        digest({k: v for k, v in row.items() if k != "LOAD_DATE"})
        for _, row in rows(data, kind)
    )
    return digest({"kind": kind, "header": HEADERS[kind][:-1], "rows": values})


def amount(raw):
    if len(raw) > 256 or not re.fullmatch(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?", raw):
        raise SchemaDrift("Invalid exact-decimal amount")
    return raw


@dataclass(frozen=True)
class Record:
    table: str
    natural_key: str
    payload: dict
    locator: dict
    artifact_sha: str
    parser_id: str = "cinea_csv"
    parser_version: str = "1"

    def wire(self, context):
        return {
            "stream": "facts" if self.table.startswith("fact.") else "entities",
            "natural_key": self.natural_key,
            "payload": {
                "table": self.table,
                "row": self.payload,
                "record": dict(
                    id=self.payload["id"],
                    kind=self.table.split(".")[1],
                    lineage_key=self.natural_key,
                    known_from_basis="captured",
                    state="present",
                    **context,
                ),
            },
            "locator": self.locator,
            "artifact_sha": self.artifact_sha,
            "parser_id": self.parser_id,
            "parser_version": self.parser_version,
        }


def money(
    raw,
    *,
    context,
    grain,
    field,
    currency="EUR",
    currency_source="programme_rule",
    payee=None,
    kind="contribution_reported",
):
    return {
        "context_id": context,
        "context_label": None,
        "kind": kind,
        "amount": amount(raw),
        "amount_raw": raw,
        "currency": currency,
        "currency_source": currency_source,
        "price_basis": "unknown",
        "price_base_year": None,
        "vat_basis": "unknown",
        "determination": "reported",
        "balance_role": "total",
        "valid_period": None,
        "payer_id": None,
        "payee_id": payee,
        "programme_id": None,
        "project_id": None,
        "contract_id": None,
        "qualifiers": {"grain": grain, "scope": field, "condition": None},
    }


def statement(subject, field, value, qualifiers=None):
    return {
        "subject_id": subject,
        "subject_label": None,
        "property_code": field,
        "statement_role": "observation",
        "value_type": "text",
        "value_text": value,
        "value_num": None,
        "value_date": None,
        "value_ref": None,
        "unit": None,
        "qualifiers": qualifiers or {},
        "rank": 0,
        "supersedes_statement_id": None,
    }


def parse_csv(data, kind, sha, source_id, *, parser_version=PARSER_VERSION):
    if parser_version not in ("1", "2"):
        raise ValueError("Unsupported CINEA parser version")
    money_kind = "commitment" if parser_version == "1" else "contribution_reported"
    seen = {}
    for ordinal, row in rows(data, kind):
        project = row["PROJECT_NUMBER"]
        grant = identity(source_id, "PROJECT_NUMBER", project)
        if kind == "projects":
            key = project
        else:
            stable = {
                k: v
                for k, v in row.items()
                if k not in ("LOAD_DATE", "EU_CONTRIBUTION")
            }
            base = digest(stable)
            occurrence = seen.get(base, 0)
            seen[base] = occurrence + 1
            key = f"{project}:{base}:{occurrence}"

        def rec(
            table,
            suffix,
            body,
            column,
            fixed_id=None,
            *,
            key=key,
            project=project,
            ordinal=ordinal,
        ):
            nk = f"{kind}:{key}:{suffix}"
            locator = {
                "selector_type": "csv_cell",
                "key": {"PROJECT_NUMBER": project},
                "column": column,
                "row_ordinal": ordinal,
                "header_digest": digest(HEADERS[kind]),
                "encoding": "utf-8-sig",
            }
            return Record(
                table,
                nk,
                dict(id=fixed_id or identity(source_id, sha, nk), **body),
                locator,
                sha,
                parser_version=parser_version,
            )

        yield rec(
            "entity.entity",
            "grant",
            {
                "entity_type": "funding_record",
                "origin_source_id": source_id,
                "native_namespace": "CINEA:PROJECT_NUMBER",
                "native_key": project,
            },
            "PROJECT_NUMBER",
            grant,
        )
        if kind == "projects":
            yield rec(
                "entity.funding_record",
                "details",
                {
                    "entity_id": grant,
                    "record_kind": "grant",
                    "native_number": project,
                    "acronym": row["PROJECT_ACRONYM"] or None,
                    "title": row["PROJECT_TITLE"],
                    "programme_id": None,
                    "status_raw": row["PROJECT_STATUS"] or None,
                },
                "PROJECT_NUMBER",
            )
            for field in ("PROJECT_NUMBER", "PROJECT_ACRONYM", "CALL_ACRONYM"):
                if row[field]:
                    yield rec(
                        "entity.entity_identifier",
                        field,
                        {
                            "entity_id": grant,
                            "scheme": field,
                            "namespace": "CINEA",
                            "value": row[field],
                            "valid_period": None,
                            "assignment_status": "reported",
                        },
                        field,
                    )
            for field in (
                "PROGRAMME",
                "SUBPROGRAMME",
                "FINANCIAL_FRAMEWORK",
                "PROJECT_START_DATE",
                "PROJECT_END_DATE",
                "PROJECT_TERMINATION_DATE",
                "PROJECT_CLOSURE_DATE",
            ):
                if row[field]:
                    yield rec(
                        "fact.statement",
                        field,
                        statement(grant, field, row[field]),
                        field,
                    )
            if row["PROJECT_EU_FUNDING"]:
                yield rec(
                    "fact.money_flow",
                    "funding",
                    money(
                        row["PROJECT_EU_FUNDING"],
                        context=grant,
                        grain="project",
                        field="PROJECT_EU_FUNDING",
                        kind=money_kind,
                    ),
                    "PROJECT_EU_FUNDING",
                )
        elif kind == "beneficiaries":
            # No publisher organisation ID exists. Keep the native participant row
            # scoped to this grant; name similarity never merges organisations.
            party = identity(source_id, "participant", key)
            yield rec(
                "entity.entity",
                "party",
                {
                    "entity_type": "organisation",
                    "origin_source_id": source_id,
                    "native_namespace": "CINEA:participant",
                    "native_key": digest(key),
                },
                "PARTICIPANT_LEGAL_NAME",
                party,
            )
            name = row["PARTICIPANT_LEGAL_NAME"]
            if not name:
                raise SchemaDrift("Missing participant name")
            yield rec(
                "entity.entity_name",
                "name",
                {
                    "entity_id": party,
                    "name": name,
                    "language": "und",
                    "name_kind": "legal",
                    "normalised_name": name.strip().lower(),
                },
                "PARTICIPANT_LEGAL_NAME",
            )
            yield rec(
                "entity.organisation",
                "organisation",
                {
                    "entity_id": party,
                    "organisation_kind": row["PARTICIPANT_LEGAL_STATUS"] or "unknown",
                    "jurisdiction_code": row["PARTICIPANT_COUNTRY_CODE"] or "unknown",
                    "legal_form": None,
                    "source_id": source_id,
                },
                "PARTICIPANT_COUNTRY_CODE",
            )
            roles = {
                "COORDINATOR": "coordinator",
                "PARTICIPANT": "beneficiary",
                "BENEFICIARY": "beneficiary",
                "AFFILIATED ENTITY": "beneficiary",
                "ASSOCIATED PARTNER": "beneficiary",
            }
            if row["PARTICIPANT_ROLE"] not in roles:
                raise SchemaDrift("Unknown participant role")
            qualifiers = {
                k: v
                for k, v in row.items()
                if k.startswith("PARTICIPANT_") or k == "SME_FLAG"
            }
            qualifiers["nuts_version"] = "unknown"
            yield rec(
                "entity.party_role",
                "role",
                {
                    "party_id": party,
                    "role": roles[row["PARTICIPANT_ROLE"]],
                    "context_id": grant,
                    "qualifiers": qualifiers,
                },
                "PARTICIPANT_ROLE",
            )
            if row["EU_CONTRIBUTION"]:
                yield rec(
                    "fact.money_flow",
                    "contribution",
                    money(
                        row["EU_CONTRIBUTION"],
                        context=grant,
                        grain="participant",
                        field="EU_CONTRIBUTION",
                        payee=party,
                        kind=money_kind,
                    ),
                    "EU_CONTRIBUTION",
                )
        else:
            for field in ("NUTS1_REGION", "NUTS2_REGION", "NUTS3_REGION", "COUNTRY"):
                if row[field]:
                    yield rec(
                        "fact.statement",
                        field,
                        statement(
                            grant,
                            field,
                            row[field],
                            {
                                "classification_version": "unknown",
                                "published_as": "name",
                            },
                        ),
                        field,
                    )


def fiche_links(data, sha):
    links = []
    for ordinal, row in rows(data, "projects"):
        url = row["PROJECT_FICHE_LINK"]
        if not url:
            continue
        parts = urlsplit(url)
        if (
            parts.scheme not in ("http", "https")
            or not parts.hostname
            or parts.username
            or parts.password
        ):
            raise SchemaDrift("Invalid fiche link")
        links.append(
            {
                "link_id": identity(sha, "fiche", ordinal, url),
                "url": url,
                "host": parts.hostname.lower(),
                "origin": "document_link",
                "found_in_artifact_sha": sha,
                "found_in_record_id": None,
                "locator": {
                    "selector_type": "csv_cell",
                    "key": {"PROJECT_NUMBER": row["PROJECT_NUMBER"]},
                    "column": "PROJECT_FICHE_LINK",
                    "row_ordinal": ordinal,
                    "header_digest": digest(HEADERS["projects"]),
                    "encoding": "utf-8-sig",
                },
            }
        )
    return links


def money_total(flows, *, grain):
    if grain not in ("project", "participant"):
        raise ValueError("Explicit money grain required")
    selected = list(flows)
    if any(x.get("qualifiers", {}).get("grain") != grain for x in selected):
        raise ValueError("Mixed money grains; select one grain explicitly")
    if len(selected) > 1:
        fields = ("kind", "currency", "currency_source", "price_basis", "price_base_year",
                  "vat_basis", "valid_period", "determination", "balance_role")
        signature = lambda x: digest({k: x.get(k) for k in fields} | {"qualifiers": x["qualifiers"]})
        if len({signature(x) for x in selected}) != 1:
            raise ValueError("Mixed money kinds/currencies/bases/periods/scopes")
        if any(x.get(k) in (None, "", "unknown") for x in selected
               for k in ("kind", "currency", "price_basis", "vat_basis", "valid_period")):
            raise ValueError("Unknown money basis or period prevents a total")
        if any(x["price_basis"] == "constant" and x.get("price_base_year") is None for x in selected):
            raise ValueError("Unknown constant-price base year")
        ids, events = set(), set()
        for flow in selected:
            # Revisions of one grant/participant event cannot be added together,
            # even when they carry different record IDs or evidence locators.
            event = (flow.get("context_id"), flow.get("payee_id") if grain == "participant" else None)
            if not flow.get("id") or not event[0] or (grain == "participant" and not event[1]):
                raise ValueError("Disjoint money event identities required")
            if flow["id"] in ids or event in events:
                raise ValueError("Duplicate or overlapping money events")
            ids.add(flow["id"])
            events.add(event)
    with localcontext() as ctx:
        ctx.prec = 1024
        return format(sum((Decimal(amount(x["amount"])) for x in selected), Decimal(0)), "f")

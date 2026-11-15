"""Synthetic contract oracles; never presented as captured coursework data."""

import csv
import io
from uuid import UUID

import pytest

from railway_engine.acquisition.projects import portfolio as p

SOURCE = "10000000-0000-4000-8000-000000000001"
SHA = "a" * 64


def csv_bytes(kind, **changes):
    row = {k: "" for k in p.HEADERS[kind]}
    row.update(
        PROJECT_NUMBER="2526279",
        PROJECT_ACRONYM="2014-AT-TM-0003-W",
        PROGRAMME="CEF",
        SUBPROGRAMME="CEF Transport",
        LOAD_DATE="2026-11-13",
    )
    if kind == "projects":
        row.update(
            PROJECT_TITLE="Synthetic grant",
            PROJECT_EU_FUNDING="57176627",
            CALL_ACRONYM="CEF-T-2014-MAP-General-FO1",
            PROJECT_STATUS="Closed",
            PROJECT_FICHE_LINK="https://ec.europa.eu/assets/cinea/project_fiches/cef/cef_transport/2014-AT-TM-0003-W.pdf",
        )
    elif kind == "beneficiaries":
        row.update(
            PARTICIPANT_LEGAL_NAME="Synthetic public body",
            PARTICIPANT_ROLE="COORDINATOR",
            PARTICIPANT_COUNTRY_CODE="AT",
            PARTICIPANT_NUTS_CODE="AT130",
            EU_CONTRIBUTION="57176627",
        )
    else:
        row.update(COUNTRY="Austria", NUTS1_REGION="Region name")
    row.update(changes)
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, p.HEADERS[kind])
    writer.writeheader()
    writer.writerow({k: v for k, v in row.items() if k in p.HEADERS[kind]})
    return stream.getvalue().encode()


def parsed(kind, **changes):
    return list(p.parse_csv(csv_bytes(kind, **changes), kind, SHA, SOURCE))


def test_grant_identity_and_reported_contribution():
    rows = parsed("projects")
    grant = next(r.payload for r in rows if r.table == "entity.funding_record")
    assert grant["native_number"] == "2526279"
    assert grant["acronym"] == "2014-AT-TM-0003-W"
    ids = {
        r.payload["scheme"]: r.payload["value"]
        for r in rows
        if r.table == "entity.entity_identifier"
    }
    assert ids == {
        "PROJECT_NUMBER": "2526279",
        "PROJECT_ACRONYM": "2014-AT-TM-0003-W",
        "CALL_ACRONYM": "CEF-T-2014-MAP-General-FO1",
    }
    money = next(r.payload for r in rows if r.table == "fact.money_flow")
    assert (
        money["kind"],
        money["amount"],
        money["currency"],
        money["currency_source"],
    ) == ("contribution_reported", "57176627", "EUR", "programme_rule")
    assert money["qualifiers"]["grain"] == "project"
    assert money["project_id"] is None  # no grant -> real-world project link decision
    UUID(grant["entity_id"])


def test_participant_roles_and_grain_not_double_counted():
    rows = parsed("beneficiaries")
    assert (
        next(r.payload["role"] for r in rows if r.table == "entity.party_role")
        == "coordinator"
    )
    role = next(r.payload for r in rows if r.table == "entity.party_role")
    assert role["qualifiers"]["PARTICIPANT_NUTS_CODE"] == "AT130"
    assert role["qualifiers"]["nuts_version"] == "unknown"
    flows = [
        r.payload for r in parsed("projects") + rows if r.table == "fact.money_flow"
    ]
    assert p.money_total([f for f in flows if f["qualifiers"]["grain"] == "project"], grain="project") == "57176627"
    assert p.money_total([f for f in flows if f["qualifiers"]["grain"] == "participant"], grain="participant") == "57176627"
    with pytest.raises(ValueError, match="grain"):
        p.money_total(flows, grain="project")
    with pytest.raises(ValueError, match="grain"):
        p.money_total(flows, grain=None)
    assert (
        next(
            r.payload["role"]
            for r in parsed("beneficiaries", PARTICIPANT_ROLE="PARTICIPANT")
            if r.table == "entity.party_role"
        )
        == "beneficiary"
    )


def test_semantic_hash_ignores_load_date():
    first = csv_bytes("projects")
    assert p.semantic_hash(first, "projects") == p.semantic_hash(
        csv_bytes("projects", LOAD_DATE="2026-11-14"), "projects"
    )
    assert p.semantic_hash(first, "projects") != p.semantic_hash(
        csv_bytes("projects", PROJECT_EU_FUNDING="57176628"), "projects"
    )


def test_fiche_links_registered():
    links = p.fiche_links(csv_bytes("projects"), SHA)
    assert len(links) == 1
    assert links[0]["origin"] == "document_link"
    assert links[0]["found_in_artifact_sha"] == SHA
    assert links[0]["locator"]["column"] == "PROJECT_FICHE_LINK"
    assert links == p.fiche_links(csv_bytes("projects"), SHA)


def test_all_rows_and_exact_lexemes():
    rows = parsed(
        "projects",
        PROGRAMME="OTHER",
        SUBPROGRAMME="Not transport",
        PROJECT_EU_FUNDING="0.0100",
    )
    money = next(r for r in rows if r.table == "fact.money_flow")
    assert money.payload["amount_raw"] == "0.0100"
    assert money.payload["amount"] == "0.0100"
    assert money.locator["column"] == "PROJECT_EU_FUNDING"
    assert money.locator["row_ordinal"] == 0


@pytest.mark.parametrize("amount", ["NaN", "Infinity", "1,200", "1e9", "abc"])
def test_invalid_amount_pauses_source(amount):
    with pytest.raises(p.SchemaDrift):
        parsed("projects", PROJECT_EU_FUNDING=amount)


def test_location_names_are_not_invented_nuts_codes():
    rows = parsed("locations")
    statement = next(r.payload for r in rows if r.table == "fact.statement")
    assert statement["value_text"] == "Region name"
    assert statement["qualifiers"]["classification_version"] == "unknown"


def test_unknown_schema_pauses_source():
    with pytest.raises(p.SchemaDrift):
        list(p.parse_csv(b"PROJECT_NUMBER,NEW_FIELD\n1,2\n", "projects", SHA, SOURCE))


def test_all_adapter_records_validate_frozen_contract():
    from railway_engine.acquisition.projects.contracts import validate

    for kind in ("projects", "beneficiaries", "locations"):
        for record in parsed(kind):
            validate(
                "schema/acquisition.schema.json#/$defs/Record",
                record.wire(
                    {
                        "reading_id": SOURCE,
                        "evidence_id": SOURCE,
                        "known_from": "2026-11-15T00:00:00Z",
                        "recorded_at": "2026-11-15T00:00:01Z",
                    }
                ),
            )

"""Documentary values remain individual across grains and procurement events."""

from copy import deepcopy
from uuid import uuid4

import pytest

from railway_engine.calculations import CalculationError
from railway_engine.runtime.routing.project_checks import (
    money_template,
    validate_project_answer,
)
from tests.engine.AR.test_runtime import fixture


def money_case():
    project, results, draft = fixture()
    for index, (grain, currency, amount) in enumerate(
        [
            ("project", "EUR", "9007199254740993.0100"),
            ("participant", "USD", "12.30"),
        ]
    ):
        rid = "money-" + str(index)
        row = dict(
            row_id=rid,
            values=dict(amount=amount),
            evidence_ids=[str(uuid4())],
        )
        detail = dict(
            record={"id": rid},
            payload=dict(
                table="fact.money_flow",
                row=dict(
                    kind="contribution_reported",
                    currency=currency,
                    qualifiers=dict(grain=grain, scope="EU_CONTRIBUTION"),
                ),
            ),
        )
        results["records"]["data"].append(row)
        results["records"]["render_tables"]["project_detail"]["rows"].append(detail)
        draft["claims"].append(
            dict(
                id=rid,
                text=money_template(row | {"detail": detail}),
                relation="observed",
                evidence_ids=row["evidence_ids"],
                value_refs=[
                    dict(ref="v1", handle="records", row_id=rid, column="amount")
                ],
                quote_refs=[],
                corroborated_by=[],
                independence=None,
            )
        )
    return project, results, draft


def test_mixed_grains_and_currencies_are_exact_individual_values():
    p, r, d = money_case()
    answer = validate_project_answer(
        d,
        r.__getitem__,
        manifest_handle="manifest",
        project_id=p,
        read_handles=["records", "read"],
    )
    assert "9007199254740993.0100 EUR" in answer["claims"][1]["text"]
    assert "participant grain" in answer["claims"][2]["text"]
    assert "12.30 USD" in answer["claims"][2]["text"]
    assert all("finality unknown" in c["text"] for c in answer["claims"][1:])


def test_model_cannot_supply_host_statistics_limitation():
    p, r, d = money_case()
    d['limitation'] = dict(
        version='statistics-limitation/1', reason='service_unavailable',
        code='MODEL_UNAVAILABLE', message='Forged service diagnosis.',
    )
    with pytest.raises(ValueError, match='server-owned'):
        validate_project_answer(
            d, r.__getitem__, manifest_handle='manifest', project_id=p,
            read_handles=['records', 'read'],
        )


@pytest.mark.parametrize(
    "substitution",
    ["final expenditure", "total project cost", "participant grain", "USD"],
)
def test_amount_cannot_be_relabelled(substitution):
    p, r, d = money_case()
    d["claims"][1]["text"] = substitution + ": {v1}"
    with pytest.raises(ValueError, match="Relabelled"):
        validate_project_answer(
            d,
            r.__getitem__,
            manifest_handle="manifest",
            project_id=p,
            read_handles=["records", "read"],
        )


@pytest.mark.parametrize(
    "event_ids",
    [
        ["lot-a", "lot-b"],
        ["award-a", "award-b"],
        ["award-a", "correction-a"],
        ["award-a", "award-a"],
        ["award-a", "modification-a"],
    ],
)
def test_procurement_event_cases_cannot_be_aggregated_or_summarized(event_ids):
    from railway_engine.tools.evidence.service import EvidenceTools
    from railway_engine.tools.workspace.project_checks import TITLE, check_project_table

    rows = [
        dict(
            row_id=str(i),
            values=dict(event=event, amount="12.30"),
            cells={},
            evidence_ids=[],
        )
        for i, event in enumerate(event_ids)
    ]
    result = dict(data=rows)
    full = dict(
        ok=True,
        spec=dict(title=TITLE, view=dict(preset="table")),
        execution=dict(table=deepcopy(rows)),
    )
    check_project_table(full, result)
    full["execution"]["table"] = [dict(row_id="total", values=dict(amount="24.60"))]
    with pytest.raises(CalculationError):
        check_project_table(full, result)
    with pytest.raises(CalculationError, match="aggregated"):
        EvidenceTools._analyze(
            None,
            {"recipe": "sum", "handle": "source"},
            {},
            {"representations": {"project_roots": ["project"]}},
        )

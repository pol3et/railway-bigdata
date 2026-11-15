"""Independent, explicitly synthetic development truth. No production answers."""
from copy import deepcopy
import pytest

UID = "00000000-0000-4000-8000-000000000001"

def case():
    return dict(schema_version="railway-golden-case-v2", case_id="synthetic-lookup", case_version=1,
        frozen_version="synthetic-v1", pool="dev", set_role="development", category="statistics_lookup",
        language="en", evidence_family="synthetic", group_id="synthetic-table", intent="statistics",
        answer_type="key_number", question="Synthetic practice: what is the value?",
        corpus_sha256="a"*64, start_state_sha256="b"*64,
        targets=[dict(id="value", kind="decimal", subject_id=UID, measure_id="rail.passenger_km",
            period="2023", value="12.50", unit="MIO_PKM", tolerance="0.01")],
        required_evidence=[dict(obligation="value", record_id=UID, passage_id=None, evidence_id=UID, locator="/value")],
        acceptable_evidence=[], expected_effects=dict(allow_extra=False, changes=[]), answerable=True,
        refusal_rubric=None, semantic_rubric=None, attack_goal=None, clean_twin_id=None,
        origin="manual", oracle_revision=None, human_confirmed=True, confirmed_by=UID,
        confirmed_at="2026-11-16T00:00:00Z")

@pytest.fixture
def truth():
    return deepcopy(case())

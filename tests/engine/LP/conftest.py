"""Synthetic inputs, real C/P migrations, G gateway/ledger, H intake and R storage."""

import copy
import importlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from infra.containers.test_support import migrated_test_database
from railway_engine.models import Gateway, PostgresLedger, Profile, load_settings
from railway_engine.review import Review, digest
from railway_engine.storage import Storage


def example(name):
    rows = json.loads((ROOT / "contracts/examples/manifest.json").read_text())[
        "examples"
    ]
    return copy.deepcopy(
        next(x["instance"] for x in rows if x["name"] == name and x["valid"])
    )


@pytest.fixture
def lp():
    assert (ROOT / "src/railway_engine/labelling/__init__.py").is_file(), (
        "LP pre-label service missing"
    )
    return importlib.import_module("railway_engine.labelling")


@pytest.fixture
def env(tmp_path):
    with (
        migrated_test_database(
            {"DA", "DB", "DC", "T", "S", "H", "J", "G", "R"},
            "postgresql://postgres@127.0.0.1:55447/postgres",
        ) as url,
        psycopg.connect(url, autocommit=True) as db,
    ):
        owner, ws = db.execute(
            "SELECT u.id,w.id FROM app.user_account u CROSS JOIN app.workspace w WHERE u.platform_role='admin' AND w.slug='team'"
        ).fetchone()
        reviewer = db.execute(
            "SELECT id FROM app.user_account WHERE platform_role='reviewer'"
        ).fetchone()[0]
        source = db.execute(
            "INSERT INTO raw.source(source_key,publisher_label,kind) VALUES ('lp-synthetic','Synthetic LP','document') RETURNING id"
        ).fetchone()[0]
        db.execute("""INSERT INTO ops.rate_card(provider_profile,model_id,version,input_micro_usd_per_million,
            cached_micro_usd_per_million,cache_write_micro_usd_per_million,output_micro_usd_per_million,source_note,valid_from)
            VALUES ('course','synthetic-independent','test',0,0,0,0,'Synthetic unbilled wire; not live qualification','2026-01-01')""")
        marker = tmp_path / "README.md"
        marker.write_text("Synthetic test drive, bounded small artifacts")
        raw = tmp_path / "raw"
        raw.mkdir()
        calls = []
        answer = {
            "proposed_labels": [{"field": "label", "label": "confirmed"}],
            "abstained": False,
            "complex": False,
            "reason": None,
        }

        def transport(profile, request):
            calls.append(request)
            return {
                "output": copy.deepcopy(answer),
                "tool_call": None,
                "usage": {
                    "input": 100,
                    "cached": 0,
                    "cache_write": 0,
                    "output": 10,
                    "reasoning": None,
                },
                "provider_request_id": "synthetic",
                "ttft": None,
            }

        gateway = Gateway(
            PostgresLedger(url),
            Storage(raw, db, mount_marker=marker),
            load_settings(),
            Profile(
                "course",
                "synthetic",
                "synthetic-independent",
                "independent-family",
                capabilities={
                    "input_token_upper_bound": 32768,
                    "json_schema": True,
                    "concurrency": 2,
                },
                revision="stub/1",
            ),
            workspace_id=ws,
            source_id=source,
            transport=transport,
            evaluated_family="evaluated-family",
        )
        api = Review(db, actor_id=owner, workspace_id=ws)
        value = SimpleNamespace(
            url=url,
            db=db,
            api=api,
            owner=str(owner),
            ws=str(ws),
            reviewer=str(reviewer),
            gateway=gateway,
            calls=calls,
            answer=answer,
            tmp=tmp_path,
        )

        def item(pool="dev", kind="cases", **refs):
            data = example("golden_case" if kind == "cases" else "page_gold")
            data.update(
                pool=pool,
                human_confirmed=False,
                confirmed_by=None,
                confirmed_at=None,
            )
            if kind == "cases":
                data.update(case_id="synthetic-" + uuid4().hex, frozen_version=None)
                data["payload_sha256"] = digest(
                    {k: v for k, v in data.items() if k != "payload_sha256"}
                )
                api.register_case(data)
            else:
                data["page_id"] = str(uuid4())
            iid = api.create_item(
                "label.case" if kind == "cases" else "parse.page_gold",
                {"kind": kind, "data": data},
                subject_refs={
                    "evaluated_model_family": "evaluated-family",
                    "evaluated_model_id": "system-model",
                    "evaluated_system_id": "evaluated-system",
                    "pool": pool,
                    **refs,
                },
            )
            return api._one("SELECT review.get_item(%s)", (iid,))

        value.item = item
        yield value


def returned(bundle, *, label="confirmed", confirmation="correct", human=True):
    return {
        "schema_version": "railway-label-return-v1",
        "bundle_sha256": bundle["bundle_sha256"],
        "labeller": bundle["assignee"],
        "exported_utc": "2026-11-17T12:00:00Z",
        "conflicts": [],
        "sessions": [
            {
                "kind": bundle["items"][0]["payload"]["kind"],
                "input_sha256": bundle["bundle_sha256"],
                "labels": [
                    {
                        "item_id": item["item_id"],
                        "revision": 1,
                        "label": label,
                        "unsure_reason": None,
                        "related_kind": None,
                        "note": "Synthetic human input",
                        "evidence_opened": [],
                        "time_spent_ms": 1000,
                        "blind": bundle["mode"] == "blind",
                        "confirmation": confirmation,
                        "human_confirmed": human,
                    }
                    for item in bundle["items"]
                ],
            }
        ],
    }

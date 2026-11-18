"""Replay every retained real statistics row, without network/model calls."""
from datetime import UTC, datetime, timedelta
import gzip
import hashlib
from io import BytesIO
import json
import os
import pytest
from pathlib import Path
import time
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from infra.containers.test_support import migrated_test_database
from railway_engine.acquisition.stats import parse_bytes, prepare_sources, publish_batch, register_processor
from railway_engine.catalogue import Catalogue
from railway_engine.catalogue.reference import accept_reference
from railway_engine.storage import Storage
from railway_engine.tools.evidence.snapshot import freeze, load, json_value, MAX_METADATA_BYTES
from railway_engine.tools.evidence.capture_refs import pack
from railway_engine.widgets.versions.storage import read_complete
from railway_engine.db.serving import ServingStore
from tests.engine.TF.fixtures import context

ROOT = Path(__file__).resolve().parents[3]


class TimedCursor:
    def __init__(self, cursor, times):
        self.cursor, self.times = cursor, times
    def __enter__(self):
        self.cursor.__enter__()
        return self
    def __exit__(self, *args):
        return self.cursor.__exit__(*args)
    def __getattr__(self, name):
        return getattr(self.cursor, name)
    def execute(self, query, params=None):
        start = time.monotonic()
        try:
            self.cursor.execute(query, params)
            return self
        finally:
            self.times.append((str(query).strip()[:75], time.monotonic() - start))
            print("statement", self.times[-1], flush=True)


class TimedConnection:
    def __init__(self, connection):
        self.connection, self.times = connection, []
    def __getattr__(self, name):
        return getattr(self.connection, name)
    def cursor(self, **kwargs):
        return TimedCursor(self.connection.cursor(**kwargs), self.times)
    def execute(self, query, params=None):
        return TimedCursor(self.connection.cursor(), self.times).execute(query, params)


@pytest.mark.parametrize("freight", ["fixture", pytest.param("retained", marks=pytest.mark.skipif(
    os.environ.get("RAIL_TF_FULL_FREIGHT") != "1", reason="Explicit retained T9 freight replay only"))])
def test_full_retained_statistics_fit_original_metadata_and_statement_limits(tmp_path, freight):
    fixture = ROOT / "tests/fixtures/TF/statistics"
    manifest = json.loads((fixture / "manifest.json").read_text())
    if freight == "retained":
        from railway_engine.bootstrap.retained import default_manifest
        item = next(x for x in default_manifest()['captures'] if x['item_key'] == 'rail_go_total:data')
        root = Path(os.environ.get('RAIL_BS_RAW_ROOT', str(Path.home()/'t9/<user>/data/RAILWAY/raw')))
        freight_data = (root/Storage.key(item['sha256'])).read_bytes()
        assert hashlib.sha256(freight_data).hexdigest() == item['sha256']
        expected_rows = 9968
    else:
        freight_data = (ROOT/'tests/fixtures/K/rail_go_total.csv').read_bytes()
        item = dict(item_key='rail_go_total:data', url='https://example.invalid/synthetic-freight',
                    byte_count=len(freight_data), sha256=hashlib.sha256(freight_data).hexdigest())
        expected_rows = 8490
    manifest['captures'].append(item)
    with migrated_test_database(None, "postgresql://postgres@127.0.0.1:55430/postgres") as url:
        with psycopg.connect(url, autocommit=True) as db:
            prepare_sources(db)
            register_processor(db)
            marker = tmp_path / "README.md"
            marker.write_text("Offline retained publisher replay; captures registered now.\n")
            raw = tmp_path / "raw"
            raw.mkdir()
            store = Storage(raw, db, mount_marker=marker)
            for item in manifest["captures"]:
                data = freight_data if item["item_key"] == "rail_go_total:data" else gzip.decompress((fixture / item["file"]).read_bytes())
                assert len(data) == item["byte_count"]
                assert hashlib.sha256(data).hexdigest() == item["sha256"]
                code = item["item_key"].split(":")[0]
                source = db.execute("SELECT id FROM raw.source WHERE source_key=%s",
                    ("ksh-statistics" if code == "sza0016" else "eurostat-statistics",)).fetchone()[0]
                store.put(BytesIO(data), dict(source_id=str(source), artifact_class="publisher_response",
                    durability="original", retention_class="original", run_id=None, media_type="text/csv"))
                fetch = db.execute("""INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha)
                    VALUES(%s,%s,%s,%s,'manual','local_import','new_bytes',%s) RETURNING id""",
                    (source, item["item_key"], item["url"], Jsonb({"retained_fetch_id": item.get("fetch_id")}), item["sha256"])).fetchone()[0]
                from railway_engine.acquisition.stats import parser
                from railway_engine.documents.publication.lineage import register_capture_inputs
                # This replay uses only retained CSV bytes and the named parser,
                # without any collector TOC, structure or codelist lookups.
                with db.transaction():
                    pin = register_capture_inputs(db, store, source_id=source,
                        sha=item["sha256"], processor_key="acq.stats_parse@1",
                        processor_version=parser.VERSION, code_path=parser.__file__,
                        settings={"fixture": "TF-retained-CSV", "dataset": code,
                            "capture_manifest": manifest["batch_started_at"], "parser": "parse_bytes"})
                    publish_batch(db, parse_bytes(data, code), source_id=source, fetch_id=fetch,
                        input_manifest_sha=pin)
            actor = dict(actor_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]),
                workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),
                request_id=str(uuid4()), reason="Offline full real statistics regression")
            accept_reference(db, **actor)
            ctx = context(db)
            selection = db.execute("SELECT jsonb_agg(to_jsonb(x)) FROM agent_v.observation_occurrences(%s,%s) x",
                (ctx["source_asof"], ctx["system_asof"])).fetchone()[0]
            assert len(selection) == expected_rows
            # Canonical provider output is the lossless comparison oracle.
            expected = db.execute("SELECT agent_v.record_captures(%s)", (Jsonb(selection),)).fetchone()[0]
            expected_catalogue = Catalogue.from_connection(db, source_asof=ctx["source_asof"],
                system_asof=ctx["system_asof"]).snapshot
            # Runtime snapshots also pin the reviewed lookup configuration. Include
            # those exact values in the oracle; retain the full equality assertion.
            expected_catalogue["lookup_data"] = {
                key: json.loads((ROOT / "config/catalogue" / filename).read_text())
                for key, filename in (("territories", "territories.json"),
                    ("geo_sets", "geo-sets.json"), ("geographies", "geographies.json"))
            }
            timed = TimedConnection(db)
            start = time.monotonic()
            handle = freeze(timed, ctx, expires_at=(datetime.now(UTC) + timedelta(seconds=60)).isoformat())
            wall = time.monotonic() - start
            result = load(db, ctx, handle)
            assert len(result["observations"]) == expected_rows
            assert result["captures"] == expected
            assert result["catalogue"] == expected_catalogue
            assert {(c["record_id"], c["reading_id"], c["fetch_id"]) for c in result["captures"]} == {
                (c["record_id"], c["reading_id"], c["fetch_id"]) for c in selection}
            saved = read_complete(ServingStore(db), ctx, handle)
            size = len(json.dumps(saved["render_tables"], ensure_ascii=False).encode())
            assert MAX_METADATA_BYTES == 8 * 1024 * 1024
            assert size <= MAX_METADATA_BYTES
            assert max(seconds for _, seconds in timed.times) < 3
            uncompressed = dict(saved['render_tables'], snapshot_data=pack(json_value([expected_catalogue, expected])))
            uncompressed_size = len(json.dumps(uncompressed, ensure_ascii=False).encode())
            assert size < uncompressed_size
            print(json.dumps(dict(rows=expected_rows, freight=freight, metadata_bytes=size,
                uncompressed_metadata_bytes=uncompressed_size, limit_bytes=MAX_METADATA_BYTES,
                freeze_wall_seconds=round(wall, 3), statements=[(q, round(s, 3)) for q, s in timed.times])))

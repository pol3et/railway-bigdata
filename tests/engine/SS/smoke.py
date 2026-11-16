"""Stage-1 Docker smoke: growth isolation of preparation, or fault tests.

End-to-end growth isolation is deliberately NOT claimed until 0040b can replace
registration after the evpub/audit dependency gate. No provider calls occur.
"""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import psycopg
from railway_engine.runtime.routing.statistics import resolve_request
from railway_engine.tools.evidence.scoped import routing_candidates, read_statistics
from tests.engine.TE.conftest import db as database_fixture, ctx as context_fixture
from tests.engine.TF.fixtures import publish_document
from .fixtures import QUESTION


def write(path, value):
    path.write_text(json.dumps(value, indent=2, default=str) + '\n')


def add_growth(db, root):
    document = publish_document(db, root/'unrelated')
    # Synthetic immutable representations in real tables; no mocked collector.
    db.execute("""INSERT INTO doc.passage(document_id,reading_id,ordinal,kind,text,text_unaccented,
      language,strength,retention,display,evidence_id)
      SELECT %s,%s,n,'paragraph','Synthetic unrelated growth','Synthetic unrelated growth',
      'en','native_verified','original_bytes','full',%s FROM generate_series(1,100001) n""",
      (document['document_id'],document['reading_id'],document['evidence_id']))
    return document


def query_plans(db, ids, context):
    # Explain the function body as well as its boundary: SET search_path makes
    # the public EXPLAIN a Function Scan and otherwise conceals CTE expansion.
    body = db.execute("SELECT prosrc FROM pg_proc WHERE oid='serve._statistics_memberships(uuid[],timestamptz,timestamptz)'::regprocedure").fetchone()[0]
    body = body.replace('unnest(series_ids)', 'unnest(%(series_ids)s::uuid[])')
    body = body.replace('system_asof', '%(system_asof)s::timestamptz').replace('source_asof', '%(source_asof)s::timestamptz')
    return db.execute('EXPLAIN (ANALYZE,FORMAT JSON) '+body,
        dict(series_ids=ids,source_asof=context['source_asof'],system_asof=context['system_asof'])).fetchone()[0]


def growth(out):
    data = Path('/data') if Path('/data').is_dir() else Path.home()/'t9/<user>/data/RAILWAY/b-scoped-snapshot'
    data.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=data, prefix='growth-') as tmp:
        root = Path(tmp)
        with contextmanager(database_fixture.__wrapped__)(root) as db:
            ctx = context_fixture.__wrapped__(db)
            slots = resolve_request(QUESTION, candidates=routing_candidates(db,ctx))
            before = read_statistics(db,ctx,slots)
            add_growth(db,root)
            # Both clocks must include the unrelated growth. Compare identity
            # sets independently from those informational timestamps.
            now=db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
            grown_ctx=ctx | dict(source_asof=now,system_asof=now)
            after=read_statistics(db,grown_ctx,slots)
            overflow=False
            try:
                db.execute("SELECT agent_v.manifest_candidates('documents',%s,%s)",(now,now))
            except psycopg.errors.ProgramLimitExceeded:
                overflow=True
            stable={k: before['manifest'][k] == after['manifest'][k] for k in
                    ('catalogue','readings','captures','decisions','representations','selected_results')}
            checks=dict(stage='preparation_only',global_document_overflow=overflow,
                        identity_sets_unchanged=all(stable.values()),values_unchanged=before['observations']==after['observations'],
                        no_project_discovery=after['catalogue']['projects']==[],registration_pending=True)
            write(out/'checks.json',checks)
            write(out/'fixture-counts.json',dict(synthetic_passages=100002,statistics_rows=len(after['observations'])))
            write(out/'manifests.json',dict(before=before['manifest'],after=after['manifest']))
            ids=after['manifest']['catalogue']['series']
            plan=query_plans(db,ids,grown_ctx)
            write(out/'query-plans.json',plan)
            assert overflow and all(stable.values()) and checks['values_unchanged'] and checks['no_project_discovery'], checks
            print(json.dumps(checks))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--case',choices=['growth','faults'],required=True)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args(); args.out.mkdir(parents=True,exist_ok=True)
    if args.case=='growth':
        growth(args.out)
    else:
        with (args.out/'pytest.txt').open('w') as log:
            result=subprocess.run([sys.executable,'-m','pytest','tests/engine/SS/test_bounds.py','tests/engine/SS/test_turn.py','-q'],
                                  stdout=log,stderr=subprocess.STDOUT)
        write(args.out/'checks.json',dict(stage='preparation_only',returncode=result.returncode))
        print((args.out/'pytest.txt').read_text()[-3000:])
        raise SystemExit(result.returncode)


if __name__=='__main__':
    main()

"""Docker smoke: published unrelated growth and scoped admission, or faults."""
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
    from railway_engine.documents.publication.families import FamilyPublisher
    from railway_engine.storage import Storage
    # Two published generations respect the per-generation 100,000-member cap
    # while their union exceeds the global admission cap. Unpublished rows no
    # longer count after EP, so explicitly activate the immutable generations.
    for number in range(2):
        document = publish_document(db, root/f'unrelated-{number}', text=f'Synthetic unrelated growth document {number}')
        db.execute("""INSERT INTO doc.passage(document_id,reading_id,ordinal,kind,text,text_unaccented,
      language,strength,retention,display,evidence_id)
      SELECT %s,%s,n,'paragraph','Synthetic unrelated growth','Synthetic unrelated growth',
      'en','native_verified','original_bytes','full',%s FROM generate_series(1,50000) n""",
          (document['document_id'],document['reading_id'],document['evidence_id']))
        raw = Path(os.environ['RAIL_RAW_ROOT'])
        publisher = FamilyPublisher(db, Storage(raw, db, mount_marker=raw.parent/'README.md'))
        head = db.execute('SELECT generation_manifest_sha FROM doc.document WHERE id=%s',
                          (document['document_id'],)).fetchone()[0]
        generation = publisher.load(publisher.load(head)['families']['passages'])
        generation['members'] = [dict(kind='passage', id=str(row[0])) for row in db.execute(
            'SELECT id FROM doc.passage WHERE document_id=%s ORDER BY id', (document['document_id'],))]
        publisher.publish(document['document_id'], {'passages': generation}, expected_manifest_sha=head)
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
            from db.tests.TC.test_manifests import register
            admitted = register(db, grown_ctx, after['manifest'])
            checks=dict(stage='scoped_admission',global_document_overflow=overflow,
                        identity_sets_unchanged=all(stable.values()),values_unchanged=before['observations']==after['observations'],
                        no_project_discovery=after['catalogue']['projects']==[],registered=len(admitted)==64)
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
        write(args.out/'checks.json',dict(stage='scoped_admission',returncode=result.returncode))
        print((args.out/'pytest.txt').read_text()[-3000:])
        raise SystemExit(result.returncode)


if __name__=='__main__':
    main()

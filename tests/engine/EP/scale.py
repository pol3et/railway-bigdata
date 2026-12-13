"""Opt-in retained PDF scale check against an owned 4 GiB fixture.

Run with RAIL_DOCUMENT_LOAD_DATABASE_URL and RAIL_EXTERNAL_DRIVE_MARKER set:
python tests/engine/EP/scale.py --config /absolute/all-pdfs.json \
    --database-container <owned-fixture> --output /absolute/receipts.json
The normal loader verifies original bytes and keeps every publication validator.
"""
import argparse
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import threading
import time

import psycopg
from psycopg.types.json import Jsonb
from railway_engine.documents.load.service import load, read_config
from railway_engine.storage import Storage
from tests.engine.EP.test_snapshot import context


def memory(container):
    limit = int(subprocess.check_output(['docker','inspect','--format','{{.HostConfig.Memory}}',container],text=True))
    peak = int(subprocess.check_output(['docker','exec',container,'cat','/sys/fs/cgroup/memory.peak'],text=True))
    return dict(database_limit_bytes=limit,database_peak_bytes=peak,
                loader_peak_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform=='darwin' else 1024))


def manifest(db, ctx, question=None):
    body = dict(version=2,source_asof=ctx['source_asof'],system_asof=ctx['system_asof'],
                catalogue={},readings=[],captures=[],decisions=[],representations={},selected_results=[])
    if question is None:
        fragment = db.execute("SELECT agent_v.manifest_candidates('documents',%s,%s)",
                              (ctx['source_asof'],ctx['system_asof'])).fetchone()[0]
    else:
        from railway_engine.documents.search.service import literal_query
        from railway_engine.tools.evidence.snapshot import select_documents,MAX_IDENTITIES,MAX_METADATA_BYTES
        ranked=db.execute('SELECT agent_v.document_candidates(%s,%s,%s,%s)',
            (ctx['source_asof'],ctx['system_asof'],question,literal_query(question))).fetchone()[0]
        selected,_=select_documents(ranked,identity_budget=MAX_IDENTITIES,
            metadata_budget=MAX_METADATA_BYTES-len(json.dumps(ranked).encode())*3-16384)
        fragment=db.execute('SELECT agent_v.document_snapshot_candidates(%s,%s,%s::uuid[])',
            (ctx['source_asof'],ctx['system_asof'],selected)).fetchone()[0]
    body.update(fragment)
    return body


def registrations(db, *, runs, timeout_ms, explain, question=None):
    receipts=[]
    for _ in range(runs):
        ctx = context(db)
        body = manifest(db,ctx,question)
        db.execute("SELECT set_config('statement_timeout',%s,false)",(str(timeout_ms),))
        receipt=dict(identities=db.execute('SELECT serve._manifest_entries(%s)',(Jsonb(body),)).fetchone()[0])
        started=time.monotonic()
        try:
            receipt['sha']=db.execute('SELECT serve.register_manifest(%s,%s)',(Jsonb(ctx),Jsonb(body))).fetchone()[0]
        except psycopg.Error as exc:
            receipt.update(error=type(exc).__name__,sqlstate=exc.sqlstate,detail=str(exc))
        receipt['seconds']=time.monotonic()-started
        receipts.append(receipt)
        db.execute('SET statement_timeout=0')
    result=dict(runs=receipts)
    if all('sha' in r for r in receipts):
        # Nearest-rank p95 of five observations is their maximum.
        result['p95_seconds']=sorted(r['seconds'] for r in receipts)[(95*len(receipts)+99)//100-1]
    if explain:
        ctx=context(db);body=manifest(db,ctx,question)
        identities={k:v for k,v in body.items() if k not in ('version','source_asof','system_asof','selected_results')}
        for name,query,args in [
            ('register','SELECT serve.register_manifest(%s,%s)',(Jsonb(ctx),Jsonb(body))),
            ('candidates','SELECT serve._manifest_selected_candidates(%s,%s,%s)',(Jsonb(identities),ctx['source_asof'],ctx['system_asof']))]:
            db.execute("SELECT set_config('statement_timeout',%s,false)",(str(max(timeout_ms,60000)),))
            try:
                result[name+'_explain']=db.execute('EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) '+query,args).fetchone()[0]
            except psycopg.Error as exc:
                result[name+'_explain_error']=dict(error=type(exc).__name__,sqlstate=exc.sqlstate,detail=str(exc))
            db.execute('SET statement_timeout=0')
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config',required=True);p.add_argument('--database-container',required=True)
    p.add_argument('--output',type=Path,required=True);p.add_argument('--skip-load',action='store_true')
    p.add_argument('--runs',type=int,default=5);p.add_argument('--timeout-ms',type=int,default=3000)
    p.add_argument('--explain',action='store_true')
    p.add_argument('--question',help='Rank and bound the document corpus before registration')
    p.add_argument('--expected-documents',type=int,default=11);p.add_argument('--expected-pages',type=int,default=1078)
    args=p.parse_args()
    if args.runs<1 or args.timeout_ms<1: raise ValueError('Positive run count and statement deadline required')
    result=dict(started_at=datetime.now(UTC).isoformat(),memory_before=memory(args.database_container))
    if result['memory_before']['database_limit_bytes'] != 4*1024**3:
        raise ValueError('The scale fixture must be limited to 4 GiB')
    started=time.monotonic()
    with psycopg.connect(os.environ['RAIL_DOCUMENT_LOAD_DATABASE_URL'],autocommit=True) as db:
        if not args.skip_load:
            config=read_config(args.config)
            result['load']=dict(items=[],errors=[])
            for number,capture_id in enumerate(config['capture_ids'],1):
                single=dict(config,capture_ids=[capture_id],output_dir=str(Path(config['output_dir'])/str(number)))
                try:
                    loaded=load(single,connection=db,storage=Storage(config['raw_root'],db),
                                cancel=threading.Event(),deadline=time.monotonic()+7200)
                    result['load']['items'].extend(loaded['items'])
                except ValueError as exc:
                    # Record input-policy refusals and still exercise later PDFs.
                    # The original loader/validator is never bypassed.
                    result['load']['errors'].append(dict(capture_id=capture_id,error=type(exc).__name__,detail=str(exc)))
            result['load_seconds']=time.monotonic()-started
        result['corpus']=dict(documents=db.execute('SELECT count(*) FROM doc.document WHERE generation_manifest_sha IS NOT NULL').fetchone()[0],
            pages=db.execute('SELECT count(*) FROM doc.page').fetchone()[0],
            passages=db.execute('SELECT count(*) FROM doc.passage').fetchone()[0])
        try:
            result['registration']=registrations(db,runs=args.runs,timeout_ms=args.timeout_ms,explain=args.explain,question=args.question)
        except psycopg.Error as exc:
            result['registration']=dict(runs=[],error=type(exc).__name__,sqlstate=exc.sqlstate,detail=str(exc))
    result['memory_after']=memory(args.database_container)
    result['passed']=(result['corpus']['documents']==args.expected_documents
        and result['corpus']['pages']==args.expected_pages
        and all('sha' in r for r in result['registration']['runs'])
        and result['registration'].get('p95_seconds',float('inf'))<2
        and not result.get('load',{}).get('errors')
        and all(i['published'] for i in result.get('load',{}).get('items',[])))
    args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(result,indent=2,default=str)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k not in ('load','registration')},default=str))
    print(json.dumps(result['registration']['runs']))
    return 0 if result['passed'] else 1


if __name__=='__main__':
    raise SystemExit(main())

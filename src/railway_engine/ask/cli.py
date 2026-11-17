"""railway-engine ask run: explicit typed input, frozen database, no model calls."""
import argparse
import json
import os
from pathlib import Path
import sys

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from railway_engine.catalogue import Catalogue
from railway_engine.tools.evidence.snapshot import json_value
from .catalogue import ReferenceData
from .compile import compile_ask, CompileError
from .execute import execute_pipeline

def read_json(path):
    def pairs(items):
        result={}
        for key,value in items:
            if key in result: raise ValueError('Duplicate JSON key')
            result[key]=value
        return result
    def constant(value): raise ValueError('Nonfinite JSON number')
    return json.loads(path.read_text(),object_pairs_hook=pairs,parse_constant=constant)

def read_snapshot(db):
    """Caller owns a repeatable-read transaction; catalogue and values share clocks."""
    now = db.execute('SELECT statement_timestamp()').fetchone()[0]
    snapshot = Catalogue.from_connection(db,system_asof=now,source_asof=now).snapshot
    with db.cursor(row_factory=dict_row) as cur:
        rows=cur.execute('SELECT * FROM agent_v.observations_at(%s,%s) WHERE series_id=ANY(%s::uuid[]) ORDER BY series_id,period_key LIMIT 50001',
                         (now,now,[s['id'] for s in snapshot['series']])).fetchall()
    if len(rows)>50000: raise CompileError('SNAPSHOT_SIZE')
    obs={(str(r['series_id']),r['period_key']):json_value(r) for r in rows}
    snapshot['observations']=[o | obs[(o['series_id'],o['period_key'])] for o in snapshot['observations']]
    with db.cursor(row_factory=dict_row) as cur:
        selection=cur.execute('SELECT * FROM agent_v.observation_occurrences(%s,%s)',(now,now)).fetchall()
    ids={r['record_id'] for r in snapshot['observations']}
    selection=[json_value(r) for r in selection if str(r['record_id']) in ids]
    snapshot['captures']=db.execute('SELECT agent_v.record_captures(%s::jsonb)',(Jsonb(selection),)).fetchone()[0]
    if {c['record_id'] for c in snapshot['captures']} != ids: raise CompileError('SNAPSHOT_CAPTURE_INCOMPLETE')
    return snapshot

def main(argv=None):
    parser=argparse.ArgumentParser(prog='railway-engine ask')
    run=parser.add_subparsers(dest='command',required=True).add_parser('run')
    run.add_argument('ask',type=Path)
    run.add_argument('--database-url',default=os.environ.get('RAIL_EVIDENCE_DATABASE_URL'))
    run.add_argument('--question',help='Original message used only to verify verbatim provenance.')
    run.add_argument('--territories',type=Path,help='A1-shaped territory table (explicit fixture before A1 merges).')
    run.add_argument('--auto-repair',action='store_true')
    args=parser.parse_args(argv)
    if not args.database_url: parser.error('--database-url or RAIL_EVIDENCE_DATABASE_URL is required')
    try:
        ask=read_json(args.ask)
        reference=ReferenceData(territories=read_json(args.territories) if args.territories else None)
        with psycopg.connect(args.database_url) as db:
            db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            snapshot=read_snapshot(db)
            plan=compile_ask(ask,snapshot,question=args.question,reference=reference,auto_repair=args.auto_repair)
            answer=execute_pipeline(plan,snapshot,db)
        print(json.dumps(answer,sort_keys=True,ensure_ascii=False))
        return 0
    except CompileError as exc:
        print(json.dumps(dict(accepted=False,code=exc.code,violations=exc.violations)),file=sys.stderr)
        return 2
    except (ValueError, OSError, psycopg.Error):
        # Driver error strings may contain connection credentials.
        print('Ask input or database unavailable.',file=sys.stderr)
        return 2

if __name__=='__main__': raise SystemExit(main())

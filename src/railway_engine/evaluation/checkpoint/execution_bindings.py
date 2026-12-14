"""Audited execution input revisions; independent labels remain byte-identical."""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb
from railway_engine.review import digest
from railway_engine.storage import Storage
from .bindings import register_json
from .contracts import load_json
from .runner import atomic


def repin_case(case, corpus, *, version):
    if type(version) is not int or version <= case['case_version']:
        raise ValueError('execution version must advance')
    return deepcopy(case) | dict(case_version=version,corpus_sha256=digest(corpus))


def require_same_sources(original, current):
    def key(entry): return entry['record_id'] or entry['passage_id']
    updated={key(e):e for e in current['entries']}
    if len(updated)!=len(current['entries']):
        raise ValueError('duplicate captured source identity')
    for entry in original['entries']:
        new=updated.get(key(entry))
        if new is None or {k:v for k,v in entry.items() if k not in ('content','reading_id')} != {
                k:v for k,v in new.items() if k not in ('content','reading_id')}:
            raise ValueError('captured source identity changed; new labelling is required')
        # Republication may reuse an immutable observation in a newer reading.
        # Its publication time is metadata, while every value/flag/source stays exact.
        before=json.loads(entry['content']);after=json.loads(new['content'])
        if {k:v for k,v in before.items() if k not in ('reading_id','recorded_at')} != {
                k:v for k,v in after.items() if k not in ('reading_id','recorded_at')}:
            raise ValueError('captured source content changed; new labelling is required')


def load_execution_bindings(path):
    # Private operator artifacts can contain whole held documents. The public
    # golden/import reader keeps its existing 20 MiB bound and strict decoder.
    return load_json(path,max_bytes=128*1024*1024)


def execution_corpus(db, corpora):
    """Match the app's held sources, rather than only the labeller's source cards."""
    ids={e['record_id'] or e['passage_id'] for c in corpora.values() for e in c['entries']}
    ids.update(str(r[0]) for r in db.execute('SELECT record_id FROM stats.observations_at(NULL,statement_timestamp(),statement_timestamp())'))
    ids.update(str(r[0]) for r in db.execute('SELECT id FROM doc.passage WHERE reading_id IN (SELECT id FROM core.readings_at(statement_timestamp()))'))
    ids.update(str(r[0]) for r in db.execute('SELECT r.id FROM core.records_at(statement_timestamp(),statement_timestamp()) r JOIN core.reading rd ON rd.id=r.reading_id WHERE rd.input_manifest_sha IS NOT NULL'))
    return db.execute('SELECT eval.snapshot(%s::uuid[])',(sorted(ids),)).fetchone()[0]


def refresh_bindings(db, bindings, *, context, raw_root, out):
    if bindings.get('sha256')!=digest({k:v for k,v in bindings.items() if k!='sha256'}):
        raise ValueError('changed execution bindings')
    if Path(out).exists():
        raise ValueError('use a fresh execution binding output')
    source_id=str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
    storage=Storage(raw_root,db)
    revised=deepcopy(bindings);corpora={};mapping={};provenance=[]
    with db.transaction():
        current=execution_corpus(db,bindings['corpora'])
        for sha,corpus in bindings['corpora'].items():
            if digest(corpus)!=sha:raise ValueError('changed original corpus')
            require_same_sources(corpus,current)
            if any('series_id' in json.loads(e['content']) for e in current['entries']) and not current['catalogue_ids']:
                raise ValueError('statistics fixture has no accepted catalogue; run standard retained bootstrap first')
            register_json(storage,current,source_id)
            corpora[digest(current)]=current;mapping[sha]=current
        for case in bindings['cases']:
            version=db.execute('SELECT max(case_version)+1 FROM eval.case_pool WHERE case_id=%s',(case['case_id'],)).fetchone()[0]
            updated=repin_case(case,mapping[case['corpus_sha256']],version=version)
            receipt=db.execute('SELECT eval.register_execution_inputs(%s,%s,%s,%s,%s)',
                (Jsonb(context),case['case_version'],Jsonb(updated),Jsonb(bindings['corpora'][case['corpus_sha256']]),
                 Jsonb(mapping[case['corpus_sha256']]))).fetchone()[0]
            revised['cases'][revised['cases'].index(case)]=updated
            provenance.append(receipt)
    revised['corpora']=corpora
    revised['execution_inputs']=dict(original_bindings_sha256=bindings['sha256'],derivations=provenance)
    revised['sha256']=digest({k:v for k,v in revised.items() if k!='sha256'})
    atomic(Path(out),revised)
    return revised


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bindings',required=True,type=Path)
    parser.add_argument('--out',required=True,type=Path)
    args=parser.parse_args(argv)
    context={k:os.environ[v] for k,v in (('user_id','RAIL_USER_ID'),('workspace_id','RAIL_WORKSPACE_ID'))}
    with psycopg.connect(os.environ['RAIL_EVAL_ADMIN_DATABASE_URL'],autocommit=True) as db:
        if not db.execute('SELECT current_database()').fetchone()[0].startswith(('rail_eval_','rail_test_')):
            raise ValueError('dedicated evaluation fixture required')
        result=refresh_bindings(db,load_execution_bindings(args.bindings),context=context,raw_root=os.environ['RAIL_RAW_ROOT'],out=args.out)
    print(json.dumps(dict(bindings_sha256=result['sha256'],cases=len(result['cases']),labels_changed=False)))


if __name__=='__main__':main()

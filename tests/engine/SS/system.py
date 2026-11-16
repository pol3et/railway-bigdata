"""Full comparison/lookup growth probe with real tools and scripted generation."""
import argparse
import asyncio
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os

from db.tests.TC.conftest import Factory
from db.tests.TC.test_occurrences import publish
from tests.engine.TE.conftest import db as database_fixture, ctx as context_fixture
from tests.engine.TF.fixtures import context
from tests.engine.BT.test_turn import turn
from tests.engine.RL.support import LocalPorts, Scripted
from tests.engine.LU.fixtures import ScriptedLookup
from railway_engine.tools.evidence.snapshot import load
from railway_engine.tools.evidence.scoped import read_statistics, routing_candidates
from railway_engine.runtime.routing.statistics import resolve_request
from .fixtures import QUESTION
from .smoke import add_growth, write, query_plans


def run(out):
    out.mkdir(parents=True,exist_ok=True)
    data=Path('/data') if Path('/data').is_dir() else Path.home()/'t9/<user>/data/RAILWAY/b-scoped-snapshot'
    data.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=data,prefix='system-') as tmp:
        root=Path(tmp)
        with contextmanager(database_fixture.__wrapped__)(root) as db:
            ctx=context_fixture.__wrapped__(db)
            baseline=read_statistics(db,ctx,resolve_request(QUESTION,candidates=routing_candidates(db,ctx)))
            revised=[]
            class PublishAfterFreeze(LocalPorts):
                async def freeze_statistics(self, ctx, question):
                    result=await super().freeze_statistics(ctx,question)
                    # A labelled synthetic revision of one retained native cell.
                    with db.transaction():
                        f=Factory(db)
                        f.source,f.dataset,f.series=db.execute("""SELECT d.source_id,s.dataset_id,s.id FROM stats.series s
                          JOIN core.dataset d ON d.id=s.dataset_id WHERE d.publisher_code='rail_pa_total'
                          AND s.dimensions @> '{"geo":"HU","freq":"A","unit":"MIO_PKM"}' LIMIT 1""").fetchone()
                        cap=f.capture(datetime.now(UTC).isoformat())
                        edition,evidence,_=f.edition(capture=cap)
                        # TC's low-level fixture omits the typed locator tag;
                        # the real stream validates the complete public shape.
                        evidence=db.execute("""INSERT INTO raw.evidence(artifact_sha,selector_type,selector,selector_digest,retention,display,strength)
                          VALUES(%s,'json_pointer','{"selector_type":"json_pointer","pointer":"/revision"}',
                          repeat('2',64),'original_bytes','full','native_verified') RETURNING id""", (cap[2],)).fetchone()[0]
                        reading=f.reading(edition)
                        f.publish(reading,observations=[f.obs(evidence,'777777',period='2014')])
                        revised.append(dict(reading_id=str(reading),fetch_id=str(cap[0])))
                    return result
            first,ports=asyncio.run(turn(db,ctx,QUESTION,port_type=PublishAfterFreeze))
            old=load(db,ctx,ports.manifest_handle)
            widgets=[e['data'] for e in first if e['type']=='data-widget']
            before_reopen=asyncio.run(ports.widget(ctx,widget_id=widgets[0]['widget_id'],version=widgets[0]['version'])) if widgets else None
            lookup_question='AT rail passenger kilometres 2014'
            lookup_ctx=context(db)
            lookup_before,lookup_ports=asyncio.run(turn(db,lookup_ctx,lookup_question,model=ScriptedLookup()))
            add_growth(db,root)
            reopened=asyncio.run(ports.widget(ctx,widget_id=widgets[0]['widget_id'],version=widgets[0]['version'])) if widgets else None
            fresh=context(db)
            prepared=read_statistics(db,fresh,resolve_request(QUESTION,candidates=routing_candidates(db,fresh)))
            model=Scripted()
            second,newports=asyncio.run(turn(db,fresh,QUESTION,model=model))
            lookup_after,lookup_new=asyncio.run(turn(db,context(db),lookup_question,model=ScriptedLookup()))
            manifests=dict(old=old['identity_manifest'],new_preparation=prepared['manifest'])
            if newports.manifest:
                manifests['new_admitted']=newports.manifest['identity_manifest']
            checks=dict(old_completed=first[-1]['data']['status']=='completed',
                old_values_frozen=old['observations']==baseline['observations'],
                old_reopen_unchanged=bool(widgets) and reopened==before_reopen,
                old_has_no_revision=not {r['reading_id'] for r in revised} & set(old['identity_manifest']['readings']),
                new_preparation_sees_revision={r['reading_id'] for r in revised} <= set(prepared['manifest']['readings']),
                new_task_completes_after_growth=second[-1]['data']['status']=='completed',
                new_task_generated=model.calls>0,
                lookup_completes_before_growth=lookup_before[-1]['data']['status']=='completed',
                lookup_completes_after_growth=lookup_after[-1]['data']['status']=='completed',
                lookup_values_unchanged=bool(lookup_new.manifest) and lookup_ports.manifest['observations']==lookup_new.manifest['observations'],
                no_unrelated_documents=not prepared['manifest']['representations']['documents'] and not old['representations']['documents'],
                no_row_limit_errors=not any(e['type']=='data-run' and e['data'].get('finish_reason')=='ROW_LIMIT_EXCEEDED'
                    for e in first+second+lookup_before+lookup_after))
            write(out/'head.json',dict(head=os.environ.get('RAIL_SS_HEAD','unspecified'),question=QUESTION))
            write(out/'fixture-counts.json',dict(synthetic_passages=100002,retained_statistics=len(baseline['observations']),revisions=revised))
            write(out/'manifests.json',manifests)
            write(out/'request-scopes.json',db.execute("SELECT args FROM conv.tool_call WHERE tool_name='request_scope' ORDER BY id").fetchall())
            (out/'events.jsonl').write_text(''.join(json.dumps(e)+'\n' for e in first+second+lookup_before+lookup_after))
            write(out/'results.json',dict(first=first[-1],second=second[-1],lookup_before=lookup_before[-1],lookup_after=lookup_after[-1]))
            write(out/'source-locators.json',[e['data'] for e in first if e['type']=='data-source'])
            write(out/'reopen.json',dict(unchanged=checks['old_reopen_unchanged'],widget_refs=[dict(widget_id=w['widget_id'],version=w['version']) for w in widgets]))
            write(out/'query-plans.json',query_plans(db,prepared['manifest']['catalogue']['series'],fresh))
            write(out/'checks.json',checks)
            print(json.dumps(checks))
            assert all(checks.values()), 'Scoped admission system probe failed: '+second[-1]['data']['finish_reason']


if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--out',type=Path,required=True)
    run(parser.parse_args().out)

"""Real merged migrations and small, explicitly synthetic admin-browser records."""
import hashlib
import os
import subprocess
from unittest.mock import patch
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from infra.containers.test_support import migrated_test_database

ROOT = Path(__file__).resolve().parents[3]
ADMIN = ROOT / 'infra/admin'
OWNERS = {'DA', 'DB', 'DC', 'T', 'S', 'G', 'R', 'J', 'H'}


@pytest.fixture(scope='session')
def private_database_server():
    port = int(os.environ.get('RAIL_AD_TEST_POSTGRES_PORT', '55448'))
    if port == 55430:
        raise ValueError('AD requires a private port, not the shared database port 55430')
    env = dict(os.environ, RAIL_AD_TEST_DATABASE='postgres')
    command = ['docker', 'compose', '--env-file', os.devnull, '-p', 'eng-ad-scope-test',
               '-f', str(ROOT / 'db/tests/AD/compose.yaml')]
    try:
        subprocess.run(command + ['up', '-d', '--wait', 'db'], env=env, check=True, capture_output=True)
        with patch.dict(os.environ, {'RAIL_TEST_DATABASE_URL': f'postgresql://postgres@127.0.0.1:{port}/postgres'}):
            yield
    finally:
        subprocess.run(command + ['down', '-v'], env=env, check=True, capture_output=True)


@pytest.fixture(scope='session')
def database(private_database_server):
    with migrated_test_database(OWNERS, 'postgresql://postgres@127.0.0.1:55448/postgres') as url:
        with psycopg.connect(url, autocommit=True, row_factory=dict_row) as conn:
            workspace = conn.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()['id']
            user = conn.execute("SELECT id FROM app.user_account WHERE platform_role='admin'").fetchone()['id']
            conn.execute("""INSERT INTO ops.processor(processor_key,owner_role,lane,queue_key,priority_class,
                max_attempts,backoff,timeout_s,heartbeat_s,idempotency_template,payload_schema,result_schema,
                cost_class,concurrency_cap,network,event_fields,handler,test_ref)
                VALUES('ad.synthetic@1','job_runner','cpu','cpu','admin',3,'{}',30,5,'ad:{id}',
                '{}','{}','none',1,'none','{}','synthetic:unused','db/tests/AD')""")
            flow = conn.execute("""INSERT INTO ops.flow(flow_key,title,kind,owner_role)
                VALUES('ad.synthetic','Synthetic AD flow','process','job_runner') RETURNING id""").fetchone()['id']
            job = conn.execute("""INSERT INTO ops.job(flow_id,job_key,processor_key)
                VALUES(%s,'ad.synthetic','ad.synthetic@1') RETURNING id""", (flow,)).fetchone()['id']
            run_ids = []
            for index, status in enumerate(['failed', 'failed', 'held', 'queued', 'running', 'succeeded', 'cancelled']):
                run = conn.execute("""INSERT INTO ops.run(job_id,processor_key,workspace_id,trigger,
                    requested_by_kind,lane,queue_key,priority,idempotency_key,payload,status,hold_reason,
                    max_attempts,attempt,final,error_code,error_detail,started_at,finished_at,retry_of_run_id)
                    VALUES(%s,'ad.synthetic@1',%s,'manual','admin','cpu','cpu',80,%s,'{}',%s,%s,3,%s,%s,
                    %s,%s,CASE WHEN %s THEN now() END,CASE WHEN %s THEN now() END,%s) RETURNING id""",
                    (job,workspace,f'ad-synthetic-{index}',status,'budget' if status=='held' else None,
                     2 if index==1 else 1,status in ('succeeded','cancelled') or index==1,
                     'synthetic_failure' if status=='failed' else None,
                     'Synthetic AD test failure' if status=='failed' else None,
                     status in ('failed','running','succeeded'),status in ('failed','succeeded','cancelled'),
                     run_ids[0] if index==1 else None)).fetchone()['id']
                run_ids.append(run)
                conn.execute("INSERT INTO ops.run_event(run_id,workspace_id,kind) VALUES(%s,%s,%s)",
                             (run,workspace,{'running':'started'}.get(status,status)))
            conversation = conn.execute("""INSERT INTO conv.conversation(workspace_id,created_by,title)
                VALUES(%s,%s,'Synthetic AD conversation') RETURNING id""", (workspace,user)).fetchone()['id']
            for seq in (1,2):
                message = conn.execute("""INSERT INTO conv.message(workspace_id,conversation_id,seq,role,parts)
                    VALUES(%s,%s,%s,'user','[]') RETURNING id""", (workspace,conversation,seq)).fetchone()['id']
                conn.execute("""INSERT INTO conv.feedback(workspace_id,conversation_id,message_id,user_id,
                    polarity,target_kind,target_id,created_at) VALUES(%s,%s,%s,%s,'dislike','message',%s,
                    '2026-11-01T00:00:00Z')""", (workspace,conversation,message,user,str(message)))
            conn.execute("""INSERT INTO conv.feedback(workspace_id,conversation_id,message_id,user_id,polarity,
                target_kind,target_id,created_at) VALUES(%s,%s,%s,%s,'cleared','message',%s,'2026-11-02T00:00:00Z')""",
                (workspace,conversation,message,user,str(message)))
            conn.execute("""INSERT INTO conv.case(workspace_id,cluster_key,message_id,severity,signal_names)
                VALUES(%s,'ad.synthetic',%s,'test',ARRAY['synthetic_failure'])""", (workspace,message))
            conn.execute("""INSERT INTO conv.conversation(workspace_id,created_by,title)
                VALUES(%s,%s,'Synthetic empty AD conversation')""", (workspace,user))
            # Signed integer micro-dollars, with an unresolved reservation and an explicit adjustment.
            for kind,amount in [('reservation',1000),('release',-1000),('settlement',600),
                                ('reservation',2000),('adjustment',-50)]:
                conn.execute("""INSERT INTO ops.spend_entry(workspace_id,kind,allowance,role_label,amount_micro_usd)
                    VALUES(%s,%s,'pipeline','ad.synthetic',%s)""", (workspace,kind,amount))
            # H's actual writer, actual seeded item kind and SQL canonical payload hash.
            for index in range(2):
                payload = {'kind':'cases','data':{'synthetic':True,'index':index}}
                conn.execute("""SELECT review.put_item(jsonb_build_object('kind','label.case','payload',%s::jsonb,
                    'payload_sha256',review.digest(%s),'workspace_id',%s::text),%s)""",
                    (Jsonb(payload),Jsonb(payload),workspace,user))
            sources=[]
            artifacts=[]
            for index in range(2):
                sources.append(conn.execute("""INSERT INTO raw.source(source_key,publisher_label,kind)
                    VALUES(%s,'Synthetic AD source','document') RETURNING id""",(f'ad-synthetic-{index}',)).fetchone()['id'])
            for index,(source,retention,size) in enumerate([(0,'original',100),(0,'regenerable',40),
                (0,'regenerable',60),(1,'original',200),(1,'unique_derived',30),(0,'regenerable',5),(1,'regenerable',9)]):
                sha=hashlib.sha256(f'AD synthetic register {index}'.encode()).hexdigest()
                artifacts.append(sha)
                conn.execute("""INSERT INTO raw.artifact(sha256,byte_count,media_type,storage_key,artifact_class,
                    durability,source_id,retention_class,stored_at) VALUES(%s,%s,'text/plain',%s,'parse_output',
                    %s,%s,%s,'2026-11-01T00:00:00Z')""",(sha,size,f'sha256/{sha[:2]}/{sha[2:4]}/{sha}',retention,sources[source],retention))
            actor=Jsonb({'workspace_id':str(workspace),'user_id':str(user)})
            for index,action,params,state in [(2,'storage.cleanup',{},'removed'),
                (5,'storage.cleanup',{'dry_run':True},'removed'),(6,'storage.cleanup',{},'removed'),
                (6,'storage.restore',{},'present'),(0,'storage.access',{},'present')]:
                conn.execute('SELECT raw.storage_audit(%s,%s,%s,%s,%s)',
                             (artifacts[index],action,actor,Jsonb(params),Jsonb({'state':state})))
        yield {'url':url,'workspace':workspace,'user':user,'conversation':conversation,'runs':run_ids,
               'artifacts':artifacts,'sources':sources}


@pytest.fixture
def admin(database):
    options=conninfo_to_dict(database['url'])
    options.update(user='admin_ro',autocommit=True,row_factory=dict_row)
    with psycopg.connect(**options) as conn:
        assert conn.execute('SELECT current_user AS role').fetchone()['role']=='admin_ro'
        yield conn


@pytest.fixture
def saved_queries():
    path=ADMIN / 'saved-queries.sql'
    assert path.is_file(), 'AD saved-queries.sql has not been implemented'
    # Delimiters are deliberately parsed independently from the export utility.
    result={}
    name=None
    lines=[]
    for line in path.read_text().splitlines():
        if line.startswith('-- name: '):
            if name:
                result[name]='\n'.join(lines).strip()
            name=line.removeprefix('-- name: ')
            lines=[]
        elif name:
            lines.append(line)
    if name:
        result[name]='\n'.join(lines).strip()
    assert result, 'No named AD queries'
    return result

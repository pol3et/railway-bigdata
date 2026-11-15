"""Sanitized attempt ledger export; queries do not expose credentials or prompts."""
import json
from pathlib import Path
import psycopg
from psycopg.rows import dict_row
from railway_engine.api.stream.bootstrap import host_url,local_environment


def export_ledger(env,destination):
    env=local_environment(env)
    with psycopg.connect(host_url(env['RAIL_MIGRATOR_DATABASE_URL'],env.get('RAIL_POSTGRES_PORT','55457'))) as db, db.cursor(row_factory=dict_row) as cursor:
        calls=cursor.execute("""SELECT a.request_id,a.params->>'reasoning_effort' AS reasoning_effort,
            a.params->'run_ref' AS run_ref,c.model_id,c.status,c.input_tokens,c.cached_tokens,c.output_tokens,c.reasoning_tokens,
            c.usage_known,(SELECT coalesce(sum(s.amount_micro_usd),0) FROM ops.spend_entry s
            WHERE coalesce(s.model_call_id,s.id)=a.request_id) AS charged_micro_usd,c.provider_request_id
            FROM ops.admin_action a LEFT JOIN ops.model_call c ON c.id=a.request_id
            WHERE a.action='model_attempt_started' AND a.params->>'budget_scope'='b-xweb-live' ORDER BY a.at""").fetchall()
    rows=[dict(row,charged_micro_usd=int(row['charged_micro_usd'])) for row in calls]
    record=dict(scope='b-xweb-live',cap_micro_usd=300000,charged_micro_usd=sum(row['charged_micro_usd'] for row in rows),
        unresolved=any(not row['usage_known'] for row in rows),calls=rows)
    Path(destination).write_text(json.dumps(record,indent=2,default=str)+'\n')
    assert record['charged_micro_usd']<=300000, 'Gateway attempt cap exceeded'
    return record


if __name__=='__main__':
    import os
    import sys
    result=export_ledger(dict(os.environ),sys.argv[1])
    print(json.dumps({k:v for k,v in result.items() if k!='calls'}))

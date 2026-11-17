"""Short transactions commit reservation before network I/O."""
import time
import psycopg
from psycopg.types.json import Jsonb


class Ledger:
    def __init__(self,url):self._url=url

    def call(self,name,context,payload):
        if name not in ('ops.web_reserve','ops.web_settle'):
            raise ValueError('Unknown web operation')
        with psycopg.connect(self._url,connect_timeout=3,options='-c statement_timeout=3000 -c lock_timeout=3000') as db:
            from railway_engine.api.stream.store import verify_role
            verify_role(db,['rail_web_executor'])
            return db.execute('SELECT '+name+'(%s,%s)',(Jsonb(context),Jsonb(payload))).fetchone()[0]

    def health(self):
        with psycopg.connect(self._url,connect_timeout=3) as db:
            from railway_engine.api.stream.store import verify_role
            verify_role(db,['rail_web_executor'])
            db.execute("SELECT 'ops.web_reserve(jsonb,jsonb)'::regprocedure").fetchone()

    def reserve(self,admission):
        c={k:admission[k] for k in ('workspace_id','user_id')}
        return self.call('ops.web_reserve',c,admission)

    def settle(self,admission,payload):
        c={k:admission[k] for k in ('workspace_id','user_id')}
        return self.call('ops.web_settle',c,payload)

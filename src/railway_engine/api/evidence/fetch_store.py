"""Authorize saved offers, then project a durable acquisition for that answer."""
import os
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb
from psycopg.conninfo import make_conninfo

from railway_engine.acquisition.requests import FetchService
from railway_engine.acquisition.requests.progress import read_progress
from railway_engine.calculations.contracts import validator
from railway_engine.jobs import Jobs, JobContext
from railway_engine.jobs.bootstrap import verify_fetch


class FetchStore:
    def __init__(self, store):
        self.store = store

    def _jobs(self):
        url = os.environ.get('RAIL_FETCH_DATABASE_URL')
        if not url:
            raise RuntimeError('Fetch storage is not configured')
        return Jobs(make_conninfo(url,connect_timeout=3,options='-c statement_timeout=3000 -c lock_timeout=3000'))

    def _context(self, conversation, request):
        return JobContext(UUID(self.store.scope['workspace_id']), UUID(request),
                          UUID(self.store.scope['user_id']), UUID(conversation))

    def _offer(self, db, conversation, offer):
        value = db.execute('SELECT conv.fetch_offer_get(%s,%s,%s) AS value',
            (Jsonb(self.store.scope), conversation, offer)).fetchone()['value']
        validator('schema/fetch.schema.json#/$defs/Offer').validate(value)
        return value

    def _project(self, db, receipt, offer):
        ctx = self._context(offer['conversation_id'], str(receipt['request_id']))
        status = read_progress(db, receipt, ctx)
        # Shared acquisition never transfers the first answer's retry intent.
        chip = None
        if status['state'] == 'parsed':
            chip = dict(id='fetch:' + offer['offer_id'], label='Ask again',
                consequence='Uses a fresh snapshot; keeps this answer.',
                action=dict(kind='ask_patch', stored_ask_ref=offer['stored_ask_ref'], patch_ref=offer['patch_ref']))
        value = dict(status, request_id=str(receipt['request_id']), offer_id=offer['offer_id'], ask_again=chip)
        validator('schema/fetch.schema.json#/$defs/Status').validate(value)
        return value

    def request(self, payload):
        validator('schema/fetch.schema.json').validate(payload)
        jobs = self._jobs()
        with jobs.connection() as db, db.transaction():
            offer = self._offer(db,payload['conversation_id'],payload['offer_id'])
            ctx = self._context(payload['conversation_id'],payload['request_id'])
            if not verify_fetch(jobs):
                raise RuntimeError('Fetch workers are not registered')
            result = FetchService(jobs,runner_verified=True).request_fetch(
                offer['link_id'],'store_document',context=ctx,offer=offer,connection=db)
            if not result['request_id']:
                raise psycopg.errors.InsufficientPrivilege('Offer unavailable')
            receipt = db.execute('SELECT * FROM acq.fetch_request WHERE request_id=%s', (result['request_id'],)).fetchone()
            return dict(duplicate=result['status']=='duplicate',status=self._project(db,receipt,offer))

    def status(self, request_id, conversation_id):
        with self._jobs().connection() as db, db.transaction():
            db.execute('SELECT conv.stream_fetch_scope(%s,%s)',(Jsonb(self.store.scope),conversation_id))
            receipt = db.execute('''SELECT * FROM acq.fetch_request WHERE request_id=%s
                AND workspace_id=%s AND conversation_id=%s AND offer_id IS NOT NULL''',
                (request_id,self.store.scope['workspace_id'],conversation_id)).fetchone()
            if receipt is None:
                raise psycopg.errors.InsufficientPrivilege('Fetch unavailable')
            offer = self._offer(db,conversation_id,str(receipt['offer_id']))
            return self._project(db,receipt,offer)

    def by_offer(self, offer_id, conversation_id):
        with self._jobs().connection() as db, db.transaction():
            offer = self._offer(db,conversation_id,offer_id)
            receipt = db.execute('''SELECT * FROM acq.fetch_request WHERE workspace_id=%s
                AND conversation_id=%s AND link_id=%s AND snapshot_sha256=%s''',
                (offer['workspace_id'],conversation_id,offer['link_id'],offer['snapshot_sha256'])).fetchone()
            return None if receipt is None else self._project(db,receipt,offer)

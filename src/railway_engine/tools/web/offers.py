"""An offer is authored from checked scope, never source passages or raw questions."""
import asyncio
import json
from pathlib import Path
from psycopg.types.json import Jsonb

from .provider import validate_query

ROOT=Path(__file__).resolve().parents[4]


def public_query(country,metric,baseline,target):
    return validate_query(dict(query=json.dumps(dict(country=country,measure=metric,from_period=baseline,to_period=target),ensure_ascii=False),
        preferred_domains=json.loads((ROOT/'config/web-search/domains.json').read_text())['domains'],start_date=None,end_date=None))


async def offer_search(ports,ctx,answer,query,*,numbers_checked,retrieval_ok,passage_count,coverage_state):
    if not numbers_checked or not retrieval_ok or passage_count or coverage_state not in ('not_covered','not_observed'):return None
    if not hasattr(ports,'api'):return None
    p=dict(source_run_id=ctx['agent_run_id'],answer=answer,query=validate_query(query),numbers_checked=True,
        retrieval_ok=True,passage_count=0,coverage_state=coverage_state)
    def write():
        with ports.api.transaction():
            return ports.api.execute('SELECT conv.web_offer_put(%s,%s)',(Jsonb(ctx),Jsonb(p))).fetchone()[0]
    return await asyncio.to_thread(write)

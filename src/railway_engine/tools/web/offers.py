"""An offer is authored from checked scope, never source passages or raw questions."""
import asyncio
import json
from pathlib import Path
from copy import deepcopy
from uuid import NAMESPACE_URL, uuid5
from psycopg.types.json import Jsonb

from .provider import validate_query
from railway_engine.contracts.display_labels import GEO_LABELS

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


def statistics_gap_payload(ctx, answer, admission, offer_id):
    from railway_engine.calculations.contracts import validator
    validator('schema/statistics-gap-offer.schema.json#/$defs/WebAdmission').validate(admission)
    if admission['version']=='statistics-gap-admission/2':
        query = public_query(GEO_LABELS.get(admission['geo'], admission['geo']), admission['heard'], None, None)
        if admission['wants_explanation']:
            content = json.loads(query['query'])
            content['purpose'] = 'Find the measure over time and documented explanations; do not infer causes from statistics.'
            query['query'] = json.dumps(content, ensure_ascii=False)
        query = validate_query(query)
    else:
        query = public_query(GEO_LABELS.get(admission['geo'], admission['geo']), admission['metric_id'],
                             admission['period_from'], admission['period_to'])
    return dict(source_run_id=ctx['agent_run_id'], offer_id=offer_id, answer=deepcopy(answer),
        admission_kind='statistics_gap', numbers_checked=True, statistics_gap=deepcopy(admission),
        query=query)


def attach_statistics_search(db, ctx, answer, web_gap):
    """Persist a consent offer in the answer transaction; never dispatch search."""
    result = deepcopy(answer)
    ident = str(uuid5(NAMESPACE_URL, 'statistics-gap-web:'+ctx['agent_run_id']))
    result['gap_offers']['items'].append(dict(metadata=deepcopy(web_gap['gap']), action=None, web_offer_id=ident))
    result['next_actions'].append(dict(kind='search_web', label=web_gap['label'], ref=ident))
    payload = statistics_gap_payload(ctx, result, web_gap['admission'], ident)
    # Keep optional discovery failure inside its savepoint; checked results and
    # stored source/interval actions remain publishable if search is unavailable.
    try:
        from contextlib import nullcontext
        with db.transaction() if hasattr(db, 'transaction') else nullcontext():
            saved = db.execute('SELECT conv.web_offer_put(%s,%s)', (Jsonb(ctx), Jsonb(payload))).fetchone()[0]
        if saved and saved['offer_id'] == ident:
            return result
    except Exception:
        pass
    return deepcopy(answer)

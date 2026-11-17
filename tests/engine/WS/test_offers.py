import asyncio
from copy import deepcopy
from types import SimpleNamespace
import pytest

from railway_engine.tools.web.offers import offer_search,public_query


def test_query_uses_public_labels_and_typed_periods_only():
    q=public_query('Austria','Rail freight tonnes','2008','2009')
    assert 'Austria' in q['query'] and '2008' in q['query']
    assert q['start_date'] is None and q['end_date'] is None


@pytest.mark.parametrize('patch',[dict(numbers_checked=False),dict(retrieval_ok=False),dict(passage_count=1),dict(coverage_state='source_failed'),dict(coverage_state='insufficient_evidence')])
def test_ineligible_hook_does_not_open_database(patch):
    class Unavailable:
        def transaction(self):raise AssertionError('ineligible offer touched storage')
    kw=dict(numbers_checked=True,retrieval_ok=True,passage_count=0,coverage_state='not_covered')|patch
    assert asyncio.run(offer_search(SimpleNamespace(api=Unavailable()),{}, {},public_query('Austria','Freight','2008','2009'),**kw)) is None


def test_normal_hook_does_not_mutate_parent_answer():
    from contextlib import nullcontext
    calls=[]
    class Database:
        def transaction(self):return nullcontext()
        def execute(self,sql,args):calls.append((sql,args));return SimpleNamespace(fetchone=lambda:[dict(offer_id='offer')])
    answer=dict(claims=[dict(text='checked value')]);before=deepcopy(answer)
    result=asyncio.run(offer_search(SimpleNamespace(api=Database()),dict(agent_run_id='run'),answer,public_query('Austria','Freight','2008','2009'),
        numbers_checked=True,retrieval_ok=True,passage_count=0,coverage_state='not_covered'))
    assert result['offer_id']=='offer' and len(calls)==1 and answer==before

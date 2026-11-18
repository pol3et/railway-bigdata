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


def test_statistics_gap_admission_is_distinct_from_document_retrieval():
    from railway_engine.tools.web.offers import statistics_gap_payload
    admission=dict(version='statistics-gap-admission/1', metric_id='rail.passengers', geo='HU',
        binding_id='eurostat.rail_pa_total.ths_pas', frequency='A', period_from='2015', period_to='2020',
        periods=[str(y) for y in range(2015,2021)])
    p=statistics_gap_payload({'agent_run_id':'run'}, {'claims':[]}, admission, 'offer')
    assert p['admission_kind']=='statistics_gap' and p['statistics_gap']==admission
    assert not {'retrieval_ok','passage_count'} & set(p)
    assert p['numbers_checked'] is True


def test_statistics_web_offer_is_saved_without_automatic_search():
    from railway_engine.tools.web.offers import attach_statistics_search
    from tests.engine.RL.test_gap_offers import compile_offers
    calls=[]
    class Database:
        def execute(self, sql, args):
            calls.append((sql,args))
            p=args[1].obj
            assert p['admission_kind']=='statistics_gap'
            return SimpleNamespace(fetchone=lambda:[dict(offer_id=p['offer_id'])])
    web=next(o for o in compile_offers(False)[-1] if 'admission' in o)
    answer=dict(next_actions=[],gap_offers=dict(version='statistics-gap-offers/1',items=[]))
    result=attach_statistics_search(Database(),dict(agent_run_id='run'),answer,web)
    assert len(calls)==1 and 'conv.web_offer_put' in calls[0][0]
    assert result['next_actions'][0]['kind']=='search_web'
    assert result['gap_offers']['items'][0]['web_offer_id']==result['next_actions'][0]['ref']
    assert answer['next_actions']==[]

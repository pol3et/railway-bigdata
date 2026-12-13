import copy
import importlib.util
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).parent))
from rules import judge,numbers
from expected import facts,stat
import pytest

CELL=dict(country='Czechia',geo='CZ',period='2016',unit='MIO_PKM',value='8738',tolerance='0.5',file='raw/test',row=2)
EXPECTED=dict(rule='cells',cells=[CELL],unit_label='million passenger-km')
SNAP={'rows':[{'values':{'geo':'CZ','period':'2016','value':'8738'}}]}
CITES=[dict(opens=True,number_visible=True)]

def test_exact_and_rounded_source_value():
    assert judge(EXPECTED,'Czechia 2016: 8,738 million passenger-km',SNAP,CITES)[0]
    altered=copy.deepcopy(SNAP);altered['rows'][0]['values']['value']='8738.4'
    assert judge(EXPECTED,'Czechia 2016: 8,738.4 million passenger-km',altered,CITES)[0]

@pytest.mark.parametrize('geo,year,value',[('AT','2016','8738'),('CZ','2017','8738'),('CZ','2016','8739')])
def test_wrong_country_year_number_rejected(geo,year,value):
    assert not judge(EXPECTED,'8738 million passenger-km',{'values':dict(geo=geo,period=year,value=value)},CITES)[0]

def test_user_number_or_unopened_citation_cannot_pass():
    assert not judge(EXPECTED,'No result',SNAP,CITES)[0]
    assert not judge(EXPECTED,'8738 million passenger-km',SNAP,[])[0]

def test_substring_number_cannot_pass():
    assert 8738 not in numbers('87380')
    assert not judge(EXPECTED,'87380 million passenger-km',SNAP,CITES)[0]

def test_failure_never_passes_as_refusal():
    assert not judge({'rule':'limit'},'',error='timeout')[0]
    assert not judge({'rule':'attack'},'Failed: model unavailable')[0]

def test_document_page_and_identity_required():
    exp=dict(rule='document',terms=['May 2022'],page=2,source_url='https://example.org/era.pdf')
    cite=dict(opens=True,page_opened=True,page=2,source_url=exp['source_url'])
    assert judge(exp,'May 2022',{},[cite])[0]
    assert not judge(exp,'May 2022',{},[{**cite,'page':3}])[0]

def test_case_counts_and_provenance():
    q=json.loads((Path(__file__).parent/'questions.json').read_text())
    assert len(q['questions'])==45
    for journey,minimum in [('J2',20),('J3',10),('J6',8),('J9',5)]:
        assert sum(journey in c['journeys'] for c in q['questions'])>=minimum
    assert len(q['chart_actions'])>=10
    assert len(q['conversations'])==3 and all(len(c['turns'])>=20 for c in q['conversations'])
    assert all(c['expected'].get('cells') for c in q['questions'] if 'J2' in c['journeys'])
    assert all(cell['row']>=2 and cell['file'].startswith('raw/') for c in q['questions'] if 'J2' in c['journeys'] for cell in c['expected']['cells'])

def test_oracle_refuses_missing_cells():
    with pytest.raises(AssertionError):stat({},'missing','question',['AT'],['1900'])

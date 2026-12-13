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
SNAP={'rows':[{'values':{'geo':'CZ','period':'2016','value':'8738','_vw_unit':'MIO_PKM'}}]}
CITES=[dict(opens=True,number_visible=True)]

def test_exact_and_rounded_source_value():
    assert judge(EXPECTED,'Czechia 2016: 8,738 million passenger-km',SNAP,CITES)[0]
    altered=copy.deepcopy(SNAP);altered['rows'][0]['values']['value']='8738.4'
    assert judge(EXPECTED,'Czechia 2016: 8,738.4 million passenger-km',altered,CITES)[0]

@pytest.mark.parametrize('geo,year,value',[('AT','2016','8738'),('CZ','2017','8738'),('CZ','2016','8739')])
def test_wrong_country_year_number_rejected(geo,year,value):
    assert not judge(EXPECTED,'8738 million passenger-km',{'values':dict(geo=geo,period=year,value=value,_vw_unit='MIO_PKM')},CITES)[0]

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
    assert len(q['questions'])==46
    for journey,minimum in [('J2',20),('J3',10),('J6',8),('J9',5)]:
        assert sum(journey in c['journeys'] for c in q['questions'])>=minimum
    assert len(q['chart_actions'])>=10
    assert len(q['conversations'])==3 and all(len(c['turns'])>=20 for c in q['conversations'])
    assert all(c['expected'].get('cells') for c in q['questions'] if 'J2' in c['journeys'])
    assert all(cell['row']>=2 and cell['file'].startswith('raw/') for c in q['questions'] if 'J2' in c['journeys'] for cell in c['expected']['cells'])

def test_oracle_refuses_missing_cells():
    with pytest.raises(AssertionError):stat({},'missing','question',['AT'],['1900'])

def test_wrong_observation_citation_never_passes():
    cites=[dict(opens=True,number_visible=True,kind='observation',source_matches=False)]
    assert not judge(EXPECTED,'8738 million passenger-km',SNAP,cites)[0]

def test_wrong_unit_rejected_even_if_number_and_visible_words_match():
    wrong=copy.deepcopy(SNAP);wrong['rows'][0]['values']['_vw_unit']='THS_PAS'
    assert not judge(EXPECTED,'8738 million passenger-km',wrong,CITES)[0]

def test_raw_oracle_checks_hash_rows_and_decimal_rounding(tmp_path,monkeypatch):
    import expected as oracle
    import hashlib
    repo=tmp_path/'repo';data=tmp_path/'data'
    source=b'geo,unit,TIME_PERIOD,OBS_VALUE\nAT,MIO_PKM,2000,123.40\nAT,MIO_PKM,2001,\n'
    sha=hashlib.sha256(source).hexdigest();path=oracle.capture_path(data,sha);path.parent.mkdir(parents=True);path.write_bytes(source)
    manifest=repo/'src/railway_engine/bootstrap/demo-captures.json';manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps(dict(captures=[dict(sha256=sha,item_key='rail_pa_total:data',role='data')])))
    monkeypatch.setattr(oracle,'REPO',repo)
    captures,series=oracle.load(data)
    cell=series[('rail_pa_total','MIO_PKM','AT','2000')]
    assert cell['value']=='123.40' and cell['row']==2 and cell['tolerance']=='0.005'
    assert ('rail_pa_total','MIO_PKM','AT','2001') not in series
    path.write_bytes(source+b'changed')
    with pytest.raises(AssertionError):oracle.load(data)

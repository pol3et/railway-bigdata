"""Explicit scripted interpretations for legacy edit-executor regression tests."""
from copy import deepcopy


def op(kind, **values):
    return dict(kind=kind,base_period=None,scale=None,geo=None,status=None) | values


INDEX = op('index',base_period='2010',scale='100')
APPEND = op('append',geo='EU27_2020')
STATUS = op('status',status='estimated')
PLANS = {
    'Index to 2010': [INDEX],
    'Index to 2011': [op('index',base_period='2011',scale='100')],
    'Index to 2010 and show estimates': [INDEX,STATUS],
    'Index to 2010; show estimates': [INDEX,STATUS],
    'Index to 2010; add the published EU total; show estimates': [INDEX,APPEND,STATUS],
    'Index to 2010; add published EU total; show estimates': [INDEX,APPEND,STATUS],
    'Index to 2010; show it per capita': [INDEX,op('unsupported')],
    'Index to 1900; add published EU total; show estimates': [op('index',base_period='1900',scale='100'),APPEND,STATUS],
    'Index to 2010; show estimates; add published EU total': [INDEX,STATUS,APPEND],
    'Index to 2010; show estimates; add EU average': [INDEX,STATUS,op('append')],
    'show estimates': [STATUS],
    'add published EU total': [APPEND],
    'Add the EU average': [op('append')],
    'show it per capita': [op('unsupported')],
}


def plan_for(text):
    return dict(operations=deepcopy(PLANS[text]))

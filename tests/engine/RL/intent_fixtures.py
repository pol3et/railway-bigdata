"""Explicit reading labels for the QA trace replay, never production parsing."""
from copy import deepcopy


def requirement(operation, *, source=0, geos=(), references=(), start=None, end=None,
                frequency=None, unit=None, fn=None, across=None, order=None, n=None,
                input_operation=None):
    return dict(operation=operation, source=source, geos=list(geos), references=list(references),
                start=start, end=end, frequency=frequency, unit=unit, fn=fn, across=across,
                order=order, n=n, input_operation=input_operation)


READINGS = {
    'QA003': [requirement('unit_scale', geos=['AT'], start='2025', end='2025', unit='MIO_T')],
    'QA014': [requirement('series', geos=['AT','HU'], references=['EU27_2020'], start='2022', end='2022')],
    'QA021': [requirement('top_n', start='2019', end='2025', n=5, input_operation='change.pct'),
              requirement('rank', start='2019', end='2025', order='desc', input_operation='change.pct')],
    'QA024': [requirement('geo_difference', geos=['AT','HU'])],
    'QA025': [requirement('ratio', geos=['AT','HU'])],
    'QA026': [requirement('share', geos=['AT'], references=['EU27_2020'])],
    'QA027': [requirement('change.pct', geos=['HU'], start='2019', end='2020')],
    'QA030': [requirement('aggregate', geos=['AT'], start='2010', end='2012', fn='sum', across='time')],
    'QA031': [requirement('aggregate', geos=['AT','HU','DE','FR','PL'], start='2025', end='2025', fn='mean', across='geo')],
    'QA032': [requirement('aggregate', geos=['AT','HU','DE','FR','PL'], start='2025', end='2025', fn='median', across='geo')],
    'QA033': [requirement('aggregate', geos=['AT'], start='2010', end='2014', fn=fn, across='time') for fn in ('count','min','max')],
    'QA036': [requirement('series', geos=['AT','HU'], start='2019', end='2021'),
              requirement('rank', geos=['AT','HU'], start='2019', end='2020', order='desc', input_operation='change.pct'),
              requirement('rank', geos=['AT','HU'], start='2020', end='2021', order='desc', input_operation='change.pct')],
    'QA038': [requirement('roll_up', geos=['HU'], frequency='Q', start='2025-Q1',end='2025-Q4'),
              requirement('series', source=1, geos=['HU'], frequency='A', start='2025', end='2025')],
}


def annotated(case):
    value = deepcopy(next(c['arguments']['ask'] for c in case['calls'] if c['name']=='submit_plan'))
    value['requested'] = deepcopy(READINGS[case['id']])
    return value


def corrected(case):
    a = annotated(case)
    ident = case['id']
    native = {'kind':'native','index':0}
    if ident=='QA003': a['steps']=[dict(op='unit_scale', unit='MIO_T')]
    elif ident=='QA014':
        a['references']=[dict(id='EU27_2020', **{'from':{'heard':'EU-27'}})]
        a['assumptions']=[]
    elif ident=='QA021':
        a['steps']=[{'op':'change.pct','from':'2019','to':'2025','by':'geo'}, {'op':'rank','order':'desc'}, {'op':'top_n','n':5}]
    elif ident=='QA027': a['steps']=[{'op':'change.pct','from':'2019','to':'2020','by':'geo'}]
    elif ident=='QA030': a['steps']=[dict(op='aggregate',fn='sum',across='time',missing='complete')]
    elif ident=='QA033':
        a['steps']=[dict(op='aggregate',fn=fn,across='time',missing='available',input=native) for fn in ('count','min','max')]
    elif ident=='QA036':
        a['steps']=[{'op':'change.pct','from':start,'to':end,'by':'geo','input':native} for start,end in [('2019','2020'),('2020','2021')]]
        a['steps'] += [dict(op='rank',order='desc',input={'kind':'step','index':i}) for i in (0,1)]
    elif ident=='QA038':
        a['period'].update({'from':'2025-Q1','to':'2025-Q4'})
        a['measures'].append(dict(metric=a['measures'][0]['metric'], **{'from':a['measures'][0]['from']}, scope=dict(
            frequency={'value':'A','origin':{'heard':'native annual'}},
            period={'from':'2025','to':'2025','origin':{'heard':'2025'}})))
    a['outputs']=([{'show':'series'}] if ident=='QA014' else
                  [{'show':'step','step':i} for i in (0,1,2)] if ident=='QA033' else
                  [{'show':'series','source':0},{'show':'step','step':2},{'show':'step','step':3}] if ident=='QA036' else
                  [{'show':'step','step':0},{'show':'series','source':1}] if ident=='QA038' else
                  [{'show':'step','step':len(a['steps'])-1}])
    return a

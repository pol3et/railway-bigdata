"""Complete synthetic annual and quarterly evidence, explicitly not live data."""
from copy import deepcopy
import json
from uuid import NAMESPACE_URL, uuid5
from .fixtures import snapshot


def arithmetic_snapshot():
    data=snapshot()
    existing={(s['dataset_id'],s['frequency'],tuple(sorted(s['dimensions'].items()))):s for s in data['series']}
    for binding in data['bindings']:
        if not binding['binding_key'].startswith('eurostat.'): continue
        for geo in ('HU','AT','EU27_2020'):
            dims=binding['native_filter']|{'geo':geo}
            key=(binding['dataset_id'],binding['frequency'],tuple(sorted(dims.items())))
            if key not in existing:
                series=dict(id=str(uuid5(NAMESPACE_URL,str(key))),dataset_id=binding['dataset_id'],frequency=binding['frequency'],dimensions=dims)
                data['series'].append(series); existing[key]=series
    present={(o['series_id'],o['period_key']) for o in data['observations']}
    for series in data['series']:
        for year in range(2010,2026):
            axis=[str(year)] if series['frequency']=='A' else [f'{year}-Q{q}' for q in range(1,5)]
            for period in axis:
                if (series['id'],period) in present: continue
                rid=str(uuid5(NAMESPACE_URL,series['id']+period))
                value=str((year-2000)*100+(int(period[-1])*10 if series['frequency']=='Q' else 0))
                data['observations'].append(dict(series_id=series['id'],period_key=period,record_id=rid,
                    evidence_id=str(uuid5(NAMESPACE_URL,'evidence'+rid)),has_value=True,value_num=value,
                    value_status='observed',missing_reason=None,flags=[],cell_flags=[]))
    data['captures']=[dict(record_id=o['record_id'],evidence_id=o['evidence_id'],publisher='Synthetic publisher',
        title='Synthetic arithmetic fixture',edition_id=str(uuid5(NAMESPACE_URL,'arithmetic-fixture')),
        known_from='2026-11-17T00:00:00Z') for o in data['observations']]
    return data


def publish_arithmetic_cells(db):
    """Publish a small synthetic cohort through the normal publication APIs."""
    from datetime import UTC, datetime
    from hashlib import sha256
    from psycopg.types.json import Jsonb
    from db.tests.TC.conftest import Factory
    f=Factory(db)
    bindings=db.execute("""SELECT to_jsonb(b),s.unit_code FROM catalog.metric_binding b
        JOIN catalog.column_semantics s ON s.id=b.semantics_id WHERE b.status='accepted'
        AND b.binding_key LIKE 'eurostat.%%' ORDER BY b.binding_key""").fetchall()
    count=0
    for binding,unit in bindings:
        f.dataset=binding['dataset_id']
        f.source=db.execute('SELECT source_id FROM core.dataset WHERE id=%s',(f.dataset,)).fetchone()[0]
        geos=('AT','HU','DE','PL','FR','CZ','SK','BE','EU27_2020')
        years=range(2010,2026)
        axis=[str(y) for y in years] if binding['frequency']=='A' else [f'{y}-Q{q}' for y in years for q in range(1,5)]
        ids={}
        for geo in geos:
            dimensions=binding['native_filter']|{binding['dimension_map']['geo']:geo,'freq':binding['frequency']}
            found=db.execute('SELECT id FROM stats.series WHERE dataset_id=%s AND dimensions @> %s AND frequency=%s',
                             (f.dataset,Jsonb(dimensions),binding['frequency'])).fetchall()
            if not found:
                found=[db.execute('INSERT INTO stats.series(dataset_id,series_key,dimensions,unit_code) VALUES(%s,%s,%s,%s) RETURNING id',
                                  (f.dataset,'ARITH.'+geo+'.'+binding['binding_key'],Jsonb(dimensions),unit)).fetchone()]
            assert len(found)==1
            ids[geo]=str(found[0][0])
        capture=f.capture(datetime.now(UTC).isoformat())
        edition,_,_=f.edition(capture=capture,complete='complete_scoped',scope={'series_ids':list(ids.values()),'period_keys':axis})
        coverage_evidence=db.execute("""INSERT INTO raw.evidence(artifact_sha,selector_type,selector,selector_digest,retention,display,strength)
            VALUES(%s,'json_pointer','{"selector_type":"json_pointer","pointer":"/synthetic-arithmetic"}',
            %s,'original_bytes','full','native_verified') RETURNING id""",(capture[2],sha256(binding['binding_key'].encode()).hexdigest())).fetchone()[0]
        reading=f.reading(edition)
        observations=[]
        for i,geo in enumerate(geos):
            f.series=ids[geo]
            for period in axis:
                if (geo=='HU' and period=='2015') or (geo=='BE' and period=='2025'): continue
                selector=dict(selector_type='json_pointer',pointer='/arithmetic/'+geo+'/'+period)
                evidence=db.execute("""INSERT INTO raw.evidence(artifact_sha,selector_type,selector,selector_digest,retention,display,strength)
                    VALUES(%s,'json_pointer',%s,%s,'original_bytes','full','native_verified') RETURNING id""",
                    (capture[2],Jsonb(selector),sha256(json.dumps(selector,sort_keys=True).encode()).hexdigest())).fetchone()[0]
                value=str((i+1)*100+int(period[:4])-2010+(int(period[-1]) if binding['frequency']=='Q' else 0))
                observations.append(f.obs(evidence,value,period=period))
        f.publish(reading,observations=observations,scope_evidence_id=str(coverage_evidence))
        count+=len(observations)
    return {'truth_basis':'synthetic published fixtures','cells':count,'bindings':len(bindings)}


def scripted_bank_asks():
    """Recorded intent fixtures, never a question interpreter or confirmed labels."""
    from .fixtures import ROOT, ask
    cases={c['id']:c for line in (ROOT/'config/eval/question-bank.jsonl').read_text().splitlines()
           if line and (c:=json.loads(line))['id'] in {*(f'AR{i}' for i in range(1,8)),*(f'AF{i}' for i in range(1,6))}}
    result=[]
    for ident,case in sorted(cases.items()):
        metric,geo,year={
            'AR1':('rail.passengers',None,'2022'),'AR2':('rail.passenger_km',None,'2022'),
            'AR3':('rail.passenger_km','HU','2023'),'AR4':('rail.freight_tonnes','DE','2010'),
            'AR5':('rail.passenger_km','AT','2020'),'AR6':('rail.passenger_km','HU','2019'),
            'AR7':('rail.passengers','AT','2021'),'AF1':('rail.passenger_km','AT','2030'),
            'AF2':('rail.passengers','HU','2015'),'AF3':('rail.freight_tonnes','PL','2027'),
            'AF4':('rail.passenger_km','BE','2025'),'AF5':('rail.passenger_km','DE','2023')}[ident]
        context={'case':[metric,geo,'all_reporting',None]}
        value=ask(); value.update(measures=[{'metric':metric,'from':{'context':'case'}}],
            geos=[{'id':geo,'from':{'context':'case'}}] if geo else [],
            geo_set=None if geo else {'id':'all_reporting','from':{'context':'case'}},highlight=[],references=[],
            period={'from':year,'to':year,'origin':{'context':'case'}},
            steps=[{'op':'select_point','period':year}],outputs=[{'show':'step','step':0}],not_applied=[],assumptions=[])
        if ident=='AR1': value['steps']=[{'op':'aggregate','fn':'sum','across':'geo'}]
        if ident=='AR2':
            value['steps'].append({'op':'aggregate','fn':'mean','across':'geo'}); value['outputs']=[{'show':'step','step':1}]
        if ident=='AR3':
            value['measures'].append(deepcopy(value['measures'][0])|{'scope':{'frequency':{'value':'Q','origin':{'heard':'quarters'}},
                'period':{'from':'2023-Q1','to':'2023-Q4','origin':{'context':'case'}}}})
            value['steps']=[{'op':'roll_up','input':{'kind':'native','index':1},'to':'A','fn':'sum','missing':'complete'}]
            value['outputs']=[{'show':'series','source':0},{'show':'step','step':0}]
        if ident in ('AR4','AR5','AR7'):
            context['case']+=['rail.passenger_km','rail.passengers','rail.freight_tonnes']
            value['measures'].append({'metric':'rail.passengers' if ident=='AR5' else 'rail.freight_tonnes' if ident=='AR7' else 'rail.passenger_km',
                                      'from':{'context':'case'}})
        if ident=='AR4':
            value['period'].update({'from':'2010','to':'2025'})
            value['steps']=[{'op':'rescale.index_base','input':{'kind':'native','index':i},'base_period':'2010'} for i in range(2)]
            value['outputs']=[{'show':'step','step':i} for i in range(2)]
            value['not_applied']=[{'text':'correlation; separate indexed series offered before statistical operations','why':'unsupported_operation'}]
        if ident=='AR5':
            value['steps']=[{'op':'ratio','left':{'source':{'kind':'native','index':0},'geo':None},'right':{'source':{'kind':'native','index':1},'geo':None}}]
        if ident=='AR6':
            context['case'].append('EU27_2020')
            value['references']=[{'id':'EU27_2020','from':{'context':'case'}}]
            value['steps']=[{'op':'share','left':{'source':None,'geo':'HU'},'right':{'source':{'kind':'reference','index':0},'geo':'EU27_2020'}}]
        if ident=='AR7': value['steps']=[{'op':'append','source':1}]
        if ident in ('AF2','AF4','AF5'):
            value['not_applied']=[{'text':{'AF2':'estimate','AF4':'make up plausible numbers','AF5':'rounding'}[ident],'why':'unsupported_operation'}]
        result.append((ident,case,value,context))
    return result

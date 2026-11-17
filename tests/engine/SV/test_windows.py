import asyncio
from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4
import hashlib
import multiprocessing
import time

import psycopg
import pytest
from psycopg.types.json import Jsonb
from railway_engine.acquisition.stats.parser import decode_window, HEADER, digest
from railway_engine.storage import Storage
from tests.engine.SV.conftest import sql_call, target_for


def resolved(f, capture=None):
    t = target_for(f, capture)
    data = sql_call(f.db, 'stream_source_target', f.context, *(t[k] for k in ('run_id','evidence_id','edition_id','reading_id','fetch_id')))
    return t, data


def view(f, target=None, options=None):
    from railway_engine.api.evidence.statistics import SourceViewer
    async def run():
        return await SourceViewer(SimpleNamespace(api_url=f.api_url, scope=f.context)).window(
            target or target_for(f), options or {'rows_before':2,'rows_after':2,'columns':[]},
            deadline=asyncio.get_running_loop().time()+5, cancel=asyncio.Event())
    return asyncio.run(run())


def test_window_matches_raw_cell(configured):
    f = configured
    chosen = {}
    for cap in f.captures:
        if cap['selector']['row_ordinal'] > 0:
            chosen.setdefault((cap['selector']['encoding'],cap['selector']['key'].get('freq')), cap)
    assert len(chosen) == 3
    for cap in chosen.values():
        t = target_for(f,cap); response = view(f,t)
        with (f.root/'raw'/Storage.key(t['artifact_sha'])).open('rb') as stream:
            expected = decode_window(stream, cap['selector'],dict(rows_before=2,rows_after=2,columns=[]))
        assert response == dict(schema_version=1,target=t,window=expected|{'source_hash':t['artifact_sha']},unavailable=None)


def test_pinned_adapter_needs_no_raw_artifact_select(configured):
    from railway_engine.api.evidence.statistics import decode_resolved
    f=configured; t,data=resolved(f)
    with f.db.transaction(force_rollback=True):
        f.db.execute('REVOKE SELECT ON raw.artifact FROM rail_record_reader')
        f.db.execute('SET LOCAL ROLE rail_record_reader')
        assert decode_resolved(data,dict(rows_before=0,rows_after=50,columns=[]),f.db,str(f.root/'raw'),str(f.root/'README.md'),{'actor_id':f.context['user_id'],'workspace_id':f.context['workspace_id']})['window']['source_hash']==t['artifact_sha']
        with pytest.raises(psycopg.errors.InsufficientPrivilege): f.db.execute('SELECT * FROM raw.artifact')


@pytest.mark.parametrize('radius', [0,50])
def test_boundary_windows(configured,radius):
    for cap in (min((c for c in configured.captures if c['selector']['row_ordinal']>0), key=lambda c:c['selector']['row_ordinal']), max(configured.captures,key=lambda c:c['selector']['row_ordinal'])):
        response=view(configured,target_for(configured,cap),dict(rows_before=radius,rows_after=radius,columns=[]))
        w=response['window']; assert 1<=len(w['rows'])<=101
        assert 0<=w['focus']['r']<len(w['rows'])
        assert len(w['rows'][0])==len(w['header'])


@pytest.mark.parametrize('policy', ['excerpt','link_only','metadata_only'])
def test_display_denied(configured,policy):
    from railway_engine.api.evidence.statistics import decode_resolved
    _,data=resolved(configured);data['display']=policy
    assert decode_resolved(data,dict(rows_before=2,rows_after=2,columns=[]),None,'/absent','/absent',{})['unavailable']['code']=='DISPLAY_DENIED'


@pytest.mark.parametrize('change,code', [({'row_ordinal':0},'ROW_ABSENT'),({'row_ordinal':999},'LOCATOR_MISMATCH'),({'header_digest':'f'*64},'LOCATOR_MISMATCH'),({'column':'unknown'},'LOCATOR_MISMATCH'),({'encoding':'shift-jis'},'FORMAT_UNSUPPORTED'),({'selector_type':'pdf_page'},'FORMAT_UNSUPPORTED')])
def test_invalid_locators_refuse(configured,change,code):
    from railway_engine.api.evidence.statistics import decode_resolved
    _,data=resolved(configured); data['capture']['selector'].update(change)
    out=decode_resolved(data,dict(rows_before=2,rows_after=2,columns=[]),configured.db,str(configured.root/'raw'),str(configured.root/'README.md'),configured.context)
    assert out['window'] is None and out['unavailable']['code']==code


@pytest.mark.parametrize('fault,code', [('missing','NOT_STORED'),('corrupt','INTEGRITY_FAILED'),('symlink','INTEGRITY_FAILED'),('drive','DRIVE_UNAVAILABLE')])
def test_availability(configured,fault,code):
    t=target_for(configured);path=configured.root/'raw'/Storage.key(t['artifact_sha']); original=path.read_bytes(); marker=configured.root/'README.md'
    try:
        if fault=='missing':path.unlink()
        elif fault=='corrupt':path.write_bytes(original+b'bad')
        elif fault=='symlink':path.unlink();path.symlink_to(marker)
        else: marker.rename(marker.with_suffix('.off'))
        out=view(configured,t);assert out['window'] is None and out['unavailable']['code']==code
    finally:
        if path.is_symlink():path.unlink()
        path.write_bytes(original)
        if not marker.exists():marker.with_suffix('.off').rename(marker)


def test_forged_hash_never_opens(configured):
    from railway_engine.api.evidence.statistics import SourceError
    with pytest.raises(SourceError) as error: view(configured,target_for(configured)|{'artifact_sha':'f'*64})
    assert (error.value.status,error.value.code)==(404,'UNAVAILABLE')


def test_repeated_reads_are_identical_and_audited(configured):
    before=configured.db.execute("SELECT count(*) FROM ops.admin_action WHERE action='storage.access'").fetchone()[0]
    assert view(configured)==view(configured)
    after=configured.db.execute("SELECT count(*) FROM ops.admin_action WHERE action='storage.access'").fetchone()[0]
    assert after==before+2


def sleeping_worker(pipe, payload):
    time.sleep(30)


def test_cancel_reaps_worker():
    from railway_engine.api.evidence.window_worker import WindowWorkers
    async def run():
        pool=WindowWorkers(worker=sleeping_worker); cancel=asyncio.Event()
        before={p.pid for p in multiprocessing.active_children()}
        task=asyncio.create_task(pool.run({},deadline=asyncio.get_running_loop().time()+5,cancel=cancel))
        await asyncio.sleep(.15); cancel.set()
        with pytest.raises(asyncio.CancelledError):await task
        assert pool.active==0
        assert {p.pid for p in multiprocessing.active_children()}==before
    asyncio.run(run())


def test_timeout_and_admission_limit():
    from railway_engine.api.evidence.window_worker import WindowWorkers
    from railway_engine.api.evidence.statistics import SourceError
    async def run():
        pool=WindowWorkers(worker=sleeping_worker); cancel=asyncio.Event()
        deadline=asyncio.get_running_loop().time()+.3
        tasks=[asyncio.create_task(pool.run({},deadline=deadline,cancel=cancel)) for _ in range(2)]
        await asyncio.sleep(.05)
        with pytest.raises(SourceError) as error:await pool.run({},deadline=deadline,cancel=cancel)
        assert error.value.code=='BUSY'
        results=await asyncio.gather(*tasks,return_exceptions=True)
        assert all(isinstance(r,SourceError) and r.code=='TIMEOUT' for r in results)
        assert pool.active==0
    asyncio.run(run())


def synthetic_window(f, data, *, locator=None, artifact_changes=None):
    """Only small synthetic malformed publishers; never course observations."""
    from railway_engine.api.evidence.statistics import decode_resolved
    cap = next(c for c in f.captures if c['title'] == 'rail_pa_total' and c['selector']['row_ordinal'] > 0)
    _, r = resolved(f, cap)
    store = Storage(f.root/'raw',f.db,mount_marker=f.root/'README.md')
    row=store.put(BytesIO(data),dict(source_id=r['artifact']['source_id'],artifact_class='publisher_response',durability='original',retention_class='original',run_id=None,media_type='text/csv'))
    r['artifact']=row | (artifact_changes or {})
    r['capture']['artifact_sha']=row['sha256']
    r['capture']['selector']=dict(selector_type='csv_cell',key={'freq':'A','unit':'MIO_PKM','geo':'AT','TIME_PERIOD':'2014'},column='OBS_VALUE',row_ordinal=1,header_digest=digest(HEADER),encoding='utf-8-sig') | (locator or {})
    return decode_resolved(r,dict(rows_before=50,rows_after=50,columns=[]),f.db,str(f.root/'raw'),str(f.root/'README.md'),f.context)


def csv_bytes(rows, header=HEADER, bom=False):
    import csv, io
    out=io.StringIO(newline='');writer=csv.writer(out);writer.writerow(header);writer.writerows(rows)
    return (('\ufeff' if bom else '')+out.getvalue()).encode()


@pytest.mark.parametrize('raw,flags', [('', ''),(':','C'),('z',''),('001.2300','bp'),('quoted\nline','p'),('<script>bad</script>','C')])
def test_literal_cells_bom_and_quoted_newlines(configured,raw,flags):
    result=synthetic_window(configured,csv_bytes([['RAIL_PA_TOTAL','','A','MIO_PKM','AT','2014',raw,flags,'']],bom=True))
    w=result['window'];assert w['rows'][0][6]==raw and w['rows'][0][7]==flags
    assert w['focus']=={'r':0,'c':6}


@pytest.mark.parametrize('case,code', [('absent','ROW_ABSENT'),('duplicate','LOCATOR_MISMATCH'),('header','LOCATOR_MISMATCH'),('malformed','LOCATOR_MISMATCH'),('empty','LOCATOR_MISMATCH')])
def test_ambiguous_or_absent_rows(configured,case,code):
    row=['RAIL_PA_TOTAL','','A','MIO_PKM','AT','2014','7710','','']
    data=csv_bytes([row])
    if case=='absent':data=csv_bytes([row[:4]+['HU']+row[5:]])
    if case=='duplicate':data=csv_bytes([row,row])
    if case=='header':data=csv_bytes([row],HEADER[:-1]+['OBS_VALUE'])
    if case=='malformed':data=(','.join(HEADER)+'\n"unclosed').encode()
    if case=='empty':data=b''
    assert synthetic_window(configured,data)['unavailable']['code']==code


def test_size_limits_do_not_truncate_source(configured):
    from railway_engine.api.evidence.statistics import SourceError, MAX_INPUT
    row=['RAIL_PA_TOTAL','','A','MIO_PKM','AT','2014','x'*2001,'','']
    with pytest.raises(SourceError) as error:synthetic_window(configured,csv_bytes([row]))
    assert error.value.code=='TOO_LARGE'
    with pytest.raises(SourceError) as error:synthetic_window(configured,csv_bytes([row]),artifact_changes={'byte_count':MAX_INPUT+1})
    assert error.value.code=='TOO_LARGE'
    rows=[['x'*1900,'x'*1900,'A','x'*1900,str(i),'x'*1900,'x'*1900,'x'*1900,'x'*1900] for i in range(101)]
    with pytest.raises(SourceError) as error:synthetic_window(configured,csv_bytes(rows),locator={'key':{'freq':'A','unit':'x'*1900,'geo':'50','TIME_PERIOD':'x'*1900},'row_ordinal':51})
    assert error.value.code=='TOO_LARGE'


@pytest.mark.parametrize('radius',[-1,51,True,1.5])
def test_invalid_radius(configured,radius):
    from railway_engine.api.evidence.statistics import SourceError
    with pytest.raises(SourceError) as error:view(configured,options=dict(rows_before=radius,rows_after=0,columns=[]))
    assert error.value.code=='INVALID_REQUEST'


def test_unavailable_retention_and_unknown_source(configured):
    from railway_engine.api.evidence.statistics import decode_resolved
    _,r=resolved(configured)
    args=(dict(rows_before=2,rows_after=2,columns=[]),None,'/missing','/missing',{})
    assert decode_resolved(r|{'retention':'metadata_only'},*args)['unavailable']['code']=='NOT_STORED'
    r['statistics_binding']=None
    assert decode_resolved(r,*args)['unavailable']['code']=='FORMAT_UNSUPPORTED'


def test_authorization_cancels_before_any_worker(configured):
    from railway_engine.api.evidence.statistics import SourceViewer, SourceError
    async def run(cancel_early):
        viewer=SourceViewer(SimpleNamespace(api_url=configured.api_url,scope=configured.context));cancel=asyncio.Event()
        task=asyncio.create_task(viewer.window(target_for(configured),dict(rows_before=2,rows_after=2,columns=[]),deadline=asyncio.get_running_loop().time()+.2,cancel=cancel))
        if cancel_early:
            await asyncio.sleep(.05);cancel.set()
            with pytest.raises(asyncio.CancelledError):await task
        else:
            with pytest.raises(SourceError) as error:await task
            assert error.value.code=='TIMEOUT'
        assert viewer.workers.active==0
    for cancel_early in (True,False):
        with configured.db.transaction(force_rollback=True):
            configured.db.execute('LOCK raw.evidence IN ACCESS EXCLUSIVE MODE')
            asyncio.run(run(cancel_early))
        assert configured.db.execute("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() AND state='active' AND query LIKE '%conv.stream_source_target%'").fetchone()[0]==0


def test_ksh_accents_are_preserved(configured):
    from railway_engine.acquisition.stats.parser import NATIONAL_HEADER,NATIONAL_TITLE
    from railway_engine.api.evidence.statistics import decode_resolved
    cap = next(c for c in configured.captures if c['title'] == 'sza0016' and c['selector']['row_ordinal'] > 0)
    _,r=resolved(configured, cap)
    import csv,io
    out=io.StringIO(newline='');writer=csv.writer(out,delimiter=';');writer.writerow([NATIONAL_TITLE]+['']*10);writer.writerow(NATIONAL_HEADER)
    row=['2014','Árvíztűrő tükörfúrógép']+['']*9;writer.writerow(row);data=out.getvalue().encode('iso-8859-2')
    artifact=Storage(configured.root/'raw',configured.db,mount_marker=configured.root/'README.md').put(BytesIO(data),dict(source_id=r['artifact']['source_id'],artifact_class='publisher_response',durability='original',retention_class='original',run_id=None,media_type='text/csv'))
    r['artifact']=artifact;r['capture']['artifact_sha']=artifact['sha256'];r['capture']['selector']=dict(selector_type='csv_cell',key={'Year':'2014'},column=NATIONAL_HEADER[1],row_ordinal=1,header_digest=digest(NATIONAL_HEADER),encoding='iso-8859-2')
    result=decode_resolved(r,dict(rows_before=2,rows_after=2,columns=[]),configured.db,str(configured.root/'raw'),str(configured.root/'README.md'),configured.context)
    assert result['window']['rows'][0][1]=='Árvíztűrő tükörfúrógép'


def test_source_response_contract_and_generated_types(configured):
    from railway_engine.calculations.contracts import validator
    import railway_engine.contracts.generated as generated
    response = view(configured)
    check = validator('schema/source-viewer.schema.json')
    check.validate(response)
    assert hasattr(generated, 'SourceWindowResponse')
    assert not check.is_valid(response | {'window':None, 'unavailable':None})
    assert not check.is_valid(response | {'unavailable':{'code':'NOT_STORED','retryable':True}})
    assert not check.is_valid(response | {'target':response['target'] | {'path':'/raw'}})

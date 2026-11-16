from copy import deepcopy
import pytest


def test_public_body_and_news_preserve_exact_quote(target,resolved):
    from railway_engine.api.evidence.documents import inspection
    result=inspection(target,resolved)
    assert result['target']==target and result['resolution']['quote_exact']==resolved['window']['text']
    assert result['resolution']['viewer_payload']['locator']['page']==3
    resolved['resolution']['viewer_payload']=dict(kind='news',text=resolved['window']['text'],xpath='/p',publisher_url=resolved['resolution']['publisher_url'])
    resolved['resolution']['display']='excerpt'
    assert inspection(target,resolved)['resolution']['viewer_payload']['kind']=='news'


@pytest.mark.parametrize('case',['generated','link_only','foreign','span'])
def test_inspection_refuses_policy_or_identity_mismatch(target,resolved,case):
    from railway_engine.api.evidence.documents import inspection
    from railway_engine.api.evidence.statistics import SourceError
    if case=='generated': resolved['resolution']['strength']='generated'
    elif case=='link_only': resolved['resolution']['display']='link_only'
    elif case=='foreign': target['evidence_id']='00000000-0000-4000-8000-000000000001'
    else: target['end']+=1
    with pytest.raises(SourceError): inspection(target,resolved)


def test_saved_quote_stays_when_image_unavailable(target,resolved):
    from railway_engine.api.evidence.documents import inspection
    resolved['resolution']['viewer_payload']['image_sha_view']=None
    out=inspection(target,resolved)
    assert out['resolution']['quote_exact']==resolved['window']['text']
    assert out['resolution']['publisher_url'].startswith('https://')


def test_image_scope_and_narrow_audit(target,resolved,image_fixture):
    from railway_engine.api.evidence.document_storage import DocumentStorage, read_page
    class DB:
        def __init__(self): self.calls=[]
        def execute(self,query,args=()): self.calls.append((query,args));return self
        def transaction(self):
            from contextlib import nullcontext
            return nullcontext()
    db=DB()
    storage=DocumentStorage(image_fixture.raw,db,resolved['artifacts'],target,{},mount_marker=image_fixture.marker)
    assert read_page(resolved,storage,resolved['resolution']['artifact_sha'],3)==image_fixture.data
    assert any('conv.stream_document_access' in q for q,_ in db.calls)
    assert not any('raw.storage_audit' in q for q,_ in db.calls)
    with pytest.raises(Exception): storage.open('f'*64,dict(actor_context={}))


@pytest.mark.parametrize('case',['hash','page','oversize','missing','corrupt','news','missing_original','corrupt_original'])
def test_image_failure_modes(target,resolved,image_fixture,case):
    from railway_engine.api.evidence.document_storage import DocumentStorage,read_page
    from railway_engine.api.evidence.statistics import SourceError
    from contextlib import nullcontext
    class DB:
        def execute(self,*a): return self
        def transaction(self): return nullcontext()
    storage=DocumentStorage(image_fixture.raw,DB(),resolved['artifacts'],target,{},mount_marker=image_fixture.marker)
    sha=resolved['resolution']['artifact_sha'];page=3
    if case=='hash': sha='f'*64
    elif case=='page': page=4
    elif case=='oversize': resolved['artifacts'][0]['byte_count']=21*1024*1024
    elif case=='missing': image_fixture.path.unlink()
    elif case=='corrupt': image_fixture.path.write_bytes(b'corrupt')
    elif case=='missing_original': image_fixture.original_path.unlink()
    elif case=='corrupt_original': image_fixture.original_path.write_bytes(b'corrupt')
    else: resolved['resolution']['viewer_payload']['kind']='news'
    with pytest.raises(SourceError): read_page(resolved,storage,sha,page)


def slow_image(pipe,payload):
    import time
    time.sleep(30)


def test_image_worker_timeout_releases_process_slot():
    import asyncio
    from railway_engine.api.evidence.document_storage import ImageWorkers
    from railway_engine.api.evidence.statistics import SourceError
    async def exercise():
        workers=ImageWorkers(worker=slow_image)
        with pytest.raises(SourceError,match='TIMEOUT'):
            await workers.run({},deadline=asyncio.get_running_loop().time()+.1,cancel=asyncio.Event())
        assert workers.active==0
    asyncio.run(exercise())

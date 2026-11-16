"""Narrow registered-file access and killable page reads; never regenerates bytes."""
import asyncio
import multiprocessing

import psycopg
from psycopg.types.json import Jsonb
from railway_engine.storage import Storage
from railway_engine.storage.store import ArtifactUnavailable,IntegrityError,MountUnavailable
from railway_engine.documents.images.render import PageImages,DisplayNotAllowed
from .documents import MAX_IMAGE
from .statistics import SourceError


class DocumentStorage(Storage):
    def __init__(self,root,connection,artifacts,target,actor,*,mount_marker):
        self.artifacts={a['sha256']:a for a in artifacts};self.target=target;self.actor=actor
        super().__init__(root,connection,mount_marker=mount_marker)

    def _row(self,sha):
        if sha not in self.artifacts: raise IntegrityError('Artifact outside the cited target')
        row=self.artifacts[sha]
        if row['storage_key']!=self.key(sha): raise IntegrityError('Artifact key differs')
        return row

    def _audit(self,sha,action,actor,params,result,reason=None):
        if action!='storage.access': raise IntegrityError('Only cited document access is authorized')
        self.db.execute('SELECT conv.stream_document_access(%s,%s,%s)',(Jsonb(self.actor),Jsonb(self.target),sha))


def read_page(resolved,storage,sha,page):
    resolution=resolved['resolution'];view=resolution['viewer_payload']
    if (sha!=resolution['artifact_sha'] or view['kind']!='document' or view['locator']['page']!=page
        or resolution['strength']=='generated' or resolution['display']!='full'
        or resolution['retention']!='original_bytes'):
        raise SourceError('UNAVAILABLE',404)
    image_sha=view.get('image_sha_view')
    if not image_sha: raise SourceError('NOT_STORED',404)
    try:
        row=storage._row(image_sha)
        if row['byte_count']>MAX_IMAGE: raise SourceError('TOO_LARGE',413)
        if row['media_type']!='image/png': raise SourceError('UNAVAILABLE',404)
        # An image is inspection of retained original bytes, not a substitute
        # for an original that has disappeared or failed its integrity check.
        with storage.open(sha,dict(actor_context=storage.actor,purpose='cited_document',evidence_id=storage.target['evidence_id'])):
            pass
        data=PageImages(storage,actor_context=storage.actor,run_id=None).page_image(
            dict(pages=[dict(page_no=page,image_sha_view=image_sha)]),page,'view',
            display=resolution['display'],retention=resolution['retention'],evidence_id=storage.target['evidence_id'])
        if len(data)>MAX_IMAGE: raise SourceError('TOO_LARGE',413)
        return data
    except ArtifactUnavailable: raise SourceError('NOT_STORED',404) from None
    except MountUnavailable: raise SourceError('DRIVE_UNAVAILABLE',503) from None
    except IntegrityError: raise SourceError('INTEGRITY_FAILED',409) from None
    except (OSError,ValueError,DisplayNotAllowed): raise SourceError('UNAVAILABLE',404) from None


def image_worker(pipe,payload):
    try:
        with psycopg.connect(payload['url'],autocommit=True,connect_timeout=3) as db:
            db.execute('SET statement_timeout=4000');db.execute('SET lock_timeout=4000')
            storage=DocumentStorage(payload['root'],db,payload['resolved']['artifacts'],payload['target'],payload['actor'],mount_marker=payload['marker'])
            data=read_page(payload['resolved'],storage,payload['sha'],payload['page'])
        pipe.send(('ok',data))
    except SourceError as exc: pipe.send(('error',exc.code,exc.status))
    except Exception: pipe.send(('error','STORAGE_UNAVAILABLE',503))
    finally: pipe.close()


class ImageWorkers:
    def __init__(self,worker=image_worker): self.worker=worker;self.active=0

    async def run(self,payload,*,deadline,cancel):
        if self.active>=2: raise SourceError('BUSY',429)
        if cancel.is_set(): raise asyncio.CancelledError()
        if asyncio.get_running_loop().time()>=deadline: raise SourceError('TIMEOUT',504)
        self.active+=1;ctx=multiprocessing.get_context('spawn');read,write=ctx.Pipe(duplex=False)
        process=ctx.Process(target=self.worker,args=(write,payload),daemon=True);started=False;receive=stopped=None
        try:
            process.start();started=True;write.close()
            receive=asyncio.create_task(asyncio.to_thread(read.recv));stopped=asyncio.create_task(cancel.wait())
            done,_=await asyncio.wait((receive,stopped),timeout=max(0,deadline-asyncio.get_running_loop().time()),return_when=asyncio.FIRST_COMPLETED)
            if cancel.is_set(): raise asyncio.CancelledError()
            if receive not in done: raise SourceError('TIMEOUT',504)
            packet=receive.result()
            if packet[0]=='error': raise SourceError(packet[1],packet[2])
            if not isinstance(packet[1],bytes) or len(packet[1])>MAX_IMAGE: raise SourceError('TOO_LARGE',413)
            return packet[1]
        except (EOFError,OSError,ValueError): raise SourceError('STORAGE_UNAVAILABLE',503) from None
        finally:
            if started:
                if process.is_alive(): process.terminate()
                await asyncio.to_thread(process.join,.2)
                if process.is_alive(): process.kill();await asyncio.to_thread(process.join,.2)
                process.close()
            write.close()
            if receive is not None: await asyncio.gather(receive,return_exceptions=True)
            if stopped is not None: stopped.cancel();await asyncio.gather(stopped,return_exceptions=True)
            read.close();self.active-=1

"""Two admitted, killable decoders. No file contents survive a request."""
import asyncio
import json
import multiprocessing

import psycopg


def decode_worker(pipe, payload):
    from .statistics import decode_resolved, SourceError, MAX_OUTPUT
    try:
        with psycopg.connect(payload['url'],autocommit=True,connect_timeout=3) as db:
            db.execute("SET statement_timeout=4000")
            db.execute("SET lock_timeout=4000")
            result = decode_resolved(payload['resolved'],payload['options'],db,payload['root'],payload['marker'],payload['actor'])
        packet = {'result':result}
        if len(json.dumps(packet,ensure_ascii=False).encode()) > MAX_OUTPUT:
            packet = {'error':'TOO_LARGE','status':413}
    except SourceError as exc:
        packet = {'error':exc.code,'status':exc.status}
    except Exception:
        packet = {'error':'STORAGE_UNAVAILABLE','status':503}
    try:
        pipe.send_bytes(json.dumps(packet,ensure_ascii=False).encode())
    finally:
        pipe.close()


class WindowWorkers:
    def __init__(self, *, worker=decode_worker):
        self.worker = worker
        self.active = 0

    async def run(self, payload, *, deadline, cancel):
        from .statistics import SourceError, MAX_OUTPUT
        if self.active >= 2: raise SourceError('BUSY',429)
        if cancel.is_set(): raise asyncio.CancelledError()
        if asyncio.get_running_loop().time() >= deadline: raise SourceError('TIMEOUT',504)
        self.active += 1
        ctx = multiprocessing.get_context('spawn')
        read, write = ctx.Pipe(duplex=False)
        process = ctx.Process(target=self.worker,args=(write,payload),daemon=True)
        receive = stopped = None
        started = False
        try:
            process.start(); started = True; write.close()
            # A bounded pipe read runs off-loop; terminating the sole writer on
            # cancellation closes it and releases the reader before returning.
            receive = asyncio.create_task(asyncio.to_thread(read.recv_bytes,MAX_OUTPUT))
            stopped = asyncio.create_task(cancel.wait())
            done, _ = await asyncio.wait([receive,stopped],timeout=max(0,deadline-asyncio.get_running_loop().time()),return_when=asyncio.FIRST_COMPLETED)
            if cancel.is_set(): raise asyncio.CancelledError()
            if receive not in done: raise SourceError('TIMEOUT',504)
            packet = json.loads(receive.result())
            if 'error' in packet: raise SourceError(packet['error'],packet['status'])
            return packet['result']
        except (EOFError,OSError,ValueError):
            raise SourceError('STORAGE_UNAVAILABLE',503) from None
        finally:
            if started:
                if process.is_alive(): process.terminate()
                await asyncio.to_thread(process.join,1)
                if process.is_alive(): process.kill(); await asyncio.to_thread(process.join)
                process.close()
            write.close()
            if receive is not None: await asyncio.gather(receive,return_exceptions=True)
            if stopped is not None:
                stopped.cancel(); await asyncio.gather(stopped,return_exceptions=True)
            read.close(); self.active -= 1

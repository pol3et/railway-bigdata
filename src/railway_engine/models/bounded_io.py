"""Disposable spawned I/O sessions; no database handles cross the boundary.

Only this session's private sockets are discarded on termination. A separate
parent-liveness channel kills the worker even while its main thread is in fsync
or libpq. Configuration travels inside IPC, never in argv or diagnostics.
"""
from contextlib import ExitStack
import json
import multiprocessing
import os
import select
import socket
import struct
import threading
import time

MAX_ENVELOPE = 8 * 1024 * 1024
REAP_RESERVE = .25


def envelope(value):
    data = json.dumps(value, separators=(',', ':'), ensure_ascii=False).encode()
    if len(data) > MAX_ENVELOPE:
        raise ValueError('I/O envelope too large')
    return struct.pack('!I', len(data)) + data


def watch_parent(channel):
    def watch():
        try:
            while channel.recv(1):
                pass
        finally:
            os._exit(0)
    threading.Thread(target=watch, daemon=True).start()


def connection_config(db, *, deadline=None, cancel=None):
    """Copy settings and effective role without an unbounded parent-side query."""
    from .ledger import remaining
    from psycopg.pq import ExecStatus
    deadline=time.monotonic()+45 if deadline is None else deadline
    remaining(deadline,cancel)
    settings=db.info.get_parameters()
    # get_parameters() deliberately omits the host-supplied password. Copy it
    # only in memory into private IPC; never resolve a password file.
    if db.info.password:
        settings['password']=db.info.password
    settings['passfile']='/nonexistent/railway-no-password-file'
    while not db.lock.acquire(timeout=.01):
        remaining(deadline,cancel)
    try:
        pg=db.pgconn
        pg.send_query(b'SELECT current_user')
        while pg.flush():
            remaining(deadline,cancel)
            select.select([], [pg.socket], [], .01)
        role=None
        while True:
            remaining(deadline,cancel)
            pg.consume_input()
            if pg.is_busy():
                select.select([pg.socket], [], [], .01)
                continue
            result=pg.get_result()
            if result is None:
                break
            if result.status != ExecStatus.TUPLES_OK:
                raise RuntimeError('Cannot obtain effective database role')
            role=result.get_value(0,0).decode()
        if role is None:
            raise RuntimeError('Cannot obtain effective database role')
        return {'connection':settings,'role':role}
    except BaseException:
        # An interrupted protocol exchange cannot be safely reused.
        db.close()
        raise
    finally:
        db.lock.release()


def connect(config, deadline):
    import psycopg
    from psycopg import sql
    from .ledger import remaining
    config = config if isinstance(config, dict) and 'connection' in config else {'connection': config}
    from psycopg.conninfo import conninfo_to_dict
    settings = config['connection']
    settings = dict(settings) if isinstance(settings,dict) else conninfo_to_dict(settings)
    ms = max(1, int(min(3, remaining(deadline)) * 1000))
    kw = dict(autocommit=True, connect_timeout=3,
              options=settings.get('options','')+f' -c statement_timeout={ms} -c lock_timeout={ms}')
    db = psycopg.connect(**(settings | kw)) if isinstance(settings, dict) else psycopg.connect(settings, **kw)
    try:
        if config.get('role'):
            db.execute(sql.SQL('SET ROLE {}').format(sql.Identifier(config['role'])))
        return db
    except BaseException:
        db.close()
        raise


def _receive(channel):
    def exact(n):
        chunks = bytearray()
        while len(chunks) < n:
            data = channel.recv(n-len(chunks))
            if not data:
                raise EOFError()
            chunks.extend(data)
        return chunks
    size = struct.unpack('!I', exact(4))[0]
    if size > MAX_ENVELOPE:
        raise ValueError('I/O envelope too large')
    return json.loads(exact(size))


def _worker(channel, death, deadline):
    watch_parent(death)
    with channel, ExitStack() as stack:
        config = _receive(channel)
        kind, config = config['kind'], config['config']
        if kind == 'lifecycle':
            from railway_engine.api.stream.store import Store
            service = Store(**config)
            # Load recovery machinery before reporting the worker ready.
            from railway_engine.tools.workspace.service import WorkspaceTools
            from railway_engine.widgets.versions import WidgetVersions
            # Schema files can be slow on a mounted source tree. Load them inside
            # the admission deadline, before readiness, rather than on first finish.
            from railway_engine.calculations.contracts import validator
            validator('schema/stream.schema.json')
            validator('schema/stream-client.schema.json')
        elif kind == 'model':
            from .ledger import PostgresLedger
            service = PostgresLedger(config['ledger'], _worker=True) if config.get('ledger') else None
        else:
            return
        channel.sendall(envelope({"ready": True}))
        held = {}
        storage = None
        while True:
            try:
                request = _receive(channel)
            except EOFError:
                return
            operation, payload = request['operation'], request['payload']
            try:
                from .ledger import remaining
                remaining(deadline)
                if kind == 'lifecycle':
                    if operation not in {'admit', 'append', 'heartbeat', 'finish', 'finalize', 'read', 'reconcile'}:
                        raise ValueError('Unknown lifecycle operation')
                    result = getattr(service, operation)(**payload, deadline=deadline)
                elif operation in {'lock_enter', 'capacity_enter'}:
                    if operation == 'lock_enter':
                        manager = service.request_lock(payload['identity'], deadline=deadline)
                    else:
                        from types import SimpleNamespace
                        manager = service.capacity(SimpleNamespace(**payload['profile']), payload['role'],
                                                   payload['interactive_window'], deadline=deadline)
                    held[operation] = stack.enter_context(manager)
                    # ExitStack owns the actual lock managers until session closure.
                    result = None
                elif operation in {'pending', 'reconcile', 'receipt'}:
                    from .completion import execute
                    result = execute(config['ledger'],operation,payload,deadline)
                elif operation in {'reserve', 'finish', 'stage', 'account'}:
                    result = getattr(service, operation)(**payload, deadline=deadline)
                elif operation in {'store', 'read'}:
                    if storage is None:
                        from railway_engine.runtime.loop.host import ModelStorage
                        from railway_engine.storage import Storage
                        settings = config['storage']
                        db = stack.enter_context(connect(settings['connection'], deadline))
                        cls = ModelStorage if settings['model'] else Storage
                        storage = cls(settings['root'], db, mount_marker=settings['marker'])
                    if operation == 'store':
                        from io import BytesIO
                        from .gateway import encoded
                        artifact = storage.put(BytesIO(encoded(payload['value'])), payload['metadata'])
                        result = artifact['sha256'] if isinstance(artifact, dict) else artifact.sha256
                    else:
                        with storage.open(payload['sha'], payload['context']) as source:
                            data = source.read(MAX_ENVELOPE+1)
                            if len(data) > MAX_ENVELOPE:
                                raise ValueError('I/O envelope too large')
                            result = json.loads(data)
                else:
                    raise ValueError('Unknown model operation')
                remaining(deadline)
                reply = {'ok': True, 'result': result}
            except Exception as exc:
                # Driver messages can contain DSNs, SQL values or source text.
                reply = {'ok': False, 'type': type(exc).__name__, 'sqlstate': getattr(exc, 'sqlstate', None)}
            try:
                channel.sendall(envelope(reply))
            except (OSError, ValueError):
                return


class BoundedIO:
    def __init__(self, kind, config, *, deadline, cancel):
        if kind not in {'model', 'lifecycle'}:
            raise ValueError('Unknown I/O kind')
        self.deadline, self.cancel = deadline, cancel
        self.process = None
        self.channel = self.death = None
        self._lock = threading.Lock()
        self._close_lock = threading.Lock()
        self._check()
        initial = envelope({'kind': kind, 'config': config})
        self.channel, child = socket.socketpair()
        self.death, child_death = socket.socketpair()
        self.channel.setblocking(False)
        self.process = multiprocessing.get_context('spawn').Process(
            target=_worker, args=(child, child_death, deadline), name='rail-io-'+kind)
        try:
            self.process.start()
            child.close()
            child_death.close()
            self._send(initial)
            size = struct.unpack("!I", self._read(4))[0]
            if size > MAX_ENVELOPE or json.loads(self._read(size)) != {"ready": True}:
                raise RuntimeError("Invalid worker handshake")
        except BaseException:
            child.close()
            child_death.close()
            self.close()
            raise

    def _check(self):
        if self.cancel is not None and self.cancel.is_set():
            raise TimeoutError('I/O cancelled')
        if time.monotonic() >= self.deadline-REAP_RESERVE:
            raise TimeoutError('I/O deadline expired')

    def _send(self, data):
        view = memoryview(data)
        while view:
            self._check()
            if select.select([], [self.channel], [], .01)[1]:
                view = view[self.channel.send(view):]

    def _read(self, size):
        data = bytearray()
        while len(data) < size:
            self._check()
            if select.select([self.channel], [], [], .01)[0]:
                piece = self.channel.recv(size-len(data))
                if not piece:
                    raise RuntimeError('I/O worker ended; outcome may be unresolved')
                data.extend(piece)
        return data

    def call(self, operation, payload):
        # Heartbeat and producer calls use the same serialized session.
        while not self._lock.acquire(timeout=.01):
            self._check()
        try:
            self._send(envelope({'operation': operation, 'payload': payload}))
            size = struct.unpack('!I', self._read(4))[0]
            if size > MAX_ENVELOPE:
                raise ValueError('I/O envelope too large')
            reply = json.loads(self._read(size))
            if reply['ok']:
                return reply['result']
            if reply.get('sqlstate'):
                import psycopg
                raise psycopg.errors.lookup(reply['sqlstate'])('Bounded database operation refused')
            if reply['type'] == 'ModelUnavailable':
                from .settings import ModelUnavailable
                raise ModelUnavailable('Provider or queue capacity unavailable')
            if reply['type'] == 'TimeoutError':
                raise TimeoutError('I/O deadline expired')
            if reply['type'] in {'ValueError', 'ValidationError'}:
                raise ValueError('I/O request refused')
            raise RuntimeError('I/O operation failed: '+reply['type'])
        except BaseException:
            self.close()
            raise
        finally:
            self._lock.release()

    def close(self):
        with self._close_lock:
            if self.death is not None:
                self.death.close()
                self.death = None
            if self.channel is not None:
                self.channel.close()
                self.channel = None
            if self.process is not None and self.process.pid is not None:
                if self.process.is_alive():
                    self.process.terminate()
                self.process.join(.1)
                if self.process.is_alive():
                    self.process.kill()
                    self.process.join(.15)
                if self.process.is_alive():
                    raise RuntimeError('I/O worker could not be reaped')
                self.process.close()
                self.process = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

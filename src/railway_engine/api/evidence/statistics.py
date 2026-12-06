"""Read a bounded publisher window from a run's immutable retained capture."""
import asyncio
import errno
import json
import os
import re
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb
from jsonschema import ValidationError

from railway_engine.acquisition.stats.registry import resolve
from railway_engine.data_root import default_marker
from railway_engine.acquisition.stats.binding import profile_from_manifest
from railway_engine.documents.publication.lineage import config_digest
from railway_engine.calculations.contracts import validator
from railway_engine.storage import Storage
from railway_engine.storage.store import ArtifactUnavailable, IntegrityError, MountUnavailable
from railway_engine.storage.windows import CellWindows

MAX_INPUT = 8 * 1024 * 1024
MAX_OUTPUT = 1024 * 1024
TARGET_IDS = ('run_id', 'evidence_id', 'edition_id', 'reading_id', 'fetch_id')


class SourceError(Exception):
    """Only this static code crosses the HTTP boundary."""
    def __init__(self, code, status):
        self.code, self.status = code, status
        super().__init__(code)


def validate_target(target, *, require_hash=True):
    if not isinstance(target, dict) or not set(TARGET_IDS) <= set(target) or set(target) - (set(TARGET_IDS) | {'artifact_sha'}) or (require_hash and 'artifact_sha' not in target):
        raise SourceError('INVALID_REQUEST', 400)
    try:
        for key in TARGET_IDS:
            if not isinstance(target[key], str) or str(UUID(target[key])) != target[key]:
                raise ValueError()
        if 'artifact_sha' in target and (not isinstance(target['artifact_sha'], str) or not re.fullmatch('[0-9a-f]{64}', target['artifact_sha'])):
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise SourceError('INVALID_REQUEST', 400) from None


def validate_options(options):
    if not isinstance(options, dict) or set(options) != {'rows_before','rows_after','columns'}:
        raise SourceError('INVALID_REQUEST', 400)
    if options['columns'] != [] or any(type(options[k]) is not int or not 0 <= options[k] <= 50 for k in ('rows_before','rows_after')):
        raise SourceError('INVALID_REQUEST', 400)


def source_target(run_id, capture):
    """Metadata hook: no selectors, paths or source URLs in client requests."""
    try:
        target = dict(run_id=run_id, **{k:capture[k] for k in (*TARGET_IDS[1:], 'artifact_sha')})
        validate_target(target)
        return target if capture.get('selector_type') == 'csv_cell' else None
    except (KeyError, SourceError):
        return None


class PinnedStorage(Storage):
    def __init__(self, root, connection, artifact, *, mount_marker):
        self.artifact = artifact
        super().__init__(root, connection, mount_marker=mount_marker)

    def _row(self, sha):
        if sha != self.artifact['sha256']:
            raise IntegrityError('Artifact outside authorized capture')
        return self.artifact


def unavailable(code):
    return dict(window=None, unavailable=dict(code=code, retryable=code in {'NOT_STORED','DRIVE_UNAVAILABLE'}))


def validate_window(window, sha):
    # The canonical R contract, plus relational invariants JSON Schema cannot express.
    if len(json.dumps(window, ensure_ascii=False).encode()) > MAX_OUTPUT:
        raise SourceError('TOO_LARGE', 413)
    if any(len(cell) > 2000 for row in window.get('rows', []) for cell in row if isinstance(cell, str)):
        raise SourceError('TOO_LARGE', 413)
    validator('schema/internal-ports.schema.json#/$defs/CellWindowResult').validate(window)
    rows, header, focus = window['rows'], window['header'], window['focus']
    if (not rows or not header or window['source_hash'] != sha or
        any(len(row) != len(header) for row in rows) or
        focus['r'] >= len(rows) or focus['c'] >= len(header)):
        raise ValueError('Invalid window shape')


class RowAbsent(ValueError):
    pass


def checked_decode(stream, locator, options, profile):
    try:
        return resolve(stream.read(), profile, locator, options)
    except ValueError as exc:
        if str(exc) == 'ROW_ABSENT':
            raise RowAbsent() from None
        raise


def decode_resolved(resolved, options, connection, root, marker, actor):
    """Called only with a server-authorized capture; file reads stay in a worker."""
    validate_options(options)
    capture, artifact = resolved['capture'], resolved['artifact']
    if resolved['display'] != 'full': return unavailable('DISPLAY_DENIED')
    if resolved['retention'] != 'original_bytes': return unavailable('NOT_STORED')
    locator = capture['selector']
    if (capture['selector_type'] != 'csv_cell' or locator.get('selector_type') != 'csv_cell' or
        locator.get('encoding') not in {'utf-8','utf-8-sig','iso-8859-2'}):
        return unavailable('FORMAT_UNSUPPORTED')
    binding = resolved.get('statistics_binding')
    if not binding:
        return unavailable('FORMAT_UNSUPPORTED')
    if artifact['byte_count'] > MAX_INPUT: raise SourceError('TOO_LARGE', 413)
    sha = capture['artifact_sha']
    try:
        profile = profile_from_manifest(binding['manifest'], dataset=binding['dataset'])
        if (profile.processor_version != binding['processor_version'] or
                binding['manifest']['recipe']['settings'].get('source_id', binding['source_id']) != binding['source_id'] or
                config_digest(profile.config_digest, binding['input_manifest_sha']) != binding['config_digest']):
            raise ValueError('Reading profile binding mismatch')
        if artifact['sha256'] != sha or artifact['storage_key'] != Storage.key(sha):
            raise IntegrityError('Capture identity differs')
        validator('schema/internal-ports.schema.json#/$defs/CellWindowRequest').validate(dict(artifact_sha=sha, locator=locator, **options))
        if locator['row_ordinal'] == 0: return unavailable('ROW_ABSENT')
        store = PinnedStorage(root, connection, artifact, mount_marker=marker)
        windows = CellWindows(store)
        windows.register(artifact['source_id'], lambda stream, loc, opts: checked_decode(stream, loc, opts, profile))
        result = windows.cell_window(sha, locator, options, actor_context=actor)
        validate_window(result, sha)
        return dict(window=result, unavailable=None)
    except RowAbsent:
        return unavailable('ROW_ABSENT')
    except ArtifactUnavailable:
        return unavailable('NOT_STORED')
    except MountUnavailable:
        return unavailable('DRIVE_UNAVAILABLE')
    except IntegrityError:
        return unavailable('INTEGRITY_FAILED')
    except OSError as exc:
        if exc.errno in {errno.ELOOP, errno.ENOTDIR}: return unavailable('INTEGRITY_FAILED')
        return unavailable('DRIVE_UNAVAILABLE')
    except (ValueError, ValidationError, KeyError, IndexError, UnicodeError):
        return unavailable('LOCATOR_MISMATCH')


class SourceViewer:
    def __init__(self, store):
        from .window_worker import WindowWorkers
        self.store = store
        self.workers = WindowWorkers()

    async def resolve(self, target, deadline):
        remaining = max(1, int((deadline-asyncio.get_running_loop().time())*1000))
        try:
            async with await psycopg.AsyncConnection.connect(self.store.api_url, autocommit=True, connect_timeout=3) as db:
                await db.execute("SELECT set_config('statement_timeout',%s,false)", (str(remaining),))
                cur = await db.execute('SELECT conv.stream_source_target(%s,%s,%s,%s,%s,%s)',
                    (Jsonb(self.store.scope), *(target[k] for k in TARGET_IDS)))
                return (await cur.fetchone())[0]
        except psycopg.errors.InsufficientPrivilege:
            raise SourceError('UNAVAILABLE', 404) from None
        except psycopg.errors.QueryCanceled:
            raise SourceError('TIMEOUT', 504) from None
        except psycopg.Error:
            raise SourceError('STORAGE_UNAVAILABLE', 503) from None

    async def window(self, target, options, *, deadline, cancel):
        validate_target(target, require_hash=False); validate_options(options)
        async def work():
            resolved = await self.resolve(target, deadline)
            if 'artifact_sha' in target and resolved['capture']['artifact_sha'] != target['artifact_sha']:
                raise SourceError('UNAVAILABLE', 404)
            result = await self.workers.run(dict(resolved=resolved, options=options,
                url=os.environ.get('RAIL_EVIDENCE_DATABASE_URL',''), root=os.environ.get('RAIL_RAW_ROOT','/nonexistent'),
                marker=os.environ.get('RAIL_EXTERNAL_DRIVE_MARKER') or default_marker(),
                actor=self.store.scope), deadline=deadline, cancel=cancel)
            response = dict(schema_version=1, target=target | {'artifact_sha':resolved['capture']['artifact_sha']}, **result)
            if len(json.dumps(response,ensure_ascii=False).encode()) > MAX_OUTPUT: raise SourceError('TOO_LARGE',413)
            validator('schema/source-viewer.schema.json').validate(response)
            return response
        task = asyncio.create_task(work()); stopped = asyncio.create_task(cancel.wait())
        try:
            done, _ = await asyncio.wait([task,stopped],timeout=max(0,deadline-asyncio.get_running_loop().time()),return_when=asyncio.FIRST_COMPLETED)
            if cancel.is_set(): raise asyncio.CancelledError()
            if task not in done: raise SourceError('TIMEOUT',504)
            return task.result()
        finally:
            for pending in (task,stopped):
                if not pending.done(): pending.cancel()
            await asyncio.gather(task,stopped,return_exceptions=True)

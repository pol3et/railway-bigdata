"""Explicit recipe acquisition and offline manifest import, with identical lineage.

Imports verify all immutable bytes before registering captures. No catalogue
acceptance or proposal generation occurs here. The caller owns the transaction.
"""
import os
from datetime import UTC

from psycopg.rows import tuple_row
from psycopg.types.json import Jsonb

from railway_engine.storage import Storage
from railway_engine.storage.manifests import ManifestStore
from railway_engine.documents.publication.lineage import config_digest

from .binding import input_body
from .common import SchemaDrift, digest
from .recipes import MAX_BYTES, validate_package, Recipe, request_url, decode_recipe
from .service import pause_source, publish_batch


def prepare_recipe(db, recipe):
    """Administrative registration; never alter an existing source identity."""
    s = recipe.config['source']
    with db.cursor(row_factory=tuple_row) as cur:
        existing = cur.execute('SELECT id,source_key,publisher_label,home_url,kind FROM raw.source WHERE id=%s OR source_key=%s',
                               (s['source_id'], s['source_key'])).fetchall()
        expected = (s['source_id'], s['source_key'], s['publisher'], s['home_url'], 'statistical')
        if existing and (len(existing) != 1 or tuple(str(v) for v in existing[0]) != expected):
            raise SchemaDrift('Registered source identity differs from recipe')
        if not existing:
            cur.execute("INSERT INTO raw.source(id,source_key,publisher_label,home_url,kind,reuse_class) VALUES(%s,%s,%s,%s,'statistical','public_statistics')",
                        expected[:4])
        for host in recipe.hosts:
            if not cur.execute('SELECT 1 FROM acq.host_policy WHERE host=%s', (host,)).fetchone():
                cur.execute('INSERT INTO acq.host_policy(host,politeness,in_registry) VALUES(%s,%s,true)',
                            (host, Jsonb(dict(rate_per_min=60, max_concurrent=2))))


def _retained_bytes(store, captures):
    result = {}
    for key, c in captures.items():
        # Same no-follow directory walker as bootstrap imports. No arbitrary paths.
        sha = c['sha256']
        with store._directory(Storage.key(sha).split('/')[:-1]) as parent:
            fd = os.open(sha, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            with os.fdopen(fd, 'rb') as stream:
                store._verify(stream, sha, c['byte_count'])
                result[key] = stream.read(MAX_BYTES + 1)
    return result


def _decode(recipe, profile, captures, payloads):
    bundle = {captures[r['item_key']]['sha256']: payloads[r['item_key']]
              for r in recipe.config['requests'] if r['role'] != 'data'}
    return decode_recipe(payloads[recipe.config['dataset'] + ':data'], bundle, profile, recipe)


def continuation(db, recipe, profile, capture_id, input_sha):
    with db.cursor(row_factory=tuple_row) as cur:
        row = cur.execute('SELECT source_id,artifact_sha,request_key,captured_at FROM raw.fetch WHERE id=%s AND outcome<>%s',
                          (capture_id, 'failed')).fetchone()
    if not row or str(row[0]) != recipe.config['source']['source_id'] or row[2] != recipe.config['dataset'] + ':data':
        raise SchemaDrift('Recipe capture identity mismatch')
    return dict(processor_key='acq.stats_parse@1', payload=dict(
        artifact_sha=row[1], parser_id=recipe.config['dataset'], parser_version=profile.processor_version,
        config_digest=config_digest(profile.config_digest, input_sha), source_id=str(row[0]),
        captured_at=row[3].astimezone(UTC).isoformat().replace('+00:00', 'Z'), fetch_id=str(capture_id),
        input_manifest_sha=input_sha))


def _publish(db, store, recipe, profile, captures, batch, fetch, *, enqueue=None):
    source = recipe.config['source']['source_id']
    pin = ManifestStore(db, store).put('input_manifest', input_body(recipe, profile, captures), source_id=source, run_id=None)
    ManifestStore(db, store).verify(pin)
    child = continuation(db, recipe, profile, fetch, pin)
    result = publish_batch(db, batch, source_id=source, fetch_id=fetch, input_manifest_sha=pin, profile=profile)
    if enqueue is not None:
        enqueue(child, connection=db)
    return dict(result, continuation=child)


def import_manifest(db, store, package, *, actor_context):
    """Import a reviewed statistics-import/1 manifest from a mounted CAS root."""
    recipe, profile, captures = validate_package(package)
    source = recipe.config['source']['source_id']
    try:
        payloads = _retained_bytes(store, captures)
        batch = _decode(recipe, profile, captures, payloads)
        with db.transaction(), db.cursor(row_factory=tuple_row) as cur:
            cur.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', ('statistics-import:' + digest(package),))
            # Source identity must already have been administratively registered.
            row = cur.execute('SELECT source_key FROM raw.source WHERE id=%s', (source,)).fetchone()
            if not row or row[0] != recipe.config['source']['source_key']:
                raise SchemaDrift('Recipe source is not registered')
            fetches = {}
            for r in recipe.config['requests']:
                c = captures[r['item_key']]
                cur.execute('SELECT raw.storage_register(%s)', (Jsonb(dict(
                    sha256=c['sha256'], storage_key=Storage.key(c['sha256']), byte_count=c['byte_count'],
                    source_id=source, artifact_class='publisher_response', durability='original',
                    retention_class='original', run_id=None, media_type=c['media_type'])),))
                request = dict(method='LOCAL_IMPORT', original_url=r['url'], original_params=r['params'],
                               manifest_sha256=digest(package), recipe_digest=recipe.full_digest, input_role=r['role'])
                prior = cur.execute("SELECT id FROM raw.fetch WHERE source_id=%s AND request_key=%s AND artifact_sha=%s AND capture_kind='local_import' AND request=%s ORDER BY captured_at,id LIMIT 1",
                                    (source, r['item_key'], c['sha256'], Jsonb(request))).fetchone()
                fetches[r['item_key']] = prior[0] if prior else cur.execute(
                    "INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha) VALUES(%s,%s,%s,%s,'legacy_capture','local_import','new_bytes',%s) RETURNING id",
                    (source, r['item_key'], request_url(r), Jsonb(request), c['sha256'])).fetchone()[0]
            return _publish(db, store, recipe, profile, captures, batch, fetches[recipe.config['dataset'] + ':data'])
    except SchemaDrift:
        pause_source(db, source, hosts=recipe.hosts)
        raise


def acquire_recipe(db, store, gateway, recipe, profile, *, actor_context, enqueue=None):
    """Capture every declared dependency before decoding or publishing anything."""
    Recipe.from_config(recipe.config, profile)
    source = recipe.config['source']['source_id']
    captures, fetches = [], {}
    for ref in recipe.discover():
        outcome = gateway.fetch(ref, source_id=source, trigger='manual')
        if outcome['kind'] not in ('new_bytes', 'unchanged_hash', 'not_modified') or not outcome.get('fetch_id'):
            raise ValueError('STATISTICS_FETCH_FAILED:' + str(outcome.get('error_code')))
        with db.cursor(row_factory=tuple_row) as cur:
            row = cur.execute('SELECT f.source_id,f.request_key,a.sha256,a.byte_count,a.media_type FROM raw.fetch f JOIN raw.artifact a ON a.sha256=f.artifact_sha WHERE f.id=%s',
                              (outcome['fetch_id'],)).fetchone()
        if not row or str(row[0]) != source or row[1] != ref['item_key'] or row[2] != outcome['artifact_sha']:
            raise SchemaDrift('Gateway capture identity mismatch')
        captures.append(dict(item_key=ref['item_key'], sha256=row[2], byte_count=row[3], media_type=row[4]))
        fetches[ref['item_key']] = outcome['fetch_id']
    package = dict(schema_version='statistics-import/1', recipe=recipe.config, profile=profile.config, captures=captures)
    try:
        _, _, by_key = validate_package(package)
        payloads = {}
        for key, c in by_key.items():
            with store.open(c['sha256'], dict(purpose='statistics_recipe', actor_context=actor_context)) as stream:
                payloads[key] = stream.read(MAX_BYTES + 1)
        batch = _decode(recipe, profile, by_key, payloads)
        with db.transaction():
            result = _publish(db, store, recipe, profile, by_key, batch, fetches[recipe.config['dataset'] + ':data'], enqueue=enqueue)
        return dict(result, manifest=package)
    except SchemaDrift:
        pause_source(db, source, hosts=recipe.hosts)
        raise

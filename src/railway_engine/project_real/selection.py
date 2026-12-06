"""Exact source selection and a thin adapter to the single DL retained loader."""
from importlib import import_module
import json
from pathlib import Path
import re
import time
from uuid import UUID

from railway_engine.data_root import expand

CONFIG_KEYS = {'loader_config', 'capture_id', 'source_sha256', 'pdf_page', 'printed_page',
               'quote_start', 'quote_end', 'project_name', 'assignee', 'output_dir'}
BLOCKED = 'Blocked: waiting for evpub and docs stage 2'


class PrerequisiteMissing(RuntimeError):
    """Preparation cannot proceed; no fabricated substitute is allowed."""


def check(cancel, deadline):
    if cancel is not None and cancel.is_set():
        raise PrerequisiteMissing('cancelled')
    if deadline is None or time.monotonic() >= deadline:
        raise PrerequisiteMissing('deadline expired')


def read_config(path):
    with Path(path).open('rb') as stream:
        raw = stream.read(1048577)
    if len(raw) > 1048576:
        raise ValueError('Configuration exceeds 1 MiB')
    def pairs(items):
        result = {}
        for k, v in items:
            if k in result:
                raise ValueError('Duplicate configuration key')
            result[k] = v
        return result
    def nonfinite(value):
        raise ValueError('Nonfinite configuration value')
    config = json.loads(raw, object_pairs_hook=pairs, parse_constant=nonfinite)
    if not isinstance(config, dict) or set(config) != CONFIG_KEYS:
        raise ValueError('Unexpected or missing configuration keys')
    if type(config['pdf_page']) is not int or not 1 <= config['pdf_page'] <= 10000:
        raise ValueError('Invalid PDF page')
    for key in CONFIG_KEYS - {'pdf_page'}:
        if not isinstance(config[key], str) or not config[key].strip():
            raise ValueError('Nonempty configuration strings required')
    for key in ('loader_config', 'output_dir'):
        # ${RAIL_DATA_ROOT} and ~ are expanded; the result must still be absolute.
        config[key] = expand(config[key])
        if not Path(config[key]).is_absolute():
            raise ValueError('Absolute paths required')
    if not re.fullmatch('[0-9a-f]{64}', config['source_sha256']):
        raise ValueError('Invalid source hash')
    if str(UUID(config['assignee'])) != config['assignee']:
        raise ValueError('Canonical reviewer UUID required')
    if config['project_name'] != 'Koralmbahn':
        raise ValueError('This preparation supports only Koralmbahn')
    if any(len(config[k]) > 400 for k in ('quote_start', 'quote_end')):
        raise ValueError('Quote anchor too large')
    return config


def shared_loader():
    try:
        return import_module('railway_engine.documents.load.service')
    except ModuleNotFoundError as exc:
        raise PrerequisiteMissing('The shared document loader is not merged; '+BLOCKED) from exc


def inventory(config):
    loader = shared_loader()
    source = loader.read_config(config['loader_config'])
    if source['capture_ids'] != [config['capture_id']]:
        raise ValueError('Select only the configured capture')
    result = loader.inventory(source)
    items = result.get('items', [])
    if len(items) != 1 or items[0]['id'] != config['capture_id'] or items[0]['sha256'] != config['source_sha256']:
        raise ValueError('Selected source identity differs')
    if items[0]['status'] != 'verified':
        raise ValueError('Selected source is missing or failed integrity verification')
    return result


def locate(config, rows):
    """Resolve half-open code-point offsets against the published paragraph only.

    Callers must supply rows from a pinned registered generation. This pure
    selector cannot attest database publication or create a selection receipt.
    """
    matches = []
    rows = [row for row in rows if row['page_no'] == config['pdf_page']]
    for row in rows:
        if row['page_no'] != config['pdf_page']:
            continue
        text = row['text']
        start = text.find(config['quote_start'])
        if start < 0:
            continue
        end = text.find(config['quote_end'], start)
        if end < 0:
            continue
        if text.count(config['quote_start']) != 1 or text.count(config['quote_end']) != 1:
            raise ValueError('Ambiguous quote anchors')
        end += len(config['quote_end'])
        quote = text[start:end]
        if len(quote) > 400 or '\n\n' in quote or not re.search(r'\.\s+\S', quote):
            raise ValueError('Expected one bounded two-sentence paragraph')
        if (row['strength'] not in ('native_verified', 'text_layer_verified')
                or row['page_status'] not in ('accepted', 'needs_review')
                or row['retention'] != 'original_bytes'):
            raise ValueError('Selected paragraph is unqualified')
        matches.append(dict(row, quote=dict(text=quote, start=start, end=end)))
    if len(matches) != 1:
        if not matches and any(config['quote_start'] in r['text'] for r in rows) and any(
                config['quote_end'] in r['text'] for r in rows):
            raise ValueError('Selected paragraph is split across passages; re-publication required')
        raise ValueError('Missing or ambiguous selected paragraph')
    return matches[0]


def validate_selection(selection):
    if selection.get('schema_version') != 1:
        raise ValueError('Invalid selection version')
    for key in ('document_id', 'edition_id', 'source_id', 'reading_id', 'passage_id', 'evidence_id', 'assignee'):
        if str(UUID(selection[key])) != selection[key]:
            raise ValueError('Invalid selection identity')
    for key in ('source_sha256', 'passages_sha', 'input_manifest_sha'):
        if not re.fullmatch('[0-9a-f]{64}', selection[key]):
            raise ValueError('Invalid selection hash')
    q = selection['quote']
    if type(q['start']) is not int or type(q['end']) is not int or q['start'] < 0 or q['end']-q['start'] != len(q['text']) or not 1 <= len(q['text']) <= 400:
        raise ValueError('Invalid selection span')
    if selection['project_name'] != 'Koralmbahn':
        raise ValueError('Wrong project')
    return selection


def select(config, *, connection, storage, cancel, deadline):
    check(cancel, deadline)
    inventory(config)
    if connection is None or storage is None:
        raise PrerequisiteMissing('Explicit publication connection and storage required')
    loader = shared_loader()
    loaded = loader.load(loader.read_config(config['loader_config']), connection=connection,
                         storage=storage, cancel=cancel, deadline=deadline)
    items = loaded['items']
    if len(items) != 1 or items[0]['id'] != config['capture_id'] or not items[0]['published']:
        raise ValueError('Shared loader did not publish the selected capture')
    item = items[0]
    with connection.transaction():
        check(cancel, deadline)
        remaining_ms = max(1, int((deadline-time.monotonic())*1000))
        for setting in ('statement_timeout', 'lock_timeout'):
            connection.execute('SELECT set_config(%s,%s,true)', (setting, str(remaining_ms)))
        rows = published_passages(connection, item, page=config['pdf_page'])
        chosen = locate(config, rows)
        if chosen['source_sha256'] != config['source_sha256']:
            raise ValueError('Selected registered source differs')
        workspace = str(connection.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0])
        with storage.open(config['source_sha256'], dict(purpose='project_real_selection',
                                                       actor_context={'workspace_id': workspace})):
            pass
        result = dict(schema_version=1, **{k: chosen[k] for k in (
            'document_id', 'edition_id', 'source_id', 'reading_id', 'passage_id',
            'evidence_id', 'source_sha256', 'passages_sha', 'input_manifest_sha', 'quote',
            'strength', 'retention')},
            **page_caveat(connection, storage, chosen, workspace),
            captured_at=item['captured_at'], pdf_page=config['pdf_page'],
            project_name=config['project_name'], assignee=config['assignee'])
        validate_selection(result)
        check(cancel, deadline)
        return result


def page_caveat(connection, storage, passage, workspace_id):
    """Read page escalations from the hash-verified published parse artifact."""
    sha = connection.execute('SELECT parse_output_sha FROM doc.parse_run WHERE reading_id=%s',
                             (passage['reading_id'],)).fetchone()[0]
    with storage.open(sha, dict(purpose='project_real_page_context',
                               actor_context={'workspace_id': workspace_id})) as stream:
        model = json.load(stream)
    if model['parse']['parse_run_id'] != passage['reading_id']:
        raise ValueError('Page context reading differs')
    pages = [p for p in model['pages'] if p['page_no'] == passage['page_no']]
    if len(pages) != 1 or pages[0]['status'] != passage['page_status']:
        raise ValueError('Missing or inconsistent target page')
    page = pages[0]
    if not page['text_available'] or page['status'] not in ('accepted', 'needs_review'):
        raise ValueError('Selected page text unavailable or failed')
    return dict(page_status=page['status'], page_escalations=page['route']['escalations'])


def published_passages(connection, item, *, page):
    """Read only members of the registered current passage family, with its page state.

    Call inside a transaction: the document share lock pins the family pointer
    until selection completes. An earlier loader receipt cannot pin an old family.
    This does not qualify, merge or rewrite any source text.
    """
    from psycopg.rows import dict_row
    with connection.cursor(row_factory=dict_row) as cur:
        document = cur.execute('''SELECT id,edition_id,artifact_sha,generation_manifest_sha
            FROM doc.document WHERE id=%s FOR SHARE''', (item['document_id'],)).fetchone()
        if (not document or str(document['edition_id']) != item['edition_id'] or
                document['artifact_sha'] != item['sha256'] or not document['generation_manifest_sha']):
            raise ValueError('Registered document differs from retained capture')
        rows = cur.execute('''SELECT p.id::text AS passage_id,p.document_id::text,
            p.reading_id::text,p.evidence_id::text,p.text,p.page_no,p.ordinal,p.strength,
            p.retention,p.display,pg.status AS page_status,pg.image_sha_view,
            r.edition_id::text,r.input_manifest_sha,ds.source_id::text,
            e.artifact_sha AS source_sha256,g.sha256 AS passages_sha
            FROM raw.manifest head JOIN raw.manifest g
              ON g.sha256=head.body#>>'{families,passages}' AND g.kind='document_generation'
            CROSS JOIN LATERAL jsonb_array_elements(g.body->'members') member
            JOIN doc.passage p ON p.id=(member->>'id')::uuid AND member->>'kind'='passage'
            JOIN doc.page pg ON (pg.reading_id,pg.page_no)=(p.reading_id,p.page_no)
            JOIN core.reading r ON r.id=p.reading_id AND r.status='published' AND r.role='primary'
            JOIN raw.manifest input ON input.sha256=r.input_manifest_sha AND input.kind='input_manifest'
            JOIN core.edition ed ON ed.id=r.edition_id
            JOIN core.dataset ds ON ds.id=ed.dataset_id
            JOIN raw.evidence e ON e.id=p.evidence_id
            WHERE head.sha256=%s AND head.kind='document_manifest'
              AND p.document_id=%s AND p.page_no=%s
              AND e.artifact_sha=%s AND ed.id=%s
            ORDER BY p.ordinal,p.id''', (document['generation_manifest_sha'], item['document_id'],
                page, item['sha256'], item['edition_id'])).fetchall()
    return rows

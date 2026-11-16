"""Exact source selection and a thin adapter to the single DL retained loader."""
from importlib import import_module
import json
from pathlib import Path
import re
import time
from uuid import UUID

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
        if row['strength'] not in ('native_verified', 'text_layer_verified') or row['page_status'] != 'accepted' or row['retention'] != 'original_bytes':
            raise ValueError('Selected paragraph is unqualified')
        matches.append(dict(row, quote=dict(text=quote, start=start, end=end)))
    if len(matches) != 1:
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
    # The approved stage boundary is deliberate, even if a later DL installation
    # becomes importable. Re-ground its registered result contract in stage two.
    raise PrerequisiteMissing(BLOCKED)

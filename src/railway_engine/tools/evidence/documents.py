"""Bounded, addressable document projections over frozen TF results."""
from copy import deepcopy
import json
from jsonschema import ValidationError

from railway_engine.calculations import CalculationError
from railway_engine.calculations.contracts import validator


def validate_arguments(name, args):
    if name not in ('docs_search', 'docs_read'):
        raise CalculationError('UNSUPPORTED_FEATURE', 'Unknown document operation.')
    try:
        validator(f'tools/{name}.model.schema.json').validate(args)
    except ValidationError:
        raise CalculationError('INVALID_ARGUMENT', 'Document arguments violate the contract.') from None
    if name == 'docs_search':
        if args['limit'] > 8:
            raise CalculationError('ROW_LIMIT_EXCEEDED', 'Search exposes at most eight complete passage identities.')
        if not args['query'].strip() and args.get('page') is None:
            raise CalculationError('INVALID_ARGUMENT', 'A nonempty search query is required.')
        if args['cursor'] is not None or args['project_id'] is not None or args['doc_type'] == 'announcement':
            raise CalculationError('UNSUPPORTED_FEATURE', 'Paging, project links or the requested taxonomy are not supported.')
        if args.get('page') is not None and (args['query'] or args['document_id'] is None):
            raise CalculationError('INVALID_ARGUMENT', 'Page browsing requires an empty query and a document.')
        if args['date_from'] and args['date_to'] and args['date_from'] > args['date_to']:
            raise CalculationError('INVALID_ARGUMENT', 'Document date range is reversed.')
    return deepcopy(args)


def _envelope(kind, handle_kind, handle, asof, count, data, limitations):
    result = dict(schema_version=1, ok=True, kind=kind, handle=handle, handle_kind=handle_kind,
                  as_of_resolved=asof, row_count=count, matched_count=count, complete=True,
                  next_cursor=None, preview_count=count, preview_truncated=False,
                  limitations=limitations, data=deepcopy(data))
    validator('schema/result.schema.json').validate(result)
    return result


def search_envelope(handle, asof, data, *, embedding_available=False):
    if len(data['hits']) > 8:
        raise CalculationError('ROW_LIMIT_EXCEEDED', 'Search page exceeds the addressable preview.')
    limits = ['Keyword engine: ' + data['keyword_engine'] + '.']
    if not embedding_available:
        limits.append('Query embeddings unavailable; keyword-only retrieval.')
    if not data['hits']:
        limits.append('No matching readable passages in the stored documents. An operator can load registered captures with documents.load.')
    return _envelope('docs_search', 'passage_set', handle, asof, len(data['hits']), data, limits)


def read_envelope(result, asof):
    """Preserve TF's returned handle and exact window, including an empty EOF."""
    return _envelope('docs_read', 'passage', result['handle'], asof, 1, result['window'], [])


def facts(result):
    """No passage representation ID is presented as a core-record lineage edge."""
    rows = result['data']
    if len(json.dumps(rows, ensure_ascii=False).encode()) > 1_000_000:
        raise CalculationError('ROW_LIMIT_EXCEEDED', 'Document addresses exceed the metadata bound.')
    if result['kind'] == 'search_hits':
        if len(rows) > 8:
            raise CalculationError('ROW_LIMIT_EXCEEDED', 'Search identities exceed the preview.')
        keys = ('document_id', 'evidence_id', 'page')
    elif result['kind'] == 'passage_window':
        keys = ('document_id', 'evidence_id', 'page', 'start', 'end')
    else:
        raise CalculationError('UNSUPPORTED_FEATURE', 'Expected a document result.')
    return dict(handle=result['handle'], rows=[dict(row_id=row['passage_id'],
                keys={k: row[k] for k in keys}, role='passage') for row in rows])

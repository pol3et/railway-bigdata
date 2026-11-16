"""In-memory adapter from TF immutable windows to a checked passage table."""
from dataclasses import asdict
from copy import deepcopy

from railway_engine.calculations import CalculationError, Source
from railway_engine.tools.evidence.service import column
from railway_engine.runtime.routing.document_checks import checked_window
from railway_engine.widgets.versions.storage import Resolved
from railway_engine.widgets.versions.patches import digest


def derived_title(result):
    return 'Quoted passages from stored report'


def passage_source(result, source_id='s1'):
    extra = result['render_tables']
    if (result['kind'] != 'passage_window' or not extra.get('manifest_handle')
            or not result.get('evidence_manifest_sha') or extra.get('evidence_manifest_sha') != result['evidence_manifest_sha']
            or len(result['data']) != 1 or result.get('row_count') != 1):
        raise CalculationError('INVALID_ARGUMENT', 'A complete fenced passage read is required.')
    window = result['data'][0]
    known_from = result['source_asof'].replace('+00:00','Z')
    checked_window(window, window['document_id'])
    if not window['text']:
        raise CalculationError('ITEM_NOT_FOUND', 'An empty passage window cannot supply a quote table.')
    row_id = f"{window['passage_id']}:{window['start']}:{window['end']}"
    rows = [dict(row_id=row_id, values=dict(quote=window['text'],page=window['page']), cells={}, evidence_ids=[window['evidence_id']])]
    source = Source(rows, [column('quote'),column('page','integer')], {row_id:[]}, (), (), '', '', '', '', 'A')
    # Publisher/title metadata may be added only by the server resolver, never by
    # the model. Unknown attribution is explicit, not invented from a query.
    citation = dict(evidence_id=window['evidence_id'],kind='passage',publisher='Unknown publisher',
                    title='Stored report',edition=window['document_id'],known_from=known_from,
                    locator_summary='Page '+str(window['page']) if window['page'] else 'Cited passage',
                    open_route='/api/evidence/'+window['evidence_id'])
    descriptor = dict(id=source_id,handle=result['handle'],label=derived_title(result),
                      query_ref=dict(tool='render_widget',arguments=dict(handle=result['handle'],preset='table',title=None)),
                      known_from=known_from,snapshot_hash=digest(asdict(source)))
    return Resolved(source, descriptor, {window['evidence_id']:citation}, {})


def check_passage_widget(full, result):
    if not full['ok']: return
    expected = passage_source(result).source
    if (full['spec']['title'] != derived_title(result) or full['spec']['view']['preset'] != 'table'
            or full['execution']['table'] != expected.table or full['execution']['columns'] != expected.columns
            or full['execution']['row_lineage'] != expected.row_lineage):
        raise CalculationError('INVALID_ARGUMENT', 'Passage table differs from the immutable read.')

    if 'presentation' in full:
        from railway_engine.widgets.presets import compile_view
        spec=full['spec']
        if spec.get('annotations') or spec.get('steps'):
            raise CalculationError('INVALID_ARGUMENT', 'Passage tables do not accept annotations or transformations.')
        checked=compile_view('table',full['execution'],expected,widget_id=spec['id'],version=spec['version'],
                             slots=spec['view']['slots'],citations=passage_source(result).citations)
        if checked!=full['presentation']:
            raise CalculationError('INVALID_ARGUMENT', 'Passage presentation differs from the checked source.')

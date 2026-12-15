"""Display only server-resolved segments; no browser arithmetic or quote slicing."""
from decimal import Decimal

from railway_engine.contracts.display_labels import UNIT_LABELS
from railway_engine.runtime.routing.checks import claim_template


def resolve_document_display(answer,quote,reads,*,document_selection=None):
    """Recheck exact frozen text before persisting any display segments."""
    import asyncio
    from railway_engine.runtime.routing.document_checks import document_display, UNSUPPORTED_PREMISE_NOTICE
    from copy import deepcopy
    answer=deepcopy(answer)
    if answer['status']=='partial' and answer['limitations'][:1]==[UNSUPPORTED_PREMISE_NOTICE]:
        answer['limitations']=answer['limitations'][1:]
    ids={w['document_id'] for w in reads.values()}
    if not ids: raise ValueError('Document reads must identify a frozen report')
    if document_selection:
        from copy import deepcopy
        notice=f"Searched {document_selection['searched_documents']} of {document_selection['total_documents']} stored documents."
        if answer['limitations'] != [notice]:
            raise ValueError('Search notice differs from the frozen document receipt')
        answer=deepcopy(answer)
        answer['limitations']=[]
    return asyncio.run(document_display(answer,quote,read_handles=reads,widgets=answer['widget_refs'],document_id=ids))


def resolve_quote(passage, ref):
    if (passage['passage_id']!=ref['passage_id'] or passage['display']=='link_only'
        or not passage['start']<=ref['start']<ref['end']<=passage['end']):
        raise ValueError('Quote unavailable')
    return passage['text'][ref['start']-passage['start']:ref['end']-passage['start']]


def resolve_display(answer, resolve):
    if answer.get('answer_type')=='verdict':
        from .project_display import resolve_project_display
        return resolve_project_display(answer,resolve)
    claims=[]
    for claim in answer['claims']:
        if len(claim['value_refs'])!=1 or claim['quote_refs']:
            raise ValueError('Unsupported claim display')
        ref=claim['value_refs'][0]
        result=resolve(ref['handle'])
        row=next(r for r in result['data'] if r['row_id']==ref['row_id'])
        template=claim_template(result,row,ref['column'],ref['ref'])
        value=row['values'][ref['column']]
        if value is None or set(row['evidence_ids'])!=set(claim['evidence_ids']):
            raise ValueError('Claim binding differs')
        if claim['text']!=template.replace('{'+ref['ref']+'}',value):
            raise ValueError('Unchecked claim text')
        before,after=template.split('{'+ref['ref']+'}')
        unit=next(c['unit_code'] for c in result['columns'] if c['name']==ref['column'])
        # Replace only the validated unit suffix, after checking the raw claim.
        # Decimal formatting groups digits without rounding or scale conversion.
        suffix=f' {unit}.'
        if after.startswith(suffix):
            after=' '+UNIT_LABELS.get(unit,unit)+'.'+after[len(suffix):]
        text = format(Decimal(value), ',f')
        if result['render_tables'].get('presentation_version') == 2:
            from railway_engine.runtime.loop.measures import display_value, measure
            text = display_value(value, decimals=measure(result, ref['column']).get('decimals',1))
        claims.append(dict(claim_id=claim['id'],segments=[dict(kind='text',text=before),
            dict(kind='value',text=text,ref=ref,cell=row['cells'][ref['column']],
                 unit_code=unit,evidence_ids=row['evidence_ids'],
                 **({'calculation':result['render_tables']['calculation']} if 'calculation' in result['render_tables'] else {})),dict(kind='text',text=after)]))
    display = dict(version='statistics-display/1',claims=claims)
    if 'summary' in answer:
        from railway_engine.runtime.loop.summary import summary_facts, resolve_summary
        results = {ref['handle']: resolve(ref['handle']) for claim in answer['claims'] for ref in claim['value_refs']}
        summary = answer['summary']
        legacy = summary['version'] == 'statistics-summary/1'
        sentences = resolve_summary(summary['draft'], summary_facts(answer, list(results.values()), legacy=legacy), legacy=legacy)
        if summary['version'] not in ('statistics-summary/1','statistics-summary/2') or sentences != summary['sentences']:
            raise ValueError('Unchecked summary display')
        display['summary'] = summary
    return display

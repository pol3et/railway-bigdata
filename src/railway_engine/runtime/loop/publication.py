"""Host-written answers over persisted, checked Pipeline outputs."""
from copy import deepcopy

from railway_engine.calculations.contracts import validator
from railway_engine.runtime.routing.checks import claim_template


def selected_outputs(pipeline, stored):
    selected = []
    for output in pipeline.outputs:
        selected.extend(stored.sources if output['show'] == 'series' else [stored.steps[output['step']]])
    selected.extend(stored.references)
    return list({item['handle']: item for item in selected}.values())


def answer_projection(pipeline, results, widgets, *, status):
    candidates, coverage, limitations = [], [], []
    seen, missing_seen = set(), set()
    def missing(geo, period, field, reason):
        key = (geo, period, field, reason)
        if key in missing_seen:
            return
        missing_seen.add(key)
        coverage.append(dict(scope=f'{geo}, {period}: {field}', state='not_observed',
                             detail=reason or 'No supported numeric value is held.', fetch_candidates=[]))
    for gap in pipeline.coverage['missing']:
        missing(gap['geo'], gap['period'], 'value', gap['reason'])
    for result_index, result in enumerate(results):
        primary = result['render_tables']['source_metadata']['value_field']
        fields = [primary]
        names = {column['name'] for column in result['columns']}
        if primary == 'difference' and 'percent_change' in names:
            fields.append('percent_change')
        if 'rank' in names and primary != 'rank':
            fields.append('rank')
        for row_index, row in enumerate(result['data']):
            geo, period = row['values']['geo'], row['values']['period']
            for field in fields:
                key = (result['handle'], row['row_id'], field)
                if key in seen:
                    continue
                seen.add(key)
                cell = row['cells'][field]
                if cell['value'] is None or 'partial' in cell['cell_flags']:
                    missing(geo, period, field, cell['missing_detail'] or cell['missing_reason'] or 'Incomplete publisher period.')
                    continue
                template = claim_template(result, row, field)
                claim = dict(id=f'stat:{result_index}:{row_index}:{field}',
                    text=template.replace('{v1}', cell['value']),
                    relation='observed' if result['kind']=='stats_query' else 'derived',
                    evidence_ids=deepcopy(row['evidence_ids']),
                    value_refs=[dict(ref='v1', handle=result['handle'], row_id=row['row_id'], column=field)],
                    quote_refs=[], corroborated_by=[], independence=None)
                candidates.append((geo in pipeline.highlight, result['kind']=='analysis', claim))
    candidates.sort(key=lambda item: (not item[0], not item[1]))
    if len(candidates) > 100:
        limitations.append('The answer lists up to 100 checked values. All remaining values are retained in the saved widgets.')
    chosen = candidates[:100]
    for item in pipeline.not_applied:
        coverage.append(dict(scope=item['text'], state='not_covered',
            detail='Requested qualifier not applied: '+item['why'].replace('_', ' ')+'.', fetch_candidates=[]))
    if len(coverage) > 100:
        coverage = coverage[:99] + [dict(scope='Additional missing cells', state='partial',
            detail='Additional missing cells and their reasons remain visible in the saved tables.', fetch_candidates=[])]
    claims = [item[2] for item in chosen]
    answer_type = 'comparison' if any(r['kind']=='analysis' for r in results) else 'key_number' if len(claims)==1 else 'series'
    answer = dict(status=status, reason=None, answer_type=answer_type, claims=claims, verdicts=[],
                  coverage=coverage, widget_refs=deepcopy(widgets), limitations=limitations, question=None, next_actions=[])
    validator('schema/answer.schema.json').validate(answer)
    return answer, [item[2]['id'] for item in chosen if item[0]]

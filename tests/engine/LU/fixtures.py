"""Synthetic exposed probes and public accepted aliases."""
from tests.engine.BT.fixtures import candidates as public_candidates
from tests.engine.V.helpers import source, cell, uid


def candidates():
    result = public_candidates()
    for binding in result['bindings']:
        if binding['binding_key'].startswith('eurostat.'):
            binding.update(publisher_id=uid('eurostat'), publisher_label='Eurostat')
    return result


def scoped(value='123.450', *, period='2014', geo='AT'):
    from railway_engine.runtime.loop.statistics_scope import RequestScope
    native = source([(geo, period, value)], frequency='Q' if '-Q' in period else 'A')
    args = dict(metric_id='quantity', binding_id='binding', geo=[geo], frequency=native.frequency,
        period_from=period, period_to=period, rollup_to=None, dim1=None, values1=[], dim2=None,
        values2=[], group_by=['geo'], other_publishers='none', as_of=None)
    scope = RequestScope(metric_id='quantity', geos=(geo,), period_from=period, period_to=period,
        frequency=native.frequency, publisher_id='publisher', recipe='lookup', assumptions=(), question='synthetic',
        metric_version_id='metric-version', binding_id='binding', binding_version_id='binding-version',
        unit_code='units', comparability_class='quantity-v1', manifest_handle='h_manifest')
    result = dict(kind='stats_query', handle='h_native', data=native.table, columns=native.columns,
        render_tables=dict(manifest_handle=scope.manifest_handle, row_lineage=native.row_lineage,
            source_metadata={k:getattr(native,k) for k in ('series_key','row_key','period_field','value_field','metric_id','definition_id','frequency')},
            binding=dict(binding_id=scope.binding_id, binding_version_id=scope.binding_version_id, publisher_id=scope.publisher_id,unit=scope.unit_code),
            label='Passenger kilometres', query_ref=dict(tool='stats_query',arguments=args)))
    return scope, result


def draft(result, widgets):
    from railway_engine.runtime.routing.checks import claim_template
    row = result['data'][0]
    return dict(status='completed',reason=None,answer_type='key_number',claims=[dict(id='native',
        text=claim_template(result,row,'value'),relation='observed',evidence_ids=row['evidence_ids'],
        value_refs=[dict(ref='v1',handle=result['handle'],row_id=row['row_id'],column='value')],
        quote_refs=[],corroborated_by=[],independence=None)],verdicts=[],coverage=[],widget_refs=widgets,
        limitations=[],question=None,next_actions=[])

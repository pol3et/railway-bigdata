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


class ScriptedLookup:
    """Only the provider is scripted; scope and all tools remain production code."""
    def __init__(self, *, geo='AT', period='2014', failure=None):
        self.geo, self.period, self.failure = geo, period, failure
        self.calls = 0

    def complete(self, role, messages, *args, **kwargs):
        import json
        from railway_engine.runtime.loop.ports import TurnFailure
        self.calls += 1
        if self.failure == 'provider': raise TurnFailure('MODEL_UNAVAILABLE','Synthetic provider failure')
        if self.failure == 'malformed': return dict(cost={'settled':0})
        history = [json.loads(m['content']) for m in messages if m['role']=='tool']
        if not history:
            name='stats_query'
            args=dict(metric_id='rail.passenger_km',binding_id=None,geo=[self.geo],frequency='Q' if '-Q' in self.period else 'A',
                period_from=self.period,period_to=self.period,rollup_to=None,dim1=None,values1=[],dim2=None,values2=[],
                group_by=['geo'],other_publishers='none',as_of=None)
            if self.failure == 'scope': args['geo']=['HU']
            if self.failure == 'binding': args['binding_id']='foreign'
        elif len(history)==1:
            name='render_widget';args=dict(handle=history[0]['result']['handle'],preset='key_number',title=None)
        else:
            name='final_answer';widget=history[-1]['result']['data']
            args=dict(status='completed',reason=None,answer_type='key_number',claims=history[0]['metadata']['railway/claims'],
                verdicts=[],coverage=[],widget_refs=[dict(widget_id=widget['widget_id'],version=widget['version'])],limitations=[],question=None,next_actions=[])
        return dict(tool_call=dict(name=name,arguments=args,call_id='lookup-'+str(len(history))),cost={'settled':None if self.failure=='usage' else 0})

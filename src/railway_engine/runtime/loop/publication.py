"""Host-written answers over persisted, checked Pipeline outputs."""
from copy import deepcopy
import asyncio

from railway_engine.calculations.contracts import validator
from railway_engine.runtime.routing.checks import claim_template
from .gaps import gap_coverage


def selected_outputs(pipeline, stored):
    selected = []
    for output in pipeline.outputs:
        selected.extend((stored.sources if output.get('source') is None else [stored.sources[output['source']]])
                        if output['show'] == 'series' else [stored.steps[output['step']]])
    selected.extend(stored.references)
    selected = [display for item in selected for display in item.get('display_outputs', [item])]
    return list({item['handle']: item for item in selected}.values())


def answer_projection(pipeline, results, widgets, *, status):
    if pipeline.not_applied:
        status = 'partial'
    candidates, coverage, limitations = [], gap_coverage(pipeline, results), []
    seen = set()
    for result_index, result in enumerate(results):
        primary = result['render_tables']['source_metadata']['value_field']
        fields = [primary]
        names = {column['name'] for column in result['columns']}
        if 'rank' in names and primary != 'rank':
            fields.append('rank')
        for row_index, row in enumerate(result['data']):
            places = {row['values'].get(k) for k in ('geo', 'geo_left', 'geo_right')}
            for field in fields:
                key = (result['handle'], row['row_id'], field)
                if key in seen:
                    continue
                seen.add(key)
                cell = row['cells'][field]
                if cell['value'] is None or 'partial' in cell['cell_flags']:
                    continue
                template = claim_template(result, row, field)
                claim = dict(id=f'stat:{result_index}:{row_index}:{field}',
                    text=template.replace('{v1}', cell['value']),
                    relation='observed' if result['kind']=='stats_query' else 'derived',
                    evidence_ids=deepcopy(row['evidence_ids']),
                    value_refs=[dict(ref='v1', handle=result['handle'], row_id=row['row_id'], column=field)],
                    quote_refs=[], corroborated_by=[], independence=None)
                candidates.append((bool(places.intersection(pipeline.highlight)), result['kind']=='analysis', claim))
    candidates.sort(key=lambda item: (not item[0], not item[1]))
    if len(candidates) > 100:
        limitations.append('The answer lists up to 100 checked values. All remaining values are retained in the saved widgets.')
    chosen = candidates[:100]
    for item in pipeline.not_applied:
        # An omitted qualifier is not catalogue proof of absent source data.
        coverage.append(dict(scope=item['text'], state='refused',
            detail='Requested qualifier not applied: '+item['why'].replace('_', ' ')+'.', fetch_candidates=[]))
    claims = [item[2] for item in chosen]
    answer_type = 'comparison' if any(r['kind']=='analysis' for r in results) else 'key_number' if len(claims)==1 else 'series'
    answer = dict(status=status, reason=None, answer_type=answer_type, claims=claims, verdicts=[],
                  coverage=coverage, widget_refs=deepcopy(widgets), limitations=limitations, question=None, next_actions=[])
    validator('schema/answer.schema.json').validate(answer)
    return answer, [item[2]['id'] for item in chosen if item[0]]


def check_claim_widgets(answer, widgets):
    """Bind numeric claims to the measure actually shown, before publication."""
    from decimal import Decimal, InvalidOperation
    from railway_engine.calculations import CalculationError

    def fail():
        raise CalculationError('CHECK_FAILED:widget_claim:value_mismatch',
                               'The displayed widget measure differs from its linked claim.')

    for claim in answer['claims']:
        for ref in claim['value_refs']:
            linked = [w for w in widgets if any(s['handle']==ref['handle'] for s in w['spec']['sources'])]
            if not linked:
                fail()
            shown = False
            for widget in linked:
                field = ref['column']
                primary = widget['spec']['view']['slots']['y'] or widget['spec']['view']['slots']['value']
                # Rank accompanies its ranked measure and is visible as a
                # separate table column, never as that measure's bar height.
                if field == 'rank' and field != primary:
                    if widget['spec']['view']['preset'] != 'table':
                        continue
                    if field not in widget['spec']['view']['slots']['columns']:
                        fail()
                elif field != primary:
                    fail()
                row = next((r for r in widget['presentation']['render_tables']['main'] if r['row_id']==ref['row_id']), None)
                source = next((r for r in widget['execution']['table'] if r['row_id']==ref['row_id']), None)
                if row is None or source is None:
                    fail()
                try:
                    value = Decimal(source['cells'][field]['value'])
                    if Decimal(row['cells'][field]['value']) != value:
                        fail()
                    if field == primary and (row['values']['_vw_column'] != field
                            or row['values']['_vw_unit'] != next(c['unit_code'] for c in widget['execution']['columns'] if c['name']==field)
                            or Decimal(row['values']['_vw_y']) != value
                            or Decimal(row['values']['_vw_display'].replace(',', '')) != value):
                        fail()
                except (KeyError, TypeError, InvalidOperation):
                    fail()
                shown = True
            if not shown:
                fail()


def statistics_presets(result):
    """Preserve native-only key numbers and avoid duplicate selected-point tiles."""
    periods = {row['values']['period'] for row in result['data']}
    operation = result['render_tables'].get('pipeline_operation')
    single = len(result['data']) == 1 and result['kind'] == 'stats_query'
    cell = result['data'][0]['cells'].get('value') if single else None
    key_number = cell and cell['value'] is not None and 'partial' not in cell['cell_flags']
    presets = ['key_number'] if key_number else ['line'] if len(periods)>1 else ['bar','table']
    if len(result['data'])==1 and result['kind']=='analysis' and operation=='select_point':
        # WorkspaceTools deliberately permits key_number only on a native row.
        presets = ['table']
    if operation == 'summary':
        presets = ['bar']
    if tuple(result['render_tables']['source_metadata'].get('series_key', ('geo',))) != ('geo',):
        presets = ['table']
    return presets


class StatisticsPublisher:
    """Publish a checked batch through W; retain committed work on later failure."""
    def __init__(self, ports):
        self.ports = ports
        self.events, self.widgets, self.results, self.focus_claim_ids = [], [], [], []
        self.receipts = []
        self.first_widget_ms = None

    async def publish_widget(self, tools, result, preset, ctx, subcontext, turn):
        """Own one mutation through its read-only receipt finalization.

        Cancellation fences subsequent mutations, but cannot erase a successful
        commit. Retain the task until its checked receipt has been collected.
        The host's existing stream recovery journals it if delivery is stopped.
        """
        from railway_engine.api.stream.widget_actions import stream_widget
        from railway_engine.runtime.routing.checks import check_widget
        from railway_engine.widgets.versions import WidgetVersions
        from .ports import TurnFailure
        from .turn_state import join_stopped

        def commit():
            self.ports.check(6)
            return tools.call('render_widget', dict(handle=result['handle'], preset=preset, title=None), subcontext)

        async def publish():
            payload = await asyncio.to_thread(commit)
            if not payload['ok']:
                raise TurnFailure(payload['code'], payload['message'])
            ref = {key:payload['data'][key] for key in ('widget_id','version')}
            full = await self.ports.widget(ctx, **ref)
            if (full['spec']['id']!=ref['widget_id'] or full['spec']['version']!=ref['version']
                    or full['version']['version']!=ref['version']
                    or full['spec']['sources'][0]['handle']!=result['handle']):
                raise TurnFailure('CHECK_FAILED:widget_receipt:identity_mismatch','The saved widget differs from its committed receipt.')
            await asyncio.to_thread(self.ports.receipt_read, check_widget,
                full, result, WidgetVersions(self.ports.workspace), ctx)
            self.receipts.append(full)
            packet = stream_widget(full)
            packet['placement']['mode'] = 'append'
            return ref, packet

        self.ports.check(6)
        pending = asyncio.create_task(publish())
        try:
            return await asyncio.shield(pending)
        except asyncio.CancelledError:
            turn.cancel.set()
            await join_stopped(pending)
            return pending.result()

    async def publish_statistics(self, ctx, frozen, stored, *, turn):
        from railway_engine.tools.workspace.service import WorkspaceTools
        from railway_engine.widgets.versions import WidgetVersions
        from .chips import stored_call
        from .ports import TurnFailure
        from .sources import source_data
        pipeline = frozen.pipeline
        selected = selected_outputs(pipeline, stored)
        derived_handles = {display['handle'] for result in stored.steps
                           for display in result.get('display_outputs', [result])}
        for selected_result in selected:
            full = await stored_call(self.ports, turn, self.ports.result, ctx, selected_result['handle'])
            extra = full['render_tables']
            if (extra.get('pipeline_sha256') != pipeline.sha256
                    or full['kind'] != ('analysis' if selected_result['handle'] in derived_handles else 'stats_query')
                    or extra.get('manifest_handle') != frozen.manifest_handle
                    or full['data'] != selected_result['table'] or full['columns'] != selected_result['columns']):
                raise TurnFailure('CHECK_FAILED:persisted_output:result_mismatch', 'The persisted output differs from the compiled result.')
            self.results.append(full)
        ctx = await self.ports.record(ctx, 0, 'publish_statistics',
            dict(pipeline_sha256=pipeline.sha256, handles=[r['handle'] for r in self.results]))
        tools = WorkspaceTools(WidgetVersions(self.ports.workspace), expires_at=self.ports.expires_at,
                               manifest_handle=frozen.manifest_handle)
        seen = set()
        for result in self.results:
            for capture in result['render_tables'].get('captures', []):
                if capture['evidence_id'] in seen:
                    continue
                seen.add(capture['evidence_id'])
                self.events.append(turn.event('data-source', source_data(capture), 'ev:'+capture['evidence_id']))
        for index, result in enumerate(self.results):
            presets = statistics_presets(result)
            for preset in presets:
                subcontext = ctx | {'idempotency_key':f"{ctx['idempotency_key']}:{index}:{preset}"}
                ref, packet = await self.publish_widget(tools, result, preset, ctx, subcontext, turn)
                self.events.append(turn.event('data-widget', packet, f"w:{ref['widget_id']}:{ref['version']}"))
                self.widgets.append(ref)
                if self.first_widget_ms is None:
                    self.first_widget_ms = turn.elapsed_ms
                turn.check()
        answer, self.focus_claim_ids = answer_projection(pipeline, self.results, self.widgets, status=stored.answer['status'])
        check_claim_widgets(answer, self.receipts)
        return answer

"""Model-free access to authorized, answer-local Ask versions and offers."""
import asyncio
from copy import deepcopy
from dataclasses import dataclass

from railway_engine.api.stream.ask_store import AskStore, Caller, PatchError
from .ports import TurnFailure
from .turn_state import join_stopped


@dataclass(frozen=True)
class LoadedAction:
    ask: dict
    base_ask: dict
    question: str
    trusted_context: dict
    parent_ref: dict
    recovery: list
    gap_proof: dict | None = None


async def stored_call(ports, turn, method, *args, **kwargs):
    """Join DB work on cancellation before the owning connection can close."""
    async def invoke():
        pending = asyncio.create_task(asyncio.to_thread(method, *args, **kwargs))
        try:
            return await asyncio.shield(pending)
        except asyncio.CancelledError:
            turn.cancel.set()
            await join_stopped(pending)
            raise
    try:
        result = await ports.bounded(invoke)
    except PatchError as exc:
        raise TurnFailure(exc.code, exc.message, exc.retryable) from None
    if isinstance(result, dict) and 'error' in result:
        error = result['error']
        raise TurnFailure(error['code'], error['message'], error['retryable'])
    return result


def caller(request, context, turn):
    return Caller(context, request['report_id'], turn.deadline, turn.cancel)


async def load_action(ports, request, context, *, turn):
    owner = caller(request, context, turn)
    store = AskStore(ports.api)
    action = request['action']
    ref = action['stored_ask_ref']
    record = await stored_call(ports, turn, store.load, ref, owner)
    patched = await stored_call(ports, turn, store.apply_patch, ref, action['patch_ref'], owner)
    offer = next((o for o in record['offers'] if o['patch_id'] == action['patch_ref']), None)
    if offer is None:
        raise TurnFailure('UNAVAILABLE', 'This answer or option is unavailable.')
    compile_context = record['compile_context']
    gap_proof = offer['proof'][0] if offer['proof'] and 'gap_offer' in offer['proof'][0] else None
    if gap_proof:
        compile_context = gap_proof['gap_offer']['compile_context']
    return LoadedAction(deepcopy(patched), deepcopy(record['ask']), compile_context['question'],
        deepcopy(compile_context['trusted_context']), deepcopy(ref),
        deepcopy(offer['proof']) if offer['validation'] == 'needs_question' else [], deepcopy(gap_proof))


async def publish_reading(ports, request, context, pipeline, offers, compile_context, *, turn,
                          parent_ref=None, question=None, explanations=(), focus_claim_ids=(), answer=None, fetch_handles=(), web_gap=None, linked=None,
                          not_held=None, alternatives_only=False):
    """The Ask and its presentation commit before any action reference escapes."""
    from railway_engine.calculations.contracts import validator
    from .offers import attach_actions
    from .presentation import presentation_parts, option
    owner = caller(request, context, turn)
    def publish():
        store = AskStore(ports.api)
        with ports.api.transaction():
            from railway_engine.api.evidence import fetch_offers
            links = fetch_offers.candidates(ports.api,context,pipeline,fetch_handles) if answer is not None else []
            retry = fetch_offers.retry_patch(pipeline) if links else None
            understood_text = answer['limitations'][0] if alternatives_only else None
            ref = store.publish(owner, request['report_id'], pipeline, compile_context,
                [o['stored'] for o in offers]+([retry] if retry else []), parent_ref=parent_ref,
                mode='question' if question is not None else 'answer', understood_text=understood_text)
            attached = attach_actions(offers, ref)
            parts = {} if alternatives_only else presentation_parts(pipeline, ref, attached, focus_claim_ids=focus_claim_ids)
            if alternatives_only:
                parts['data-understood'] = dict(stored_ask_ref=ref, text=understood_text,
                    not_applied=pipeline.ask['not_applied'], focus_claim_ids=[])
            if question is not None:
                parts['data-question'] = dict(kind='ask_patch', question_id=context['agent_run_id'],
                    text=question[:200], options=[option(o) for o in attached if o['kind']=='question_option'],
                    allow_free_text=True, target_widget_id=None)
                if explanations:
                    parts['data-question']['explanations'] = list(explanations)
            prefixes = {'data-understood':'ud:', 'data-corrections':'cr:', 'data-assumptions':'as:',
                        'data-suggestions':'sg:', 'data-question':'q:'}
            if answer is not None:
                parts['data-answer'] = fetch_offers.attach(ports.api,context,pipeline,ref,retry,links,answer)
                data = parts['data-answer']
                data['gap_offers'] = dict(version='statistics-gap-offers/1', items=[
                    dict(metadata=deepcopy(o['gap']), action=deepcopy(o['action']), web_offer_id=None)
                    for o in attached if 'gap' in o and o['gap']['kind'] != 'return'][:3])
                if linked:
                    back = next(o for o in attached if o.get('gap', {}).get('kind') == 'return')
                    data['linked_view'] = dict(version='statistics-linked-view/1', **linked, return_action=deepcopy(back['action']))
                if web_gap and len(data['gap_offers']['items']) < 3:
                    from railway_engine.tools.web.offers import attach_statistics_search
                    data = attach_statistics_search(ports.api, context, data, web_gap)
                    parts['data-answer'] = data
                if not_held:
                    from .not_held import attach_search
                    parts['data-answer'] = attach_search(ports.api, context, data, not_held)
                prefixes['data-answer'] = 'a:'
            events = []
            for kind, data in parts.items():
                event = turn.event(kind, data, prefixes[kind]+context['agent_run_id'])
                validator('schema/stream.schema.json').validate(event)
                display=None
                if kind=='data-answer':
                    from railway_engine.api.stream.display import resolve_display
                    from railway_engine.db.serving import ServingStore
                    from railway_engine.widgets.versions.storage import read_complete
                    def resolve(handle):
                        result=read_complete(ServingStore(ports.api),context,handle)
                        if result['agent_run_id']!=context['agent_run_id']:
                            raise ValueError('Wrong answer result run')
                        return result
                    # Publish the same checked display the HTTP host will
                    # resolve, so delivery is an idempotent append, not a second
                    # answer event that shifts the persisted sequence.
                    display=resolve_display(data,resolve)
                store.sql('stream_append', context, event, display)
                events.append(event)
            return ref, events
    return await stored_call(ports, turn, publish)


async def selected_reading(ports, request, context, *, turn):
    """Recover only the saved Ask behind the selected, still-current widgets."""
    selected = request['selection']
    if not selected or request['report_id'] is None:
        return None
    from railway_engine.runtime.routing.service import selected_chart
    charts = []
    for item in selected:
        full = await ports.bounded(ports.widget, context, item['widget_id'], None)
        if (not full['ok'] or full['spec']['version'] != item['version']
                or full['presentation']['render_hash'] != item['render_hash']):
            raise TurnFailure('STALE_VERSION', 'The selected widget changed. Select its current version before continuing.')
        chart = selected_chart(full)
        if chart is not None:
            charts.append({k: item[k] for k in ('widget_id', 'version', 'render_hash', 'kind') if k in item} | dict(chart=chart))
    store = AskStore(ports.api)
    snapshot = await stored_call(ports, turn, store.sql, 'stream_snapshot', context, request['report_id'])
    if snapshot['conversation_id'] != context['conversation_id']:
        raise TurnFailure('SCOPE_MISMATCH', 'This report belongs to another conversation.')
    readings = {entry['run_id']: entry['event']['data']['stored_ask_ref'] for entry in snapshot['parts']
                if entry['event']['type'] == 'data-understood'}
    refs = []
    for item in selected:
        matches = [entry for entry in snapshot['parts'] if entry['event']['type']=='data-widget'
            and entry['event']['data']['widget_id']==item['widget_id']
            and entry['event']['data']['version']<=item['version'] and entry['run_id'] in readings]
        if not matches:
            # Approval can save a chart before the turn publishes an Ask. Its
            # checked current scope still grounds a new statistics question;
            # it does not authorize patching an invented saved Ask identity.
            return dict(selected_charts=charts) if charts else None
        ref = readings[matches[-1]['run_id']]
        if ref not in refs:
            refs.append(ref)
    if len(refs) != 1:
        return dict(selected_charts=charts) if charts else None
    record = await stored_call(ports, turn, store.load, refs[0], caller(request, context, turn))
    return dict(stored_ask_ref=deepcopy(refs[0]), ask=deepcopy(record['ask']),
                compile_context=deepcopy(record['compile_context']), selected_charts=charts)

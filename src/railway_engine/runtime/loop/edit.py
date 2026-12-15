"""Selected-widget turns with host-bound intent and independently checked receipts."""
import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
import json
import re
import time
from uuid import uuid4

import httpx
import psycopg
from jsonschema import ValidationError

from railway_engine.calculations.contracts import validator
from railway_engine.calculations import CalculationError
from railway_engine.runtime.routing.service import ROOT
from railway_engine.skills.run import standalone_run
from railway_engine.runtime.routing.edit_request import selected_edit, chart_change
from railway_engine.statistics.types import ScopeError
from railway_engine.api.stream.widget_actions import stream_widget
from .edit_scope import (admit_edit_call, bind_edit_scope, block_dependencies, check_append_source,
    check_edit_receipt, finish_edit, initial_outcomes, outcome, restore_scope)
from .ports import TurnFailure

EDIT_TOOLS = ('final_answer','catalog_search','stats_query','step_rescale','step_append','widget_annotate','widget_reconfigure')
MUTATIONS = ('step_rescale','step_append','widget_annotate','widget_reconfigure')
ACTIVE_MS = 30000
FINISH_RESERVE = 6


def edit_definitions(*, skill_run=None):
    from .service import definitions, strict_parameters
    tools=skill_run.definitions(EDIT_TOOLS) if skill_run else definitions(EDIT_TOOLS)
    for tool in tools:
        tool['strict']=True
        if tool['name'] in ('step_rescale','step_append'):
            tool['strict']=True
            properties=tool['parameters']['properties']
            properties['position']={'type':'string','const':'auto'}
            properties['show']={'type':'boolean','const':True}
        tool['parameters']=strict_parameters(tool['parameters'])
    return tools


def edit_plan_definitions(skill_run):
    from .service import strict_parameters
    tools = skill_run.definitions(('plan_edit',))
    for tool in tools:
        parameters = strict_parameters(tool['parameters'])
        item = parameters['properties']['operations']['items']
        # Canonical optional keys keep saved/scripted plans compatible. The
        # provider's strict wire must require every nullable property.
        item['required'] = list(item['properties'])
        tool.update(strict=True, parameters=parameters)
    return tools


async def run(ports, user_message, context, cancel, deadline, *, skill_run=None):
    from .service import definitions, local_answer
    skill_run = skill_run or await standalone_run(ports, context, "widget-edit")
    active_ms = skill_run.limits.get("active_ms", ACTIVE_MS)
    start = time.monotonic()
    seq = cost = used_ms = tool_count = model_count = 0
    known = True
    run_id, ctx = context['agent_run_id'], context
    scope, full, pinned = None, None, None
    outcomes, widgets, offers = {}, [], {}
    stop_code, stop_message = None, None
    status, reason = 'refused', 'EDIT_FAILED'

    def event(kind, data, ident):
        nonlocal seq
        seq += 1
        value = dict(seq=seq, part_id=ident, type=kind, data=data)
        validator('schema/stream.schema.json').validate(value)
        return value

    def answer(lines, answer_status, answer_reason=None, refs=None):
        value = local_answer(answer_status, answer_reason, widgets if refs is None else refs, '')
        value['answer_type'] = 'refusal' if answer_status == 'refused' else 'widget_change'
        value['limitations'] = lines
        return event('data-answer', value, 'a:' + run_id)

    def check():
        ports.check(6)
        if used_ms + int((time.monotonic() - start) * 1000) >= active_ms:
            raise TurnFailure('TIMEOUT', 'The active edit budget ended; saved versions are retained.')

    try:
        text, selected, resumed = user_message['message']['text'], user_message['selection'], user_message['answer_to']
        route = 'undo' if skill_run.skill.id == 'widget-undo' else 'edit'
        ports.check()
        if resumed:
            task = await ports.resume(context, resumed)
            state = task['payload']
            widgets = deepcopy(state.get('completed', []))
            if task['claimed_run_id'] != run_id or task['task_id'] != ctx['task_id']:
                raise TurnFailure('SCOPE_MISMATCH', 'This choice belongs to another task or run.')
            scope, outcomes = restore_scope(state)
            offers = state.get('edit_offers', {})
            if (not isinstance(offers, dict) or not set(offers) <= set(outcomes)
                    or any(not isinstance(v, list) or len(v) > 3 or any(not isinstance(p, str) or not re.fullmatch(r'\d{4}(?:-Q[1-4])?', p) for p in v) for v in offers.values())):
                raise TurnFailure('EDIT_SCOPE_UNAVAILABLE', 'Saved base offers are invalid.')
            used_ms, tool_count, model_count = (state[k] for k in ('active_ms','tool_count','model_count'))
            if any(type(v) is not int or not 0 <= v <= cap for v, cap in ((used_ms,active_ms),(tool_count,skill_run.limits["tool_calls"]),(model_count,skill_run.limits["model_calls"]))):
                raise TurnFailure('EDIT_SCOPE_UNAVAILABLE', 'Saved edit budgets are invalid.')
            scope = replace(scope, manifest_handle=ports.manifest_handle)
            pinned = {k: getattr(scope, k) for k in ('widget_id','version','render_hash')}
            choice = task['chosen_option']
            if choice not in ('published_eu','country_mean'):
                raise TurnFailure('EDIT_SCOPE_UNAVAILABLE', 'This choice is not part of the saved scope.')
            pending = next(o for o in scope.operations if outcomes[o.id]['state'] == 'asked')
            if choice == 'country_mean':
                outcomes[pending.id] = outcome('refused','UNSUPPORTED_FEATURE')
            else:
                scope = replace(scope, operations=tuple(replace(o, geo='EU27_2020', label='Append published EU total')
                    if o.id == pending.id else o for o in scope.operations))
                outcomes[pending.id] = outcome()
            text = 'Append the published EU total to the selected widget.'
        else:
            if route == 'undo':
                if len(selected) != 1: raise TurnFailure('INVALID_ARGUMENT', 'Select one saved widget.')
                pinned = {k: selected[0][k] for k in ('widget_id','version','render_hash')}
            else:
                pinned = selected_edit(selected, allow_chart_context=False)
        # The skill budgets active work separately from the finishing reserve.
        # A country/period edit needs planning, a checked query and a proposal;
        # all remain bounded by the original absolute turn deadline.
        ports.deadline = min(deadline, start + max(0, (active_ms - used_ms) / 1000) + FINISH_RESERVE)
        ports.expires_at = (datetime.now(UTC) + timedelta(seconds=max(0,ports.deadline-time.monotonic()))).isoformat()
        full = await ports.widget(ctx, pinned['widget_id'], None)
        if (not full['ok'] or full['spec']['version'] != pinned['version']
                or full['presentation']['render_hash'] != pinned['render_hash']):
            raise TurnFailure('STALE_VERSION', 'The selected widget changed. Select its current version before continuing.')
        ctx = ctx | {'base_version': pinned['version']}
        if route == 'undo' and not resumed:
            await ports.freeze_undo(ctx, pinned, full['handle'])
            ctx = await ports.record(ctx, 1, 'widget_undo', dict(widget_id=pinned['widget_id'], scope='turn'))
            changed = await ports.direct_undo(ctx,pinned['widget_id'],'call' if 'call' in text.lower() else 'turn')
            if not changed['ok']: raise TurnFailure(changed['code'],changed['message'])
            widgets = [dict(widget_id=pinned['widget_id'],version=changed['spec']['version'])]
            yield event('data-widget',stream_widget(changed),f"w:{pinned['widget_id']}:{changed['spec']['version']}")
            yield answer([changed['version']['summary']], 'completed')
            status, reason = 'completed', 'edited'
        else:
            yield event('data-progress',dict(operation_id=run_id,tool_call_id=None,slot_id=None,stage='evidence',status='running',label='Editing the selected saved widget',elapsed_ms=0,completed=None,total=None,placement=None),'op:'+run_id)
            if not resumed:
                # Understanding belongs to the model. The host supplies only
                # the selected identity and bounded structural source metadata.
                planning_tools = edit_plan_definitions(skill_run)
                reply = await ports.complete([
                    dict(role='system', content=skill_run.instructions),
                    dict(role='user', content=json.dumps(dict(request=text, selected=pinned,
                        sources=[s['query_ref'] for s in full['spec']['sources']],
                        steps=full['spec']['steps'], preset=full['spec']['view']['preset'],
                        current_countries=sorted({r['values']['geo'] for r in full['execution']['table'] if 'geo' in r['values']})))),
                ], planning_tools, ctx, model_count, tool_choice='plan_edit')
                model_count += 1
                charge = reply.get('cost',{}).get('settled')
                known &= charge is not None
                if charge is None:
                    raise TurnFailure('USAGE_UNKNOWN','Provider outcome is unresolved; no automatic retry.')
                cost += charge
                call = reply.get('tool_call') or {}
                if call.get('name') != 'plan_edit' or not call.get('call_id'):
                    raise TurnFailure('INVALID_MODEL_OUTPUT','Expected one typed edit plan.')
                slots = skill_run.binder(call['arguments'], selection=selected)
                check()
                tool_count += 1
                ctx = await ports.record(ctx,tool_count,'plan_edit',call['arguments'])
                tool_count += 1
                ctx = await ports.record(ctx,tool_count,'snapshot',{})
                await ports.freeze(ctx,widget_ref=pinned,
                    append_geos=tuple(o.geo or 'EU27_2020' for o in slots.operations if o.kind=='append'),
                    chart_change=(change if (change := chart_change(slots.operations)) and change['kind'] != 'view' else None))
                source = await asyncio.to_thread(ports.result, ctx, full['spec']['sources'][0]['handle'])
                scope = bind_edit_scope(slots,widget=full,source=source,manifest_handle=ports.manifest_handle)
                outcomes = initial_outcomes(scope)
            else:
                # Re-read the source through the resumed manifest and rebind all
                # immutable identities; only the EU slot and current-run handle change.
                source = await asyncio.to_thread(ports.result, ctx, scope.source_handle)
                rebound = bind_edit_scope(scope,widget=full,source=source,manifest_handle=ports.manifest_handle)
                keys = ('source_handle','metric_id','binding_id','binding_version_id','frequency','period_from','period_to','field','per','definition_id','unit','publisher_id')
                if any(getattr(scope,k) != getattr(rebound,k) for k in keys):
                    raise TurnFailure('EDIT_SCOPE_UNAVAILABLE','The saved edit binding no longer validates.')
                for item in outcomes.values():
                    if item['state'] == 'applied':
                        saved = await ports.widget(ctx,scope.widget_id,item['version'])
                        if not saved['ok'] or saved['version']['call_id'] != item['tool_call_id'] or saved['version']['turn_id'] != ctx['task_id']:
                            raise TurnFailure('EDIT_SCOPE_UNAVAILABLE','A saved edit receipt no longer validates.')
            messages = [dict(role='system',content=skill_run.instructions),
                dict(role='user',content=json.dumps(dict(request=text,selected=pinned,choice='published_eu' if resumed else None,
                    edit_scope=asdict(scope),edit_outcomes=outcomes)))]
            tools, seen, queried = edit_definitions(skill_run=skill_run), set(), set()
            published_sources = set()
            while model_count < skill_run.limits["model_calls"] and any(o['state'] in ('pending','applied') for o in outcomes.values()):
                # An unresolved EU slot alone needs no model call. Other clear work
                # can proceed before the durable question is presented.
                if any(o['state'] == 'pending' for o in outcomes.values()) and all(o.kind == 'append' and o.geo is None for o in scope.operations if outcomes[o.id]['state'] == 'pending'):
                    break
                if (all(o['state'] == 'applied' for o in outcomes.values())
                        and (ports.deadline - time.monotonic() <= 9
                             or used_ms + int((time.monotonic() - start) * 1000) >= 6000)):
                    # A nonessential final generation needs three seconds of
                    # active headroom beyond the six-second finishing reserve.
                    # Otherwise finalize saved work locally and check its head.
                    break
                check()
                offered_tools = tools
                pending_ops = [o for o in scope.operations if outcomes[o.id]['state']=='pending']
                if pending_ops and all(o.kind in ('view','series','filter_period') for o in pending_ops):
                    # The typed plan already pins the definition and desired
                    # grid. Offer only the next executable phase: check its
                    # observations, then propose the change for human consent.
                    # Rediscovery and final narration cannot complete this work.
                    next_tool = ('stats_query' if chart_change(pending_ops)['kind'] != 'view' and not queried
                                 else 'widget_reconfigure')
                    offered_tools = [deepcopy(t) for t in tools if t['name']==next_tool]
                    if next_tool == 'stats_query':
                        # Native periods are already the row grain, not an
                        # optional grouping dimension. Offer only series keys.
                        offered_tools[0]['parameters']['properties']['group_by']['items']['enum'] = list(scope.per)
                elif not queried and any(o.kind in ('series','filter_period')
                        and outcomes[o.id]['state'] == 'pending' for o in scope.operations):
                    # Saved source handles do not authorize a replacement grid.
                    # Offer that mutation only after this task checked its query.
                    offered_tools = [t for t in tools if t['name'] != 'widget_reconfigure']
                try:
                    reply = await ports.complete(messages,offered_tools,ctx,model_count,tool_choice='required')
                except TurnFailure:
                    known = False
                    raise
                model_count += 1
                charge = reply.get('cost',{}).get('settled')
                known &= charge is not None
                if charge is None: raise TurnFailure('USAGE_UNKNOWN','Provider outcome is unresolved; no automatic retry.')
                cost += charge
                call = reply.get('tool_call')
                if not call or call.get('name') not in skill_run.tools or not call.get('call_id'):
                    raise TurnFailure('INVALID_MODEL_OUTPUT','Expected one typed edit call.')
                name, args = call['name'], call['arguments']
                validator(f'tools/{name}.model.schema.json').validate(args)
                if name == 'final_answer':
                    policy = getattr(ports, 'evaluation_policy', None)
                    if policy is not None and not policy.claim_checks:
                        draft = policy.answer(args, lambda a: a)
                        yield event('data-answer', draft, 'a:' + run_id)
                        status, reason = draft['status'], 'evaluation_draft'
                    break
                if name == 'step_append' or (name == 'widget_reconfigure' and args['handle'] is not None):
                    if args['handle'] not in queried:
                        raise TurnFailure('REQUEST_SCOPE_MISMATCH','Append requires a checked query from this run.')
                    source = await asyncio.to_thread(ports.result,ctx,args['handle'])
                else:
                    source = None
                try:
                    admitted = admit_edit_call(scope,outcomes,name,args,source=source)
                except ScopeError as exc:
                    if exc.code == 'EU_MEANING': break
                    raise
                signature = json.dumps([name,args],sort_keys=True)
                if signature in seen: raise TurnFailure('NO_PROGRESS','Repeated edit call stopped.')
                seen.add(signature)
                check()
                if tool_count >= skill_run.limits["tool_calls"]: raise TurnFailure('BUDGET_REACHED','The edit call budget ended.')
                tool_count += 1
                ctx = await ports.record(ctx,tool_count,name,args)
                payload, meta = await ports.tool(name,args,ctx)
                if payload.get('code') == 'APPROVAL_REQUIRED':
                    raise TurnFailure('APPROVAL_REQUIRED', payload['message'])
                if not payload['ok']:
                    outcomes[admitted.operation_id] = outcome('refused',payload['code'])
                    if payload['code'] in ('BASE_MISSING','BASE_ZERO'):
                        offers[admitted.operation_id] = [p for p in payload.get('allowed_values', [])
                            if re.fullmatch(r'\d{4}(?:-Q[1-4])?', p)][:3]
                    block_dependencies(scope,outcomes)
                elif name == 'stats_query':
                    saved = await asyncio.to_thread(ports.result,ctx,payload['handle'])
                    check_append_source(scope,saved,payload['handle'])
                    queried.add(payload['handle'])
                    from .sources import source_data
                    for capture in saved['render_tables'].get('captures', []):
                        if capture['evidence_id'] not in published_sources:
                            published_sources.add(capture['evidence_id'])
                            yield event('data-source', source_data(capture), 'ev:'+capture['evidence_id'])
                elif name in MUTATIONS:
                    version = payload['data']['version']
                    changed = await ports.widget(ctx,scope.widget_id,version)
                    check_edit_receipt(scope,admitted,full,changed,tool_call_id=ctx['tool_call_id'])
                    full = changed
                    outcomes[admitted.operation_id] = outcome('applied',version=version,tool_call_id=ctx['tool_call_id'])
                    if name == 'widget_reconfigure':
                        for op in scope.operations:
                            if op.kind in ('view','series','filter_period') and outcomes[op.id]['state'] == 'pending':
                                outcomes[op.id] = outcome('applied',version=version,tool_call_id=ctx['tool_call_id'])
                    scope = replace(scope,version=version,render_hash=full['presentation']['render_hash'])
                    ctx = ctx | {'base_version':version}
                    pinned = pinned | dict(version=version,render_hash=scope.render_hash)
                    widgets.append(dict(widget_id=scope.widget_id,version=version))
                    yield event('data-widget',stream_widget(full),f'w:{scope.widget_id}:{version}')
                assistant = dict(role='assistant',content=None,tool_calls=[dict(id=call['call_id'],type='function',function=dict(name=name,arguments=json.dumps(args)))])
                if reply.get('provider_items'): assistant['provider_items'] = reply['provider_items']
                from .service import model_result
                messages.extend([assistant,dict(role='tool',tool_call_id=call['call_id'],content=json.dumps(
                    model_result(name,payload,meta) | dict(edit_outcomes=outcomes)))])
            if model_count >= skill_run.limits["model_calls"] and any(o['state'] == 'pending' for o in outcomes.values()):
                raise TurnFailure('BUDGET_REACHED','The model-call budget ended.')
            # Even when all work was saved, cancellation/provider uncertainty is a
            # terminal condition, not permission to report unqualified completion.
            ports.check()
            pending = next((o for o in scope.operations if o.kind == 'append' and o.geo is None and outcomes[o.id]['state'] == 'pending'),None)
            if pending and all(outcomes[d]['state'] == 'applied' for d in pending.depends_on):
                check()
                outcomes[pending.id] = outcome('asked','EU_MEANING')
                # Account for an early final before serializing the checklist.
                finish_edit(scope,outcomes,head=full,stop_code=None)
                qid = str(uuid4())
                state = pinned | dict(question_id=qid,manifest_handle=ports.manifest_handle,
                    source_asof=ctx['source_asof'],system_asof=ctx['system_asof'],options=['published_eu','country_mean'],
                    completed=widgets,active_ms=used_ms+int((time.monotonic()-start)*1000),tool_count=tool_count,model_count=model_count,
                    edit_scope=asdict(scope),edit_outcomes=deepcopy(outcomes),edit_offers=offers)
                await ports.save_question(ctx,state)
                yield event('data-question',dict(question_id=qid,text='What should EU average mean?',options=[
                    dict(id='published_eu',label='Published EU total',consequence='Append only if compatible and its index base is available.'),
                    dict(id='country_mean',label='Mean of country indices',consequence='Not available in this version.')],allow_free_text=False,target_widget_id=scope.widget_id),'q:'+qid)
    except (TurnFailure,ScopeError,CalculationError,TimeoutError,ValueError,KeyError,TypeError,ValidationError,psycopg.Error,httpx.HTTPError) as exc:
        stop_code = getattr(exc,'code','EDIT_FAILED')
        stop_message = str(exc) if isinstance(exc,(TurnFailure,ScopeError,CalculationError)) else 'The edit stopped; saved versions are retained.'

    if stop_code == 'APPROVAL_REQUIRED':
        yield event('data-run',dict(status='awaiting_approval',finish_reason='approval_required',widget_ids=[],latency_ms=int((time.monotonic()-start)*1000),first_widget_ms=None,spend_micros=cost if known else None,budget='settled' if known else 'reserved'),'r:'+run_id)
        return
    if scope is not None:
        # Read the authoritative head even after cancellation; this is bounded
        # read-only finalization, never another tool/mutation/model call.
        try:
            head = await asyncio.wait_for(ports.widget(ctx,scope.widget_id,None),timeout=max(.001,min(3,deadline-time.monotonic())))
        except (TimeoutError,CalculationError,psycopg.Error,httpx.HTTPError):
            head = None
            stop_code = stop_code or 'EDIT_HEAD_UNAVAILABLE'
        completion = skill_run.validator(scope,outcomes,head=head,stop_code=stop_code)
        lines = list(completion.limitations)
        for i, op in enumerate(scope.operations):
            if offers.get(op.id):
                lines[i] = lines[i].rstrip('.') + '; Available bases: ' + ', '.join(offers[op.id]) + '.'
        if reason != 'evaluation_draft' or stop_code:
            yield answer(lines,completion.answer_status,completion.answer_reason,list(completion.widget_refs))
            status, reason = completion.run_status, completion.finish_reason
        elif completion.run_status == 'needs_input':
            status, reason = completion.run_status, completion.finish_reason
        widgets = list(completion.widget_refs)
    elif stop_code:
        # A legacy question may retain earlier receipts, but never authorizes replay.
        refs = widgets[-1:]
        status = 'partial' if refs else ('cancelled' if stop_code == 'CANCELLED' else 'refused')
        yield answer([stop_message], 'partial' if refs else 'refused', 'budget_reached' if stop_code in ('TIMEOUT','BUDGET_REACHED') else None, refs)
        reason = stop_code
    yield event('data-run',dict(status=status,finish_reason=reason,widget_ids=list(dict.fromkeys(w['widget_id'] for w in widgets)),latency_ms=int((time.monotonic()-start)*1000),first_widget_ms=None,spend_micros=cost if known else None,budget='settled' if known else 'reserved'),'r:'+run_id)

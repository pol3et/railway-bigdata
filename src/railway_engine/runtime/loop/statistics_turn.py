"""One cumulative statistics turn: interpret, check, execute, publish, observe."""
import asyncio
import logging
from contextlib import aclosing
from copy import deepcopy

from railway_engine.ask.compile import CompileError, apply_patch
from railway_engine.calculations.contracts import validator
from .chips import load_action, selected_reading, publish_reading
from .observation import ObservationBuilder
from .offers import build_offers, suggestions
from .suggestions import checked_label
from .planning import plan_statistics, policy_for
from .ports import TurnFailure
from .publication import StatisticsPublisher
from .questions import question_offers
from .turn_state import BudgetedPorts
from .limitations import statistics_limitation, limitation_answer


async def run_statistics(ports, request, context, *, turn, skill_run=None, observation=None,
                         second_choice=None, route_lookups=(), switch=None):
    ports = ports if isinstance(ports, BudgetedPorts) else BudgetedPorts(ports, turn)
    skill_run = skill_run or ports.skill_run
    run_id = context['agent_run_id']
    owns_observation = observation is None
    observation = observation or ObservationBuilder(run_id, turn,
        heard=request['message']['text'] if request.get('message') else [])
    observation.record['skill_id'] = observation.record['skill_id'] or skill_run.skill.id
    publisher = StatisticsPublisher(ports)
    reason, status = 'INTERNAL_ERROR', 'failed'
    emitted = 0
    terminal_emitted = False
    closing = False
    check_stage = 'selected_reading'
    partial_reason = None
    answer = None
    qualification = None
    not_held = None
    def capture(event):
        validator('schema/stream.schema.json').validate(event)
        observation.event(event)
        return event
    def event(kind, data, prefix):
        return capture(turn.event(kind, data, prefix+run_id))
    try:
        turn.check()
        if request.get('action') is None:
            turn.reserve_summary()
        policy = policy_for(skill_run)
        if skill_run.skill.id == 'refusal':
            from railway_engine.skills.registry import default_registry
            from railway_engine.rules.types import SkillPolicy
            destination = default_registry().active['statistics']
            policy = SkillPolicy(destination.id, destination.version, tuple(destination.operations),
                                 tuple(destination.rules), destination.pins_sha256)
        yield event('data-progress', dict(operation_id=run_id, tool_call_id=None, slot_id=None, stage='evidence',
            status='running', label='Checking the requested statistics', elapsed_ms=turn.elapsed_ms,
            completed=None, total=None, placement=None), 'op:')
        compile_context = dict(question=request['message']['text'] if request.get('message') else '', trusted_context={})
        parent_ref = None
        options, question = [], None
        explanations = []
        ctx = context
        gap_proof = None
        async def compile_value(value):
            return await ports.preview_statistics(ctx, value, **compile_context, skill=policy)
        if request.get('action') is not None:
            chip_index = turn.tool('apply_ask')
            try:
                loaded = await load_action(ports, request, ctx, turn=turn)
                ctx = await ports.record(ctx, 0, 'apply_ask', request['action'])
                compile_context = dict(question=loaded.question, trusted_context=loaded.trusted_context)
                parent_ref = loaded.parent_ref
                gap_proof = loaded.gap_proof
                if loaded.recovery:
                    for index, recovery in enumerate(loaded.recovery):
                        try:
                            candidate = await compile_value(apply_patch(loaded.base_ask, recovery['patch']))
                        except CompileError:
                            continue
                        if candidate.pipeline.coverage['observed']:
                            options.append(dict(id=f'recovery-{index}', label='Use: '+candidate.pipeline.understood_as,
                                                frozen=candidate))
                    question = 'Undo needs a supported scope. Choose a checked reading.'
                    frozen = None
                else:
                    frozen = await compile_value(loaded.ask)
                    if gap_proof:
                        from .gap_offers import recheck_gap_offer
                        try:
                            recheck_gap_offer(gap_proof, frozen)
                        except ValueError as exc:
                            raise TurnFailure('STALE_VERSION', str(exc)) from None
                    observation.compiled(frozen.pipeline)
            finally:
                turn.tool_result(chip_index, 'completed' if 'loaded' in locals() else 'failed')
        else:
            base = await selected_reading(ports, request, ctx, turn=turn)
            check_stage = 'planning'
            outcome = await plan_statistics(ports, request, ctx, turn=turn, observation=observation,
                                           skill_run=skill_run, trusted_context=getattr(ports,'conversation_origins',{}), base=base,
                                           second_choice=second_choice, route_lookups=route_lookups)
            ctx = outcome.context or ctx
            if outcome.switch:
                if switch is None:
                    raise TurnFailure('INVALID_MODEL_OUTPUT', 'No recorded route permits a switch.')
                # The destination owns its final role; keep the same total
                # ceiling while releasing this statistics-only reservation.
                turn.summary_reserved = False
                async with aclosing(switch(outcome.switch, ctx)) as stream:
                    async for update in stream:
                        update = capture(update)
                        if update['type']=='data-run':
                            reason, status = update['data']['finish_reason'], update['data']['status']
                            if owns_observation:
                                observation.finish(reason, sink=ports.observe, complete=True)
                            terminal_emitted = True
                        yield update
                if not terminal_emitted:
                    raise TurnFailure('CHECK_FAILED:selected_edit:missing_terminal', 'The selected edit did not terminate.')
                return
            frozen, options, question = outcome.frozen, outcome.options, outcome.question
            partial_reason = getattr(outcome,'partial_reason',None)
            explanations = getattr(outcome,'explanations',[])
            qualification = getattr(outcome,'qualification',None)
            if question and qualification:
                question += ' '+qualification
            compile_context = outcome.compile_context or compile_context
            if getattr(outcome,'coverage_answer',None) is not None:
                yield event('data-answer',outcome.coverage_answer,'a:')
                terminal_emitted = True
                reason,status = 'PERIOD_NOT_HELD','partial'
                yield event('data-run',dict(status=status,finish_reason=reason,widget_ids=[],
                    latency_ms=turn.elapsed_ms,first_widget_ms=None,spend_micros=turn.cost,
                    budget='reserved' if turn.cost is None else 'settled'),'r:')
                return
            if outcome.unavailable:
                from .unavailable import publish
                check_stage = 'publish_statistics'
                index = turn.tool('publish_statistics')
                parts = await publish(ports, request, ctx, outcome.unavailable, options, compile_context, turn=turn)
                turn.tool_result(index, 'completed')
                for update in parts:
                    yield capture(update)
                reason, status = ('awaiting_choice', 'needs_input') if options else ('UNSUPPORTED_SCOPE', 'partial')
                terminal_emitted = True
                yield event('data-run', dict(status=status, finish_reason=reason, widget_ids=[],
                    latency_ms=turn.elapsed_ms, first_widget_ms=None, spend_micros=turn.cost,
                    budget='reserved' if turn.cost is None else 'settled'), 'r:')
                return
            not_held = outcome.not_held
            if not_held and frozen is None:
                from .not_held import publish
                check_stage = 'publish_statistics'
                index = turn.tool('publish_statistics')
                try:
                    parts = await publish(ports, request, ctx, not_held, compile_context, policy=policy, turn=turn)
                except BaseException:
                    turn.tool_result(index, 'failed')
                    raise
                turn.tool_result(index, 'completed')
                for update in parts:
                    yield capture(update)
                reason, status = 'MEASURE_NOT_HELD', 'partial'
                terminal_emitted = True
                yield event('data-run', dict(status=status, finish_reason=reason, widget_ids=[],
                    latency_ms=turn.elapsed_ms, first_widget_ms=None, spend_micros=turn.cost,
                    budget='reserved' if turn.cost is None else 'settled'), 'r:')
                return
            parent_ref = base['stored_ask_ref'] if base and outcome.frozen and outcome.compile_context['question'] != request['message']['text'] else None

        async def alternatives(anchor, label):
            choices = [dict(id='confirm', label=label, frozen=anchor)]
            for text, patch in suggestions(anchor.pipeline, anchor.snapshot, compile_context):
                try:
                    candidate = await compile_value(apply_patch(anchor.pipeline.ask, patch))
                except CompileError:
                    continue
                if candidate.pipeline.coverage['observed'] and candidate.pipeline.sha256 != anchor.pipeline.sha256:
                    choices.append(dict(id='view-'+str(len(choices)), label=checked_label(text,candidate), frozen=candidate))
            return choices

        if frozen is not None and request.get('action') is None and (
                sum(bool(a['material']) for a in frozen.pipeline.assumptions)>2 or
                any(item['why'] != 'territory_not_held' for item in frozen.pipeline.not_applied)) and not partial_reason and not not_held:
            options = await alternatives(frozen, 'Proceed with this supported reading')
            question = 'Review the disclosed assumptions and unsupported qualifiers, then choose a checked reading.'
            frozen = None
        if options or question is not None:
            anchor, choice_offers = question_offers(options)
            snapshot = next(o['frozen'].snapshot for o in options if o['frozen'].pipeline.sha256==anchor.sha256)
            offers = await build_offers(anchor, compile_value, snapshot=snapshot, context=compile_context)
            from .gap_offers import build_gap_offers
            from .gaps import gap_coverage
            async def compile_gap(value, cc):
                return await ports.preview_statistics(ctx, value, **cc, skill=policy)
            gaps = await build_gap_offers(anchor, snapshot, gap_coverage(anchor, []), compile_context, compile_gap)
            if any('stored' in o for o in gaps):
                offers = [o for o in offers if o['kind']!='suggestion']+[o for o in gaps if 'stored' in o]
            observation.compiled(anchor)
            index = turn.tool('publish_statistics')
            try:
                _, parts = await publish_reading(ports, request, ctx, anchor, offers+choice_offers,
                    compile_context, turn=turn, parent_ref=parent_ref, question=question, explanations=explanations)
            except BaseException:
                turn.tool_result(index, 'failed')
                raise
            turn.tool_result(index, 'completed')
            for update in parts:
                yield capture(update)
            status, reason = 'needs_input', 'awaiting_choice'
        else:
            if skill_run.skill.id == 'refusal':
                raise TurnFailure('INVALID_MODEL_OUTPUT', 'Refusal may offer checked choices only.')
            # Navigation and question options are previews. Only the selected
            # executable Ask freezes this run's immutable evidence manifest.
            offers = await build_offers(frozen.pipeline, compile_value, snapshot=frozen.snapshot, context=compile_context)
            check_stage = 'persisted_pipeline_identity'
            accepted = await ports.compile_statistics(ctx, frozen.pipeline.ask, **compile_context, skill=policy)
            if accepted.pipeline.sha256 != frozen.pipeline.sha256:
                raise TurnFailure('CHECK_FAILED:persisted_pipeline_identity:preview_mismatch', 'The accepted reading changed after its checked preview.')
            frozen = accepted
            from railway_engine.ask.requirements import check_requested
            if request.get('action') is None and not partial_reason:
                check_stage = 'requested_outputs'
                check_requested(frozen.pipeline.ask, pipeline=frozen.pipeline)
                observation.record['checks'].append(dict(id='requested_outputs', passed=True, evidence_refs=[frozen.pipeline.sha256]))
            if gap_proof:
                from .gap_offers import recheck_gap_offer
                try:
                    recheck_gap_offer(gap_proof, frozen)
                except ValueError as exc:
                    raise TurnFailure('STALE_VERSION', str(exc)) from None
            check_stage = 'execute_statistics'
            stored = await ports.execute_statistics(ctx, frozen)
            check_stage = 'publish_statistics'
            answer = await ports.dispatch('publish_statistics', publisher.publish_statistics, ctx, frozen, stored, turn=turn)
            if qualification:
                answer['limitations'].append(qualification)
            from .summary import summarize
            check_stage = 'summary'
            answer['summary'] = await summarize(ports, ctx, answer, publisher.results, turn=turn,
                                               chip=request.get('action') is not None)
            if not_held:
                from .not_held import alternatives as held_alternatives, coverage_answer
                _, held, _ = await held_alternatives(ports, ctx, not_held, compile_context, policy)
                disclosure = coverage_answer(not_held, held)
                answer.update(status='partial', unheld_measure=not_held)
                answer['coverage'].extend(disclosure['coverage'])
                answer['limitations'].extend(disclosure['limitations'])
            from .gap_offers import build_gap_offers, saved_replay
            async def compile_gap(value, cc):
                return await ports.preview_statistics(ctx, value, **cc, skill=policy)
            gaps = await build_gap_offers(frozen.pipeline, frozen.snapshot, answer['coverage'], compile_context, compile_gap)
            web_gap = next((o for o in gaps if o['gap']['kind'] == 'web_discovery'), None)
            if web_gap and web_gap.get('coverage'):
                answer['coverage'].append(web_gap['coverage'])
            if gaps:
                offers = [o for o in offers if o['kind'] != 'suggestion'] + [o for o in gaps if 'stored' in o]
            linked = None
            if gap_proof and gap_proof['gap_offer']['kind'] == 'separate_source':
                saved = gap_proof['gap_offer']
                back = await compile_gap(saved['parent_ask'], saved['parent_context'])
                metadata = deepcopy(saved['metadata']) | dict(kind='return', label='Return to the original reading',
                    consequence='Open the original publisher and scope again, preserving the separate source view.')
                back_offer = saved_replay(frozen.pipeline, back, saved['parent_ask'], saved['parent_context'], metadata,
                                         parent_context=compile_context)
                offers = [back_offer] + [o for o in offers if o['kind'] != 'suggestion']
                linked = dict(parent_ref=parent_ref, publisher=saved['metadata']['publisher'], definition=saved['metadata']['definition'])
                note = (saved['metadata']['publisher']+': '+saved['metadata']['definition']+
                    ' Shown separately; no values are spliced or calculated across sources.')
                answer['limitations'].extend(note[i:i+200] for i in range(0,len(note),200))
            observation.executed(publisher.results)
            observation.record['checks'].extend([
                dict(id='persisted_pipeline_identity', passed=True, evidence_refs=[r['handle'] for r in publisher.results]),
                dict(id='answer_schema', passed=True, evidence_refs=[r['handle'] for r in publisher.results])])
            for update in publisher.events:
                emitted += 1
                yield capture(update)
            check_stage = 'reading_publication'
            _, parts = await publish_reading(ports, request, ctx, frozen.pipeline, offers, compile_context,
                turn=turn, parent_ref=parent_ref, focus_claim_ids=publisher.focus_claim_ids,
                answer=answer, fetch_handles=[r['handle'] for r in publisher.results],
                web_gap=web_gap if not not_held else None, linked=linked, not_held=not_held)
            for update in parts:
                yield capture(update)
            status, reason = answer['status'], 'PARTIAL_COVERAGE' if answer['status']=='partial' else 'answered'
            if not_held:
                reason = 'MEASURE_NOT_HELD'
            if partial_reason:
                status, reason = 'partial', ('NO_PROGRESS:'+partial_reason)[:120]
    except GeneratorExit:
        turn.cancel.set()
        reason, status = 'CANCELLED', 'cancelled'
        closing = True
        raise
    except (Exception, asyncio.CancelledError) as exc:
        detail = getattr(exc, 'failure_detail', None)
        if detail is not None:
            observation.failed_check('model_call', detail['exception_class']+': '+detail['message'])
        # Gateway diagnostics already log safe frames. A raw chained traceback
        # here can expose provider bodies and credentials even at DEBUG.
        logging.getLogger(__name__).debug('Statistics turn stopped: %s', type(exc).__name__)
        if isinstance(exc, asyncio.CancelledError):
            turn.cancel.set()
        reason = exc.code if isinstance(exc, (TurnFailure, CompileError)) else 'CANCELLED' if turn.cancel.is_set() else 'TIMEOUT' if isinstance(exc, TimeoutError) else 'CHECK_FAILED'
        if reason == 'APPROVAL_REQUIRED':
            for update in publisher.events[emitted:]:
                emitted += 1
                yield capture(update)
            terminal_emitted = True
            yield event('data-run', dict(status='awaiting_approval', finish_reason=reason,
                widget_ids=[], latency_ms=turn.elapsed_ms, first_widget_ms=None,
                spend_micros=turn.cost, budget='reserved' if turn.cost is None else 'settled'), 'r:')
            return
        from railway_engine.calculations import CalculationError
        if isinstance(exc, CalculationError):
            reason=exc.code if exc.code.startswith('CHECK_FAILED:') else 'CHECK_FAILED:'+check_stage+':'+exc.code
        if isinstance(exc, CompileError) or reason.startswith('CHECK_FAILED'):
            detail = str(exc) if isinstance(exc, (CompileError,TurnFailure,CalculationError)) else type(exc).__name__+' during '+check_stage
            check_name=reason.split(':')[1] if reason.startswith('CHECK_FAILED:') else check_stage
            observation.failed_check(check_name, detail, [r['handle'] for r in publisher.results])
            if record_guard := getattr(ports,'record_guard',None):
                await record_guard(context,'checked_answer','blocked')
            if reason=='CHECK_FAILED':
                reason='CHECK_FAILED:'+check_stage+':'+type(exc).__name__
            reason=reason[:120]
        if reason == 'TIMEOUT' and publisher.results:
            # Publication may have committed before optional work exhausted its
            # time. Retain its checked cells even if continuation offers failed.
            from .publication import answer_projection
            from .summary import summarize
            answer = answer or answer_projection(frozen.pipeline, publisher.results, publisher.widgets, status='partial')[0]
            answer['summary'] = await summarize(ports, ctx, answer, publisher.results, turn=turn, chip=True)
            answer['limitations'].append('Time ran out for further refinement. These results and their summary have been checked.')
            answer['status'] = 'partial'
            reason = 'BUDGET_REACHED'
        status = 'cancelled' if reason=='CANCELLED' else 'partial' if publisher.widgets else 'failed' if reason in (
            'MODEL_UNAVAILABLE','MODEL_UNQUALIFIED','CONFIGURATION_MISSING','USAGE_UNKNOWN','TOOL_UNAVAILABLE','STORAGE_UNAVAILABLE','BUDGET_EXHAUSTED') else 'refused'
        for update in publisher.events[emitted:]:
            emitted += 1
            yield capture(update)
        if status == 'failed':
            label = ('The session model budget is used up.' if reason == 'BUDGET_EXHAUSTED' else
                'The analysis model is unavailable. Saved options do not need the model.'
                if reason in ('MODEL_UNAVAILABLE','MODEL_UNQUALIFIED','CONFIGURATION_MISSING') else
                'Model usage could not be confirmed. The turn stopped without another call.'
                if reason == 'USAGE_UNKNOWN' else 'The statistics service is unavailable. Please try again.')
            yield event('data-progress', dict(operation_id=run_id, tool_call_id=None, slot_id=None, stage='analysis',
                status='failed', label=label, elapsed_ms=turn.elapsed_ms,
                completed=None, total=None, placement=None), 'op:')
        limitation = statistics_limitation(reason, planning=True,
            unsupported=skill_run.skill.id == 'refusal' and not getattr(ports, 'statistics_limitation', None))
        if limitation and reason.startswith('NO_PROGRESS:REQUEST_COVERAGE'):
            limitation['code'] = 'NO_PROGRESS'
            if isinstance(exc,TurnFailure): limitation['message'] = str(exc)
        if answer is not None and reason == 'BUDGET_REACHED':
            status = 'partial'
            yield event('data-answer', answer, 'a:')
        elif limitation:
            yield event('data-answer', limitation_answer(limitation, status=status, widgets=publisher.widgets), 'a:')
        elif status in ('partial','refused'):
            from .service import local_answer
            text = str(exc) if isinstance(exc, TurnFailure) else 'The requested reading failed its checks. Please narrow the scope or choose a saved option.'
            yield event('data-answer', local_answer(status, 'budget_reached' if reason in ('TIMEOUT','BUDGET_REACHED') else None,
                                                   publisher.widgets, text[:200]), 'a:')
    finally:
        # A switched destination owns its checked cells. The primary's empty
        # publisher must not erase them while its generator unwinds.
        if publisher.results:
            observation.executed(publisher.results)
        for update in publisher.events[emitted:]:
            capture(update)
        if (terminal_emitted or closing) and owns_observation:
            observation.finish(reason, sink=ports.observe, complete=terminal_emitted)
    if not terminal_emitted:
        terminal = event('data-run', dict(status=status, finish_reason=reason,
            widget_ids=list(dict.fromkeys(ref['widget_id'] for ref in publisher.widgets)), latency_ms=turn.elapsed_ms,
            first_widget_ms=publisher.first_widget_ms, spend_micros=turn.cost,
            budget='reserved' if turn.cost is None else 'settled'), 'r:')
        if owns_observation:
            observation.finish(reason, sink=ports.observe, complete=True)
        yield terminal

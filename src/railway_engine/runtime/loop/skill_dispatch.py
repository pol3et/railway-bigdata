"""Existing non-statistical branches, called by the ordered skill selector."""
import time

from .ports import TurnFailure


async def edit(ports, request, context, cancel, deadline, skill_run, event, start):
    from .edit import run
    async for update in run(ports, request, context, cancel, deadline, skill_run=skill_run):
        yield update


async def document(ports, request, context, cancel, deadline, skill_run, event, start):
    from .document import run
    async for update in run(ports, request, context, cancel, deadline, skill_run=skill_run):
        yield update


async def project(ports, request, context, cancel, deadline, skill_run, event, start):
    from .project import run_project
    async for update in run_project(ports, request, context=context, cancel=cancel, deadline=deadline, skill_run=skill_run):
        yield update


async def capability(ports, request, context, cancel, deadline, skill_run, event, start):
    run_id = context['agent_run_id']
    available = skill_run.binder(await ports.catalogue(context))
    answer = skill_run.validator(available)
    limitation = getattr(ports, 'statistics_limitation', None)
    if limitation:
        answer.update(status='partial', limitation=limitation)
    yield event('data-answer', answer, 'a:'+run_id)
    yield event('data-run', dict(status=answer['status'], finish_reason=limitation['code'] if limitation else 'answered', widget_ids=[],
        latency_ms=int((time.monotonic()-start)*1000), first_widget_ms=None, spend_micros=0, budget='settled'), 'r:'+run_id)


async def sources(ports, request, context, cancel, deadline, skill_run, event, start):
    from .service import local_answer
    from .sources import source_data
    run_id = context['agent_run_id']
    yield event('data-progress', dict(operation_id=run_id, tool_call_id=None, slot_id=None, stage='evidence', status='running',
        label='Reading the selected saved sources', elapsed_ms=0, completed=None, total=None, placement=None), 'op:'+run_id)
    captures, lines, ref = await skill_run.binder(ports, request, context)
    for capture in captures:
        yield event('data-source', source_data(capture), 'ev:'+capture['evidence_id'])
    answer = local_answer('completed', None, [ref], '')
    answer.update(answer_type='coverage', limitations=lines)
    yield event('data-answer', answer, 'a:'+run_id)
    yield event('data-run', dict(status='completed', finish_reason='sources', widget_ids=[ref['widget_id']],
        latency_ms=int((time.monotonic()-start)*1000), first_widget_ms=None, spend_micros=0, budget='settled'), 'r:'+run_id)


async def explanation(ports, request, context, cancel, deadline, skill_run, event, start):
    from .explanation import run
    async for update in run(ports, request, context, cancel, deadline, skill_run, event, start):
        yield update


async def unavailable(ports, request, context, cancel, deadline, skill_run, event, start):
    raise TurnFailure('UNSUPPORTED_FEATURE', skill_run.skill.manifest['refusal_text'])
    yield


DISPATCH = dict(edit=edit, document=document, project=project, capability=capability,
                sources=sources, explanation=explanation, unavailable=unavailable)

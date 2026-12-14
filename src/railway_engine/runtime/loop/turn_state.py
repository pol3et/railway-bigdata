"""One host-owned budget and sequence allocator for the whole statistics turn."""
from copy import deepcopy
import asyncio
import time

from .ports import TurnFailure


async def join_stopped(pending):
    """Drain stopped work even when the owning task is cancelled repeatedly."""
    while True:
        try:
            await asyncio.shield(pending)
        except asyncio.CancelledError:
            if not pending.cancelled():
                continue
        except Exception:
            pass
        break


class TurnState:
    def __init__(self, *, deadline, cancel, clock=time.monotonic, model_limit=6, tool_limit=8):
        self.clock, self.cancel = clock, cancel
        self.started = clock()
        self.deadline = min(deadline, self.started + 45)
        self.models, self.tools = [], []
        self.repairs = self.switches = self._sequence = self._record_sequence = 0
        self.cost = 0
        self.model_limit, self.tool_limit = model_limit, tool_limit
        self.summary_reserved = False
        self.model_durations = []
        self.model_failure = None

    def model_fits(self, phase):
        """Leave execution/receipt time after an optional provider call.

        Floors cover a cold provider; recent turn measurements can only raise
        the estimate. They are scheduling estimates, never monetary receipts.
        """
        self.check()
        samples = [seconds for label, seconds in self.model_durations
                   if phase == 'final' or label == phase or (phase == 'repair' and label == 'plan')]
        expected = max([3 if phase == 'final' else 10, *(s * 1.25 for s in samples)])
        reserve = 8 if phase == 'final' else 12
        remaining = self.deadline-self.clock()
        if phase == 'final':
            # The five-second gateway deadline also pays for admission and
            # receipt work. Earlier phases measure the same provider/host.
            # Gateway reserves a quarter of a short dispatch for accounting;
            # reserve another second for admission before provider generation.
            allowance = max(0, min(5, remaining-reserve) - 1) * .75
            return expected <= allowance
        return remaining > expected+reserve

    def reserve_summary(self):
        self.summary_reserved = True

    def narrow_limits(self, models, tools):
        self.model_limit = min(self.model_limit, models)
        self.tool_limit = min(self.tool_limit, tools)

    @property
    def elapsed_ms(self):
        return max(0, int((self.clock() - self.started) * 1000))

    def check(self, reserve=0):
        if self.cancel.is_set():
            raise TurnFailure('CANCELLED', 'The turn was cancelled.')
        if self.clock() >= self.deadline - reserve:
            raise TurnFailure('TIMEOUT', 'The turn deadline was reached.')

    def model(self, phase):
        self.check()
        limit = self.model_limit - int(self.summary_reserved and phase != 'final')
        if len(self.models) >= limit or (phase == 'repair' and self.repairs >= 2):
            raise TurnFailure('BUDGET_REACHED', 'The model-call limit was reached.')
        if phase == 'repair':
            self.repairs += 1
        self.models.append(dict(phase=phase, attempt_id=None, dispatched=True))
        return len(self.models) - 1

    def receipt(self, index, reply):
        reply = reply if isinstance(reply, dict) else {}
        row = self.models[index]
        row['attempt_id'] = reply.get('attempt_id') or reply.get('model_attempt_id') or reply.get('unresolved_attempt_id')
        charge = (reply.get('cost') or {}).get('settled')
        if charge is None:
            self.cost = None
        elif self.cost is not None:
            self.cost += charge

    def tool(self, name):
        self.check()
        if len(self.tools) >= self.tool_limit:
            raise TurnFailure('BUDGET_REACHED', 'The tool-call limit was reached.')
        ident = str(len(self.tools) + 1)
        self.tools.append(dict(id=ident, name=name, status='dispatched'))
        return len(self.tools)

    def tool_result(self, index, status):
        self.tools[index - 1]['status'] = status

    def switch(self, skill_id):
        self.check()
        if not skill_id or self.switches:
            raise TurnFailure('BUDGET_REACHED', 'Only one switch to the recorded second choice is allowed.')
        self.switches += 1

    def sequence(self):
        self._sequence += 1
        return self._sequence

    def record_sequence(self):
        self._record_sequence += 1
        return self._record_sequence

    def event(self, kind, data, part_id):
        result = dict(seq=self.sequence(), type=kind, data=deepcopy(data), part_id=part_id)
        self._failure_detail(result)
        return result

    def _failure_detail(self, event):
        if (event['type'] == 'data-run' and self.model_failure is not None
                and event['data']['finish_reason'] == self.model_failure[0]):
            event['data']['failure_detail'] = deepcopy(self.model_failure[1])

    def delegated_event(self, event, *, offset_ms=0):
        result = deepcopy(event)
        result['seq'] = self.sequence()
        if result['type'] == 'data-run':
            result['data'].update(latency_ms=self.elapsed_ms, spend_micros=self.cost,
                                  budget='reserved' if self.cost is None else 'settled')
            if result['data'].get('first_widget_ms') is not None:
                result['data']['first_widget_ms'] += offset_ms
        elif result['type'] == 'data-progress':
            result['data']['elapsed_ms'] += offset_ms
        self._failure_detail(result)
        return result


class BudgetedPorts:
    """Account at dispatch boundaries, including legacy handlers after a switch.

    The underlying gateway receives the same absolute deadline and cancellation
    token. Cancelling an await does not pretend its provider reservation settled.
    """
    def __init__(self, ports, turn):
        object.__setattr__(self, '_ports', ports)
        object.__setattr__(self, 'turn', turn)
        ports.deadline = min(getattr(ports, 'deadline', turn.deadline), turn.deadline)

    def __getattr__(self, key):
        value=getattr(self._ports, key)
        if key=='select_skill':
            # Preserve the optional attribution seam of executor-only doubles;
            # the real Ports always supplies the durable writer.
            async def select_skill(ctx, skill_run):
                return await self.bounded(value, ctx, skill_run)
            return select_skill
        return value

    def __setattr__(self, key, value):
        if key == 'deadline':
            value = min(value, self.turn.deadline)
        setattr(self._ports, key, value)

    def check(self, reserve=0):
        self.turn.check(reserve)
        self._ports.check(reserve)

    async def bounded(self, call, *args, _committed=False, **kwargs):
        self.check()
        pending = asyncio.create_task(call(*args, **kwargs))
        cancelled = asyncio.create_task(self.turn.cancel.wait())
        try:
            remaining = max(0, self.turn.deadline - self.turn.clock())
            done, _ = await asyncio.wait((pending, cancelled), timeout=remaining,
                                         return_when=asyncio.FIRST_COMPLETED)
            if not (_committed and pending.done() and not pending.cancelled() and pending.exception() is None):
                self.turn.check()
            if not done:
                raise TurnFailure('TIMEOUT', 'The turn deadline was reached.')
            return await pending
        finally:
            for task in (pending, cancelled):
                if not task.done():
                    task.cancel()
            await join_stopped(asyncio.gather(pending, cancelled, return_exceptions=True))

    async def complete(self, messages, tools, ctx, step, *, phase=None, tool_choice=None):
        label = phase or ('final' if len(tools)==1 and tools[0]['name']=='final_answer' else 'execute')
        observation = getattr(self._ports, 'turn_observation', None) if phase is None else None
        catalogue = await self.planning_context(ctx) if observation is not None else None
        started = self.turn.elapsed_ms
        index = self.turn.model(label)
        kwargs = {}
        if phase is not None:
            kwargs['phase'] = phase
        if tool_choice is not None:
            kwargs['tool_choice'] = tool_choice
        receipt = None
        def legacy_phase(reply, error=None):
            if observation is None:
                return
            reply=reply or {}
            observation.record['phases'].append(dict(phase=label,attempt=index+1,
                tool_name=(reply.get('tool_call') or {}).get('name',''),
                model_attempt_id=self.turn.models[index]['attempt_id'],lookup_sha256=catalogue.lookup_sha256,
                snapshot_sha256=observation.record['pins']['snapshot'],pipeline_sha256=None,
                rule_digest=self._ports.skill_run.selection.registry_digest,
                accepted=False,violation_codes=[getattr(error,'code','CHECK_FAILED')] if error else [],
                elapsed_ms=self.turn.elapsed_ms-started,cost_micro_usd=(reply.get('cost') or {}).get('settled')))
        async def complete_once():
            nonlocal receipt
            try:
                receipt = await self._ports.complete(messages, tools, ctx, index, **kwargs)
            except BaseException as exc:
                receipt = getattr(exc,'model_receipt',None) or dict(model_attempt_id=getattr(exc, 'model_attempt_id', None),
                               unresolved_attempt_id=getattr(exc, 'unresolved_attempt_id', None),
                               cost=getattr(exc, 'model_cost', {}))
                raise
            return receipt
        try:
            reply = await self.bounded(complete_once)
        except BaseException as exc:
            # Delivery may lose to cancellation/deadline after settlement. The
            # bounded await joins the provider task, so retain its final receipt.
            self.turn.receipt(index, receipt if receipt is not None else dict(
                model_attempt_id=getattr(exc, 'model_attempt_id', None),
                unresolved_attempt_id=getattr(exc, 'unresolved_attempt_id', None),
                cost=getattr(exc, 'model_cost', {})))
            if getattr(exc, 'failure_detail', None) is not None:
                self.turn.model_failure = (exc.code, deepcopy(exc.failure_detail))
            if isinstance(receipt,dict):
                # A deadline/cancel exception can replace the provider result;
                # phase observers still need the joined provider's receipt.
                exc.model_attempt_id=self.turn.models[index]['attempt_id']
                exc.model_cost=receipt.get('cost')
                exc.unresolved_attempt_id=receipt.get('unresolved_attempt_id')
            legacy_phase(receipt,exc)
            raise
        finally:
            self.turn.model_durations.append((label, max(0, self.turn.elapsed_ms-started)/1000))
        self.turn.receipt(index, reply)
        legacy_phase(reply)
        if not isinstance(reply, dict):
            raise TurnFailure('INVALID_MODEL_OUTPUT','The model returned no structured receipt.')
        return reply

    async def record(self, ctx, seq, name, arguments):
        return await self.bounded(self._ports.record, ctx, self.turn.record_sequence(), name, arguments)

    async def dispatch(self, name, function, *args, **kwargs):
        index = self.turn.tool(name)
        try:
            result = await self.bounded(function, *args,
                _committed=name in ('step_rescale','step_append','widget_annotate','widget_reconfigure','widget_undo'),**kwargs)
        except BaseException:
            self.turn.tool_result(index, 'failed')
            raise
        self.turn.tool_result(index, 'completed')
        return result

    async def tool(self, name, arguments, ctx):
        return await self.dispatch(name, self._ports.tool, name, arguments, ctx)

    async def catalogue_lookup(self, ctx, name, arguments):
        return await self.dispatch(name, self._ports.catalogue_lookup, ctx, name, arguments)

    async def planning_context(self, ctx):
        return await self.bounded(self._ports.planning_context, ctx)

    async def routing_availability(self, ctx):
        return await self.bounded(self._ports.routing_availability, ctx)

    async def catalogue(self, ctx):
        return await self.bounded(self._ports.catalogue, ctx)

    async def preview_statistics(self, ctx, *args, **kwargs):
        return await self.bounded(self._ports.preview_statistics, ctx, *args, **kwargs)

    async def compile_statistics(self, ctx, *args, **kwargs):
        return await self.bounded(self._ports.compile_statistics, ctx, *args, **kwargs)

    async def execute_statistics(self, ctx, frozen):
        return await self.dispatch('execute_statistics', self._ports.execute_statistics, ctx, frozen)

    async def direct_undo(self, ctx, widget_id, scope):
        return await self.dispatch('widget_undo', self._ports.direct_undo, ctx, widget_id, scope)

    async def freeze(self, *args, **kwargs):
        return await self.dispatch('freeze', self._ports.freeze, *args, **kwargs)

    async def freeze_explanation(self, *args, **kwargs):
        return await self.dispatch('freeze_explanation', self._ports.freeze_explanation, *args, **kwargs)

    async def freeze_project(self, *args, **kwargs):
        return await self.dispatch('freeze_project', self._ports.freeze_project, *args, **kwargs)

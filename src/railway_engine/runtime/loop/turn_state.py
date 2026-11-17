"""One host-owned budget and sequence allocator for the whole statistics turn."""
from copy import deepcopy
import time

from .ports import TurnFailure


class TurnState:
    def __init__(self, *, deadline, cancel, clock=time.monotonic):
        self.clock, self.cancel = clock, cancel
        self.started = clock()
        self.deadline = min(deadline, self.started + 45)
        self.models, self.tools = [], []
        self.repairs = self.switches = self._sequence = self._record_sequence = 0
        self.cost = 0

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
        if len(self.models) >= 6 or (phase == 'repair' and self.repairs >= 2):
            raise TurnFailure('BUDGET_REACHED', 'The model-call limit was reached.')
        if phase == 'repair':
            self.repairs += 1
        self.models.append(dict(phase=phase, attempt_id=None, dispatched=True))
        return len(self.models) - 1

    def receipt(self, index, reply):
        row = self.models[index]
        row['attempt_id'] = reply.get('attempt_id') or reply.get('model_attempt_id') or reply.get('unresolved_attempt_id')
        charge = reply.get('cost', {}).get('settled')
        if charge is None:
            self.cost = None
        elif self.cost is not None:
            self.cost += charge

    def tool(self, name):
        self.check()
        if len(self.tools) >= 8:
            raise TurnFailure('BUDGET_REACHED', 'The tool-call limit was reached.')
        ident = str(len(self.tools) + 1)
        self.tools.append(dict(id=ident, name=name, status='dispatched'))
        return len(self.tools)

    def tool_result(self, index, status):
        self.tools[index - 1]['status'] = status

    def switch(self, skill_id):
        self.check()
        if skill_id != 'widget-edit' or self.switches:
            raise TurnFailure('BUDGET_REACHED', 'Only one switch to widget editing is allowed.')
        self.switches += 1

    def sequence(self):
        self._sequence += 1
        return self._sequence

    def record_sequence(self):
        self._record_sequence += 1
        return self._record_sequence

    def event(self, kind, data, part_id):
        return dict(seq=self.sequence(), type=kind, data=deepcopy(data), part_id=part_id)

    def delegated_event(self, event):
        result = deepcopy(event)
        result['seq'] = self.sequence()
        if result['type'] == 'data-run':
            result['data'].update(latency_ms=self.elapsed_ms, spend_micros=self.cost,
                                  budget='reserved' if self.cost is None else 'settled')
        return result

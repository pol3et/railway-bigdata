"""Opt-in hosted boundary. Factory supplies a qualified Gateway and wave-2 skill.

No credential files are inspected here. All paid calls stay on Gateway's atomic
Postgres admission path; authoritative receipts are read through the factory's
ledger reader, including failed attempts. Limits only tighten existing caps.
"""
from copy import deepcopy
import json

from railway_engine.models.settings import Settings
from .bank import ROOT
from .runner import Observation


def config():
    return json.loads((ROOT/'config/eval/hosted.json').read_text())


def evaluation_settings(original):
    data = deepcopy(original.data)
    limits = config()
    role = data['roles']['eval.case']
    role.update(calls_per_day=limits['calls_per_day'], concurrency=limits['concurrency'],
                max_output_tokens=limits['max_output_tokens'], cap_micro_usd=limits['scope_cap_micro_usd'])
    if not data['version'].endswith('.agentic-eval-1'):
        data['version'] += '.agentic-eval-1'
    return Settings(data)


class HostedArm:
    name = 'hosted'

    def __init__(self, gateway, skill, read_ledger, *, enabled=False):
        limits = config()
        if not enabled:
            raise ValueError('hosted evaluation must be explicitly enabled')
        p = gateway.profile
        if p.name != 'hosted' or p.model_id != limits['model'] or p.reasoning_effort != 'low':
            raise ValueError('hosted smoke requires gpt-6-luna low')
        self.gateway, self.skill, self.read_ledger = gateway, skill, read_ledger
        self.limits = limits
        gateway.settings = evaluation_settings(gateway.settings)
        existing = gateway.budget_limits
        gateway.budget_limits = dict(budget_scope=limits['budget_scope'],
            run_cap_micro_usd=min(existing.get('run_cap_micro_usd',limits['run_cap_micro_usd']),limits['run_cap_micro_usd']),
            scope_cap_micro_usd=min(existing.get('scope_cap_micro_usd',limits['scope_cap_micro_usd']),limits['scope_cap_micro_usd']))
        self.unresolved = False

    def evaluate(self, request):
        if self.unresolved:
            raise ValueError('unresolved ledger receipts; reconcile before another call')
        attempts = []
        outer = self

        class EvaluationModel:
            calls = 0

            def complete(self, messages, tools, output_schema, run_ref):
                if self.calls >= outer.limits['max_calls_per_turn']:
                    raise ValueError('evaluation model call limit')
                self.calls += 1
                try:
                    result = outer.gateway.complete('eval.case',messages,tools,output_schema,None,
                        run_ref,'batch',prompt_version='agentic-eval/1')
                except Exception as exc:
                    aid = getattr(exc,'model_attempt_id',None) or getattr(exc,'unresolved_attempt_id',None)
                    if aid:
                        attempts.append(str(aid))
                    raise
                attempts.append(str(result['attempt_id']))
                return result

        try:
            observed = self.skill(request, EvaluationModel())
            if not isinstance(observed, Observation):
                raise ValueError('skill must return Observation')
        except Exception as exc:
            # Do not expose exception text: adapters can contain request details.
            observed = Observation(error=type(exc).__name__)
        rows = self.read_ledger(attempts) if attempts else []
        if {r['attempt_id'] for r in rows} != set(attempts) or len(rows) != len(set(attempts)):
            observed.ledger_complete = False
        else:
            observed.ledger_complete = all(r['settled_micro_usd'] is not None for r in rows)
        observed.ledger = rows
        self.unresolved = not observed.ledger_complete
        return observed

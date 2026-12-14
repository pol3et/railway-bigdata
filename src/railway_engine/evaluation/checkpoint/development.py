"""Synthetic rehearsal of the real arms, isolated from final admission.

No source question is understood by this transport. It always selects refusal;
results establish protocol coverage, never model answer quality. Actual gateway
receipts, SQL tools, resets and the existing checkpoint journals are retained.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import uuid4
from unittest.mock import patch

from psycopg.types.json import Jsonb
from railway_engine.review import digest
from .runtime_adapter import EngineStore
from .runner import atomic
from .reset import reset_state


class CorpusStore(EngineStore):
    """Select a registered immutable corpus before the original host verifies it."""
    def start_run(self, context, row, question):
        from .bindings import contextual_question, verified_input_contexts
        prior=verified_input_contexts(self.suite).get(row.get('case_id'))
        if prior:
            row['public_input_context']=dict(prior)
            question=contextual_question(question,prior)
        context, request = super().start_run(context,row,question)
        if 'case_id' in row:
            with self.eval.transaction():
                self.stream_lease = self.eval.execute('SELECT eval.attach_stream_trial(%s,%s)',
                    (Jsonb(context),Jsonb(request))).fetchone()[0]
        return context,request

    async def finish(self, context, row, events):
        result = await super().finish(context,row,events)
        with self.eval.transaction():
            self.eval.execute('SELECT eval.close_stream_trial(%s)',(Jsonb(context),))
        return result

    def select_corpus(self, row):
        registry = self.suite.get('corpora', {digest(self.suite['corpus']): self.suite['corpus']})
        selected = registry[row['corpus_sha256']]
        if digest(selected) != row['corpus_sha256']:
            raise ValueError('changed registered corpus')
        self.suite['corpus'] = selected
        self.entries = {e['record_id'] or e['passage_id']: e for e in selected['entries']}

    async def begin(self, row, question, state):
        self.select_corpus(row)
        return await super().begin(row, question, state)


class DevelopmentStore(CorpusStore):
    def prepare(self, suite, schedule):
        super().prepare(suite, schedule)
        atomic(self.directory/'development.json', dict(profile='scripted', final_gate=False,
            transport='constant-refusal/1', quality_evidence=False))

    def expose(self, case, kind, ref, row):
        # This source text reaches only the synthetic transport. Its audit is
        # explicit and separate from actual system exposure of sealed cases.
        self.append('development-exposure.jsonl', dict(case_id=case['case_id'],
            case_version=case['case_version'], kind=kind, run_id=ref, profile='scripted'))
        if kind == 'evaluation_run':
            self.exposure_receipts[ref] = 'development:'+ref

    async def begin(self, row, question, state):
        self.select_corpus(row)
        self.current_state = state
        with self.evidence.transaction():
            current = self.evidence.execute('SELECT eval.snapshot(%s::uuid[])', (list(self.entries),)).fetchone()[0]
        if current['entries'] != self.suite['corpus']['entries'] or current['catalogue_ids'] != self.suite['corpus']['catalogue_ids']:
            raise ValueError('frozen corpus differs from restored evaluation database')
        case = next(c for c in self.suite['cases'] if c['case_id'] == row['case_id'])
        trial = {k:row[k] for k in ('experiment_id','case_id','case_version','arm','repeat','run_id',
            'config_sha256','corpus_sha256','start_state_sha256')}
        trial['case_sha256'] = digest(case)
        with self.eval.transaction():
            receipt = self.eval.execute('SELECT eval.claim_development_trial(%s,%s)',
                (Jsonb(dict(workspace_id=self.workspace_id, user_id=self.actor_id)), Jsonb(trial))).fetchone()[0]
        if not receipt['admitted']:
            raise ValueError('development trial already admitted')
        self._row = row
        self.start_snapshots = []
        self.retrieved_passage_ids = None
        context, selection, self.aliases = await reset_state(self, state, corpus=self.suite['corpus'])
        context, request = self.start_run(context, row, question)
        request['selection'] = selection
        return context, request


@dataclass(frozen=True)
class DevelopmentOptions:
    qualification_path: object
    request_namespace: str
    budget_limits: dict
    evaluation_settings: object
    profile_name: str = 'scripted'
    role_override: str = 'eval.case'
    priority_override: str = 'batch'


def refusal():
    return dict(status='refused', reason=None, answer_type='refusal', claims=[], verdicts=[],
        coverage=[], widget_refs=[], limitations=[], question=None, next_actions=[])


class SyntheticTransport:
    def __call__(self, profile, payload, **bounds):
        if profile.provider != 'scripted-test' or profile.model_id != 'scripted-test':
            raise ValueError('synthetic transport cannot consume a live profile')
        definitions = {t.get('name', (t.get('function') or {}).get('name')): t for t in payload.get('tools', [])}
        if 'route_decision' in definitions:
            name, args = 'route_decision', dict(skill_id='refusal', second_choice=None, lookups=[])
        elif 'decline' in definitions:
            name, args = 'decline', dict(reason='Synthetic protocol rehearsal; no semantic answer attempted.', alternatives=[])
        elif 'final_answer' in definitions:
            name, args = 'final_answer', refusal()
        else:
            raise ValueError('unsupported synthetic protocol step')
        return dict(tool_call=dict(name=name, arguments=args, call_id=uuid4().hex), output=None,
            usage=dict(input=1, output=1, cached=0, cache_write=0, reasoning=0),
            provider_request_id='synthetic-'+uuid4().hex, ttft=0)


@contextmanager
def synthetic_transport():
    from railway_engine.models import Gateway
    class SyntheticGateway(Gateway):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs, transport=SyntheticTransport())
    with patch('railway_engine.runtime.loop.ports.Gateway', SyntheticGateway):
        yield

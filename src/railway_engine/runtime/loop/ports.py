"""Real database/MCP/model ports, with one cancellation/deadline per turn."""
import asyncio
from copy import deepcopy
from contextlib import asynccontextmanager
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import time

import httpx
import psycopg
from psycopg.types.json import Jsonb

from railway_engine.calculations.contracts import validator
from railway_engine.ask.observations import ObservationCallback, ObservationSink
from railway_engine.contracts.generated import TurnObservation
from railway_engine.db.serving import ServingStore
from railway_engine.models import Gateway, PostgresLedger, Profile, load_settings
from railway_engine.tools.evidence.snapshot import freeze, load, guard, resume, require_result
from railway_engine.tools.evidence.trial import active as trial_evidence_active, deliver
from railway_engine.widgets.versions import WidgetVersions
from railway_engine.tools.workspace.service import WorkspaceTools
from railway_engine.widgets.versions.storage import read_complete
from .host import ModelStorage
from .policy import isolate_sources
from railway_engine.models.settings import budget_limits_from_environment
from railway_engine.models.settings import Settings
from railway_engine.models.composition import resolve_profile, selected_profile_name, scripted_profile

ROOT=Path(__file__).resolve().parents[4]


@dataclass(frozen=True)
class ModelOptions:
    profile_name: str
    qualification_path: Path
    budget_limits: dict
    request_namespace: str
    evaluation_settings: Settings | None = None
    role_override: Literal['eval.case'] | None = None
    priority_override: Literal['batch'] | None = None

    def __post_init__(self):
        if self.profile_name not in ('hosted','course') or not self.request_namespace:
            raise ValueError('explicit model profile and request namespace required')
        overrides = (self.role_override, self.priority_override)
        if overrides not in ((None, None), ('eval.case', 'batch')):
            raise ValueError('Evaluation overrides require eval.case and batch together')
        if self.role_override is not None and not isinstance(self.evaluation_settings, Settings):
            raise ValueError('Evaluation overrides require explicit settings')
        if self.evaluation_settings is not None and overrides != ('eval.case', 'batch'):
            raise ValueError('Evaluation settings require explicit role and priority')
        object.__setattr__(self,'budget_limits',MappingProxyType(dict(self.budget_limits)))


class TurnFailure(RuntimeError):
    def __init__(self, code, message, retryable=False, *, unresolved_attempt_id=None,
                 model_attempt_id=None, model_cost=None, failure_detail=None):
        self.code,self.retryable=code,retryable
        self.unresolved_attempt_id=unresolved_attempt_id
        self.model_attempt_id,self.model_cost=model_attempt_id,model_cost
        self.failure_detail = dict(failure_detail) if failure_detail is not None else None
        super().__init__(message)


class Ports:
    def __init__(self, api, evidence, workspace, gateway, *, evidence_url, workspace_url, cancel, deadline, model_options=None,
                 observation_sink: ObservationCallback | None = None):
        self.api,self.evidence,self.workspace,self.gateway=api,evidence,workspace,gateway
        self.evidence_url,self.workspace_url=evidence_url,workspace_url
        self.cancel,self.deadline=cancel,deadline
        self.expires_at=(datetime.now(UTC)+timedelta(seconds=max(0,deadline-time.monotonic()))).isoformat()
        self.model_options=model_options
        self.manifest_handle=None
        self.manifest=None
        self.skill_run=None
        self.defer_model=False
        self.narration_fits = None
        self.observation_sink = ObservationSink(observation_sink)
        self._catalogue_turn = None
        self._planning_identity = None
        self.guard_receipts = []

    def observe(self, record: TurnObservation) -> None:
        record = deepcopy(record)
        record['checks'].extend(dict(id='guard:'+g['name'],passed=g['outcome']=='applied',
            reason=g['outcome'],evidence_refs=[]) for g in self.guard_receipts)
        self.observation_sink(record)

    async def record_guard(self, ctx, name, outcome):
        receipt = dict(name=name,outcome=outcome)
        if receipt in self.guard_receipts:
            return
        if self.api is not None:
            def write(connection, context, *, expires_at, cancel):
                with connection.transaction():
                    guard(connection,context,expires_at)
                    ServingStore(connection)._call('conv.record_answer_guard',context,name,outcome)
            try:
                await self._statistics_call(write,self.api,ctx)
            except TurnFailure:
                # Optional diagnostics cannot replace an already checked refusal
                # or discard the model's paid receipt during finalization.
                if outcome != 'blocked':
                    raise
        self.guard_receipts.append(receipt)

    async def _statistics_call(self, fn, *args, **kwargs):
        from railway_engine.calculations import CalculationError
        self.check()
        pending = asyncio.create_task(asyncio.to_thread(fn, *args, expires_at=self.expires_at, cancel=self.cancel, **kwargs))
        try:
            return await asyncio.shield(pending)
        except asyncio.CancelledError:
            # Cancelling an await does not stop a worker thread. Signal the
            # transaction guard and join rollback before its connection closes.
            self.cancel.set()
            while True:
                try:
                    await asyncio.shield(pending)
                except asyncio.CancelledError:
                    if not pending.cancelled():
                        continue
                except Exception:
                    pass
                break
            raise
        except CalculationError as exc:
            message='The requested evidence exceeds its bounds; narrow the request.' if exc.code=='ROW_LIMIT_EXCEEDED' else str(exc)
            raise TurnFailure(exc.code,message) from None
        except TimeoutError:
            raise TurnFailure('CANCELLED' if self.cancel.is_set() else 'TIMEOUT', 'The statistics turn stopped or was cancelled.') from None
        except psycopg.Error as exc:
            if exc.sqlstate == '54000':
                raise TurnFailure('ROW_LIMIT_EXCEEDED', 'The requested evidence exceeds its bounds; narrow the request.') from None
            if exc.sqlstate in ('57014','55P03'):
                raise TurnFailure('CANCELLED' if self.cancel.is_set() else 'TIMEOUT', 'Statistics preparation stopped.') from None
            if exc.sqlstate == '42501':
                raise TurnFailure('SCOPE_MISMATCH', 'Task evidence scope refused.') from None
            raise TurnFailure('TOOL_UNAVAILABLE', 'The statistics database is unavailable.') from None

    async def planning_context(self, ctx):
        from copy import deepcopy
        from railway_engine.ask.runtime import planning_context
        identity = tuple(ctx.get(k) for k in ('workspace_id','user_id','conversation_id','agent_run_id','task_id','source_asof','system_asof'))
        self.check()
        if self._catalogue_turn is None:
            self._catalogue_turn = await self._statistics_call(planning_context, self.evidence, ctx)
            self._planning_identity = identity
        if self._planning_identity != identity:
            raise TurnFailure('SCOPE_MISMATCH', 'The catalogue belongs to another turn.')
        return deepcopy(self._catalogue_turn)

    async def catalogue_lookup(self, ctx, name, arguments):
        from railway_engine.ask.runtime import catalogue_lookup
        turn = await self.planning_context(ctx)
        return await self._statistics_call(catalogue_lookup, self.evidence, ctx, turn, name, arguments)

    async def preview_statistics(self, ctx, ask, *, question, trusted_context, skill):
        from railway_engine.ask.runtime import preview_statistics
        from railway_engine.ask.compile import validate_proposal
        validate_proposal(ask)
        if self.skill_run is not None:
            from railway_engine.rules.types import SkillPolicy
            bundle = self.skill_run.skill
            if bundle.id == 'refusal':
                # Refusal can preview checked destination choices, never freeze
                # or execute a statistics pipeline under its own empty policy.
                from railway_engine.skills.registry import default_registry
                bundle = default_registry().active['statistics']
            expected = SkillPolicy(bundle.id, bundle.version, tuple(bundle.operations), tuple(bundle.rules), bundle.pins_sha256)
            if skill != expected:
                raise TurnFailure('INVALID_ARGUMENT', 'Statistics policy differs from the selected skill.')
        turn = await self.planning_context(ctx)
        return await self._statistics_call(preview_statistics, self.evidence, ctx, turn, ask,
            question=question, trusted_context=trusted_context, skill=skill)

    async def compile_statistics(self, ctx, ask, *, question, trusted_context, skill):
        from railway_engine.ask.runtime import compile_statistics
        from railway_engine.ask.compile import validate_proposal
        validate_proposal(ask)
        if self.skill_run is not None:
            from railway_engine.rules.types import SkillPolicy
            bundle = self.skill_run.skill
            expected = SkillPolicy(bundle.id, bundle.version, tuple(bundle.operations), tuple(bundle.rules), bundle.pins_sha256)
            if skill != expected:
                raise TurnFailure('INVALID_ARGUMENT', 'Statistics policy differs from the selected skill.')
        turn = await self.planning_context(ctx)
        def prepare(*args, **kwargs):
            frozen = compile_statistics(*args, **kwargs)
            self.check()
            manifest = load(self.evidence, ctx, frozen.manifest_handle)
            self.check()
            return frozen, manifest
        frozen, manifest = await self._statistics_call(prepare, self.evidence, ctx, turn, ask,
            question=question, trusted_context=trusted_context, skill=skill)
        self.manifest_handle = frozen.manifest_handle
        self.manifest = manifest
        return frozen

    async def execute_statistics(self, ctx, frozen):
        from railway_engine.ask.storage import execute_statistics
        from dataclasses import asdict, replace
        await self.planning_context(ctx)
        result = await self._statistics_call(execute_statistics, self.evidence, ctx, frozen)
        if not trial_evidence_active(ctx):
            return result
        value = asdict(result)
        delivered = deliver('statistics', 'execute_statistics', value, ctx)
        return result if delivered is value else replace(result, answer=delivered['answer'])

    @property
    def explanation_model_enabled(self):
        if self.defer_model:
            return (self.model_options.profile_name if self.model_options else
                    os.environ.get('RAIL_MODEL_PROFILE', 'hosted' if os.environ.get('RAIL_HOSTED_ENV_FILE') else 'scripted')) == 'hosted'
        profile = getattr(self.gateway, 'profile', None)
        return (profile is not None and profile.name == 'hosted'
                and profile.model_id == 'gpt-6-luna' and profile.reasoning_effort == 'low')

    async def select_skill(self, ctx, skill_run):
        """Persist the checked route before binding any executor, using the scoped writer."""
        def write(connection, context, *, expires_at, cancel):
            with connection.transaction():
                guard(connection,context,expires_at)
                self.check()
                result=connection.execute('SELECT conv.record_skill_selection(%s,%s)',
                    (Jsonb(ctx),Jsonb(skill_run.record()))).fetchone()[0]
                self.check()
                return result
        await self._statistics_call(write,self.api,ctx)

    async def routing_availability(self, ctx):
        """Only scoped, clock-bound family presence; no corpus or source text."""
        def read(conn, context, *, expires_at, cancel):
            with conn.transaction():
                guard(conn, context, expires_at)
                return conn.execute('SELECT agent_v.routing_availability(%s)', (Jsonb(context),)).fetchone()[0]
        return await self._statistics_call(read, self.evidence, ctx)

    def check(self, reserve=0):
        if self.cancel.is_set():
            raise TurnFailure("CANCELLED","The turn was cancelled.")
        if time.monotonic()>=self.deadline-reserve:
            raise TurnFailure("TIMEOUT","The turn deadline was reached.")

    async def record(self, ctx, seq, name, arguments):
        self.check()
        def write(connection, context, *, expires_at, cancel):
            with connection.transaction():
                guard(connection,context,expires_at)
                self.check()
                row=ServingStore(connection).record_tool_call(context | {"tool_call_id":None},dict(seq=seq,attempt_no=1,
                    mcp_server="rail-workspace" if name in ("render_widget","step_rescale","step_append","widget_annotate","widget_reconfigure","widget_undo") else "rail-evidence",
                    tool_name=name,contract_version="1",args=arguments,allowed=True,status="ok"))
                self.check()
                return row
        row=await self._statistics_call(write,self.api,ctx)
        return ctx | {"tool_call_id":row["id"],"idempotency_key":f"{ctx['agent_run_id']}:tool:{seq}"}

    async def catalogue(self, ctx):
        """Read published capability metadata at the admitted clocks, without values."""
        from railway_engine.catalogue import Catalogue
        def read(connection, context, *, expires_at, cancel):
            with connection.transaction():
                guard(connection, context, expires_at)
                self.check()
                result=Catalogue.from_connection(connection, source_asof=context["source_asof"],
                                                 system_asof=context["system_asof"]).snapshot
                self.check()
                return result
        return await self._statistics_call(read,self.evidence,ctx)

    async def _freeze(self, function, ctx, *args, **kwargs):
        def prepare(connection, context, *, expires_at, cancel):
            handle=function(connection,context,*args,expires_at=expires_at,cancel=cancel,**kwargs)
            self.check()
            return handle,load(connection,context,handle)
        self.manifest_handle,self.manifest=await self._statistics_call(prepare,self.evidence,ctx)
        return self.manifest

    async def freeze(self, ctx, *, widget_ref=None, append_geos=(), question=None, chart_change=None):
        return await self._freeze(freeze,ctx,widget_ref=widget_ref,append_geos=append_geos,question=question,chart_change=chart_change)

    async def freeze_undo(self, ctx, widget_ref, handle):
        # Inspect only scoped saved-result metadata before a task manifest exists.
        # result() is for evidence already admitted to that manifest. The normal
        # freeze path validates the selected version/hash and all prior sources.
        source = await asyncio.to_thread(ServingStore(self.api).read_result, ctx, handle)
        if source.get('evidence_manifest_sha'):
            await self.freeze(ctx, widget_ref=widget_ref)

    async def freeze_explanation(self, ctx, subject):
        from railway_engine.tools.evidence.explanation_snapshot import freeze_explanation
        return await self._freeze(freeze_explanation,ctx,subject)

    async def project_candidates(self,ctx,name):
        self.check()
        def query():
            with self.evidence.transaction():
                guard(self.evidence,ctx,self.expires_at)
                return self.evidence.execute('SELECT agent_v.project_candidates(%s,%s,%s,4)',(ctx['source_asof'],ctx['system_asof'],name)).fetchone()[0]
        return await asyncio.to_thread(query)

    async def freeze_project(self,ctx,project_id):
        from railway_engine.tools.evidence.project_snapshot import freeze_project
        return await self._freeze(freeze_project,ctx,project_id=project_id)

    async def project_quote(self,ctx,ref,read_handles):
        from railway_engine.tools.evidence.quotes import resolve_quote
        # Only passage reads enter the quote resolver, never the project table handle.
        windows=[h for h in read_handles if self.result(ctx,h)['kind']=='passage_window']
        self.check()
        return await asyncio.to_thread(resolve_quote,self.evidence,ctx,self.manifest_handle,ref['passage_id'],ref['start'],ref['end'],read_handles=windows)

    async def request_project_reviews(self,ctx,ids):
        from railway_engine.review import Review
        def request():
            with self.api.transaction():
                guard(self.api,ctx,self.expires_at)
                api=Review(self.api,actor_id=ctx['user_id'],workspace_id=ctx['workspace_id'])
                for rid in sorted(ids): api.request_review(rid)
                ServingStore(self.api).record_signal(ctx,dict(name='data.link_unreviewed',details=dict(assertion_ids=sorted(ids))))
                self.check()
        await asyncio.to_thread(request)

    async def quote(self,ctx,passage_id,start,end,*,read_handles):
        from railway_engine.tools.evidence.quotes import resolve_quote
        self.check()
        return await asyncio.to_thread(resolve_quote,self.evidence,ctx,self.manifest_handle,
            passage_id,start,end,read_handles=read_handles)

    async def resume(self,ctx,question_id):
        def read():
            task=self.api.execute('SELECT conv.edit_task_get(%s,%s)',(Jsonb(ctx),question_id)).fetchone()[0]
            self.manifest_handle=resume(self.evidence,ctx,task,expires_at=self.expires_at,cancel=self.cancel)
            self.manifest=load(self.evidence,ctx,self.manifest_handle)
            return task
        return await asyncio.to_thread(read)

    async def save_question(self,ctx,payload):
        def write():
            with self.api.transaction():
                guard(self.api,ctx,self.expires_at)
                self.check()
                return self.api.execute('SELECT conv.edit_task_put(%s,%s)',(Jsonb(ctx),Jsonb(payload))).fetchone()[0]
        return await asyncio.to_thread(write)

    async def direct_undo(self,ctx,widget_id,scope):
        def act():
            with self.workspace.transaction():
                guard(self.workspace,ctx,self.expires_at)
                versions = WidgetVersions(self.workspace)
                versions.manifest = self.manifest
                args = dict(widget_id=widget_id, scope=scope)
                return versions._safe(lambda: versions._edit('widget_undo', args, ctx,
                    versions._request('widget_undo', args, ctx)))
        return await asyncio.to_thread(act)

    async def _model_thread(self, function, *args, **kwargs):
        def invoke():
            # Convert in the worker before asyncio reconstructs TimeoutError
            # and drops the gateway's ledger receipt attributes.
            try:
                return function(*args,**kwargs)
            except TimeoutError as exc:
                raise TurnFailure('CANCELLED' if self.cancel.is_set() else 'TIMEOUT','The model call stopped.',
                    unresolved_attempt_id=getattr(exc,'unresolved_attempt_id',None),
                    model_attempt_id=getattr(exc,'model_attempt_id',None),model_cost=getattr(exc,'model_cost',None)) from exc
        pending=asyncio.create_task(asyncio.to_thread(invoke))
        try:
            return await asyncio.shield(pending)
        except asyncio.CancelledError as stopped:
            self.cancel.set()
            # A cancelled await cannot stop its provider thread. Join the
            # bounded gateway before closing connections or reporting cost.
            while True:
                try:
                    await asyncio.shield(pending)
                except asyncio.CancelledError:
                    if not pending.cancelled():
                        continue
                except Exception:
                    pass
                break
            try:
                receipt=pending.result()
            except BaseException as error:
                for key in ('model_attempt_id','unresolved_attempt_id','model_cost'):
                    setattr(stopped,key,getattr(error,key,None))
            else:
                stopped.model_attempt_id=receipt.get('attempt_id') or receipt.get('model_attempt_id')
                stopped.model_cost=receipt.get('cost')
                stopped.unresolved_attempt_id=receipt.get('unresolved_attempt_id')
                stopped.model_receipt=receipt
            raise stopped

    async def complete(self, messages, tools, ctx, step, *, phase=None, tool_choice=None):
        self.check(6)
        if self.defer_model:
            async with open_ports(ctx, self.cancel, self.deadline, self.model_options) as ready:
                ready.skill_run = self.skill_run
                ready.narration_fits = self.narration_fits
                if not ready.explanation_model_enabled:
                    raise TurnFailure('CONFIGURATION_MISSING', 'Explanation generation requires the hosted development profile.')
                try:
                    return await ready.complete(messages, tools, ctx, step, phase=phase, tool_choice=tool_choice)
                finally:
                    self.guard_receipts.extend(g for g in ready.guard_receipts if g not in self.guard_receipts)
        skill_run=self.skill_run
        summary = phase == 'final' and any(t['name'] == 'summary_draft' for t in tools)
        if summary:
            if not getattr(self.gateway, 'summary_qualified', False):
                raise TurnFailure('MODEL_UNQUALIFIED', 'Narration requires current forced-summary qualification.')
        routing = phase == 'route'
        if routing:
            if (skill_run is not None or len(tools) != 1 or tools[0]['name'] != 'route_decision'
                    or tool_choice != 'route_decision'):
                raise TurnFailure('INVALID_MODEL_OUTPUT', 'Routing must precede executor binding and force route_decision.')
            if not getattr(self.gateway, 'routing_qualified', False):
                raise TurnFailure('MODEL_UNQUALIFIED', 'Routing requires current forced-route qualification.')
        if skill_run is not None and (not skill_run.limits['model_calls']
                or not {tool['name'] for tool in tools} <= set(skill_run.tools)):
            raise TurnFailure('INVALID_MODEL_OUTPUT','Model tools exceed the selected skill.')
        policy=getattr(self,'evaluation_policy',None)
        messages=policy.messages(messages) if policy is not None else isolate_sources(messages)
        if policy is None or policy.source_isolation:
            await self.record_guard(ctx,'isolation_prefix','applied')
        deliver('model', phase or 'complete', messages, ctx)
        if skill_run is not None and skill_run.skill.manifest['schema_version'] == 'skill/2':
            if not getattr(self.gateway, 'planning_qualified', False):
                raise TurnFailure('MODEL_UNQUALIFIED', 'Planning requires current forced-plan qualification.')
            if tool_choice is None: tool_choice = 'required'
        role = 'router' if routing else skill_run.phase_role('plan' if phase == 'lookup' else phase) if skill_run else 'analyst'
        priority = self.gateway.settings.role(role)['priority'] if phase is not None else 'interactive'
        if self.model_options and self.model_options.role_override:
            role, priority = self.model_options.role_override, self.model_options.priority_override
        if summary and self.narration_fits is not None:
            try:
                fits = self.narration_fits()
            except TurnFailure as exc:
                exc.model_cost = {'settled':0}  # No provider dispatch occurred.
                raise
            if not fits:
                raise TurnFailure('TIMEOUT', 'Optional narration no longer fits the dispatch allowance.',
                                  model_cost={'settled':0})
        try:
            return await self._model_thread(self.gateway.complete,role,messages,tools,None,None,
                {"kind":"agent","agent_run_id":ctx["agent_run_id"],"step":str(step)},priority,
                reuse=False,deadline=min(self.deadline-8,time.monotonic()+5) if summary else
                    self.deadline-(12 if phase == 'repair' else 6),cancel=self.cancel,
                **({'tool_choice':tool_choice} if tool_choice else {'tool_choice':tools[0]['name']} if len(tools)==1 else {}),
                **({'prompt_version':'routing/1:'+self.routing_registry_digest,'max_output_tokens':2048} if routing else
                   {'prompt_version':skill_run.prompt_version,'max_output_tokens':skill_run.limits['output_tokens']} if skill_run else
                   {'prompt_version':'evaluation/1:'+self.model_options.request_namespace} if self.model_options else {}))
        except TurnFailure:
            raise
        except TimeoutError as exc:
            from railway_engine.models.diagnostics import log_model_failure
            raise TurnFailure("CANCELLED" if self.cancel.is_set() else "TIMEOUT","The model call stopped.",
                failure_detail=log_model_failure(exc),
                unresolved_attempt_id=getattr(exc,"unresolved_attempt_id",None),
                model_attempt_id=getattr(exc,'model_attempt_id',None),model_cost=getattr(exc,'model_cost',None)) from exc
        except Exception as exc:
            from railway_engine.models.diagnostics import log_model_failure
            # Never expose provider bodies/URLs or driver text to a client.
            invalid=isinstance(exc,ValueError) and getattr(exc,'model_attempt_id',None) is not None
            if invalid:
                self.guard_receipts.append(dict(name='model_output_contract',outcome='blocked'))
            exhausted=getattr(exc,'code',None)=='BUDGET_EXHAUSTED'
            raise TurnFailure('BUDGET_EXHAUSTED' if exhausted else 'INVALID_MODEL_OUTPUT' if invalid else "MODEL_UNAVAILABLE",
                'The session model budget is used up.' if exhausted else
                'The model response failed its contract.' if invalid else "Model admission or generation failed; no automatic retry.",
                failure_detail=log_model_failure(exc),
                unresolved_attempt_id=getattr(exc,"unresolved_attempt_id",None),
                model_attempt_id=getattr(exc,'model_attempt_id',None),model_cost=getattr(exc,'model_cost',None)) from exc

    async def tool(self, name, arguments, ctx):
        self.check(6)
        if self.skill_run is not None and name not in self.skill_run.tools:
            raise TurnFailure('INVALID_MODEL_OUTPUT','Tool exceeds the selected skill.')
        workspace_tool = name in ("render_widget","step_rescale","step_append","widget_annotate","widget_reconfigure")
        url=self.workspace_url if workspace_tool else self.evidence_url
        ident=f"{ctx['agent_run_id']}:{ctx['tool_call_id']}"
        headers={"accept":"application/json, text/event-stream","mcp-protocol-version":"2025-11-25"}
        meta={"railway/context":ctx,"railway/turn":{"manifest_handle":self.manifest_handle,
            "expires_at":self.expires_at,"cancellation_id":ctx["agent_run_id"]}}
        async with httpx.AsyncClient(timeout=max(.001,self.deadline-time.monotonic()-6),trust_env=False) as client:
            pending=asyncio.create_task(client.post(url.rstrip('/')+"/mcp",headers=headers,
                json={"jsonrpc":"2.0","id":ident,"method":"tools/call","params":{"name":name,"arguments":arguments,"_meta":meta}}))
            try:
                while not pending.done():
                    self.check(6)
                    await asyncio.wait({pending},timeout=.025)
                response=await pending
                if response.status_code!=200:
                    raise TurnFailure("TOOL_UNAVAILABLE","Private tool did not complete.")
                body=response.json()
                if "error" in body:
                    raise TurnFailure("TOOL_UNAVAILABLE","Private tool protocol failed.")
                reply=body["result"]
                payload=reply["structuredContent"]
                validator("schema/result.schema.json" if payload["ok"] else "schema/widget-error.schema.json").validate(payload)
                value = dict(result=payload, metadata=reply.get("_meta",{}))
                if not workspace_tool:
                    value = deliver('tool', name, value, ctx)
                return value['result'],value['metadata']
            finally:
                if not pending.done():
                    try:
                        await client.post(url.rstrip('/')+"/mcp",headers=headers,timeout=1,
                            json={"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":ident}})
                    finally:
                        pending.cancel()
                        await asyncio.gather(pending,return_exceptions=True)

    def result(self,ctx,handle):
        result=read_complete(ServingStore(self.api),ctx,handle)
        require_result(self.manifest, result, ctx, handle)
        return result

    async def widget(self,ctx,widget_id,version):
        def read():
            with self.workspace.transaction():
                # Authorized widget reads also serve completed turns. Bound
                # SQL time without applying the running-write fence here. A
                # committed mutation still needs its receipt after cancellation.
                # The admitted SQL expiry retains the finishing reserve when
                # an executor stops further work immediately after a commit.
                remaining=(datetime.fromisoformat(self.expires_at)-datetime.now(UTC)).total_seconds()
                timeout=str(max(1,min(3000,int(remaining*1000))))
                self.workspace.execute("SELECT set_config('statement_timeout',%s,true),set_config('lock_timeout',%s,true)",
                                   (timeout,timeout))
                return WorkspaceTools(WidgetVersions(self.workspace)).read(ctx,widget_id,version)
        pending=asyncio.create_task(asyncio.to_thread(read))
        try:
            return await asyncio.shield(pending)
        except asyncio.CancelledError:
            from .turn_state import join_stopped
            self.cancel.set()
            await join_stopped(pending)
            raise

    def receipt_read(self, method, *args):
        """Bound committed-publication checks within the admitted SQL expiry."""
        remaining=(datetime.fromisoformat(self.expires_at)-datetime.now(UTC)).total_seconds()
        if remaining<=0:
            raise TurnFailure('TIMEOUT','The receipt deadline was reached.')
        with self.workspace.transaction():
            milliseconds=str(max(1,int(min(3,remaining)*1000)))
            self.workspace.execute("SELECT set_config('statement_timeout',%s,true),set_config('lock_timeout',%s,true)",
                                   (milliseconds,milliseconds))
            return method(*args)

    async def report_widgets(self, ctx, report_id):
        """Project saved widget identities; never expose titles/history to routing."""
        if report_id is None:
            return []
        self.check()
        def read():
            # The API role includes app_rw; the existing report accessor checks
            # actor/workspace membership. Compare conversation separately.
            state = ServingStore(self.api)._call('serve.report_workspace', ctx, report_id)
            if state['conversation_id'] != ctx['conversation_id']:
                raise TurnFailure('SCOPE_MISMATCH', 'This report belongs to another conversation.')
            return sorted(state['widget_ids'])
        try:
            return await asyncio.to_thread(read)
        except psycopg.errors.InsufficientPrivilege as exc:
            raise TurnFailure('SCOPE_MISMATCH', 'This report is unavailable in the current conversation.') from exc

    async def saved_query(self, ctx, source):
        """Read metadata under the saved handle, without a new catalogue choice."""
        self.check()
        def read():
            result = ServingStore(self.api).read_result(ctx, source['handle'], 0, 1)
            extra = result['render_tables']
            if result['kind']=='analysis' and extra.get('pipeline_sha256'):
                native=[]
                for handle in extra.get('native_handles',[]):
                    raw=ServingStore(self.api).read_result(ctx,handle,0,1)
                    metadata=raw['render_tables']
                    if (raw['kind']!='stats_query' or metadata.get('pipeline_sha256')!=extra['pipeline_sha256']
                            or metadata.get('manifest_handle')!=extra.get('manifest_handle')
                            or raw.get('evidence_manifest_sha')!=result.get('evidence_manifest_sha')):
                        raise TurnFailure('SCOPE_MISMATCH','The saved analysis has an invalid native source link.')
                    native.append(dict(handle=handle,query_ref=metadata['query_ref'],binding=metadata['binding'],
                        manifest=raw.get('input_manifest_digest')))
                if not native:
                    raise TurnFailure('SCOPE_MISMATCH','The saved analysis has no native source links.')
                return dict(native_sources=native)
            if extra.get('query_ref') != source['query_ref'] or result['kind'] != 'stats_query':
                raise TurnFailure('SCOPE_MISMATCH', 'The saved series no longer matches its source reference.')
            return dict(binding=extra['binding'], manifest=result.get('input_manifest_digest'))
        return await asyncio.to_thread(read)


@asynccontextmanager
async def open_explanation_ports(context, cancel, deadline, model_options=None,
                                 observation_sink: ObservationCallback | None = None):
    """E2 can bind, calculate and search without any model settings or keys."""
    names=('RAIL_API_DATABASE_URL','RAIL_EVIDENCE_DATABASE_URL','RAIL_WORKSPACE_DATABASE_URL')
    missing=[name for name in names if not os.environ.get(name)]
    if missing: raise TurnFailure('CONFIGURATION_MISSING','Missing '+', '.join(missing))
    options=dict(autocommit=True,connect_timeout=3,options='-c statement_timeout=3000 -c lock_timeout=3000')
    with psycopg.connect(os.environ[names[0]],**options) as api, \
         psycopg.connect(os.environ[names[1]],**options) as evidence, \
         psycopg.connect(os.environ[names[2]],**options) as workspace:
        for connection in (api,evidence,workspace):
            if connection.execute('SELECT rolsuper FROM pg_roles WHERE rolname=current_user').fetchone()[0]:
                raise TurnFailure('CONFIGURATION_MISSING','Runtime requires non-superuser connections.')
        ports=Ports(api,evidence,workspace,None,evidence_url=os.environ.get('RAIL_EVIDENCE_URL','http://127.0.0.1:8001'),
            workspace_url=os.environ.get('RAIL_WORKSPACE_URL','http://127.0.0.1:8002'),cancel=cancel,deadline=deadline,model_options=model_options,
            observation_sink=observation_sink)
        ports.defer_model=True
        yield ports


@asynccontextmanager
async def open_ports(context, cancel, deadline, model_options=None,
                     observation_sink: ObservationCallback | None = None):
    names=("RAIL_API_DATABASE_URL","RAIL_EVIDENCE_DATABASE_URL","RAIL_WORKSPACE_DATABASE_URL", "RAIL_MODEL_SOURCE_ID", "RAIL_RAW_ROOT")
    missing=[name for name in names if not os.environ.get(name)]
    if missing:
        raise TurnFailure("CONFIGURATION_MISSING","Missing "+", ".join(missing))
    settings=model_options.evaluation_settings if model_options and model_options.evaluation_settings else load_settings()
    profile_name=model_options.profile_name if model_options else selected_profile_name()
    environment=dict(os.environ)
    if model_options and profile_name=='hosted':
        for key in ('RAIL_HOSTED_API_KEY','OPENAI_KEY','OPENAI_API_KEY'):environment.pop(key,None)
        if not environment.get('RAIL_HOSTED_ENV_FILE'):raise TurnFailure('CONFIGURATION_MISSING','RAIL_HOSTED_ENV_FILE is required')
    if profile_name!='scripted':
        from railway_engine.models.settings import rate_card_path, rate_card_from_config, RateBasisNotConfigured, ModelUnavailable
        try:
            path=rate_card_path(profile_name,environment)
            rate_card_from_config(path,profile=resolve_profile(environment,profile_name=profile_name))
        except RateBasisNotConfigured as exc:
            raise TurnFailure(exc.code,str(exc)) from exc
        except ModelUnavailable as exc:
            raise TurnFailure('CONFIGURATION_MISSING',str(exc)) from exc
    qualification=model_options.qualification_path if model_options else Path(os.environ.get("RAIL_MODEL_QUALIFICATION",str(ROOT/"output/checkpoint/models"/f"{profile_name}.json")))
    if not qualification.is_file():
        raise TurnFailure("MODEL_UNQUALIFIED","A ledgered model qualification record is required.")
    record=json.loads(qualification.read_text())
    try:
        profile=scripted_profile(environment) if profile_name=='scripted' else resolve_profile(environment,profile_name=profile_name,record=record)
    except Exception as exc:
        raise TurnFailure("MODEL_UNQUALIFIED","The qualification does not match the configured model.") from exc

    options=dict(autocommit=True,connect_timeout=3,options='-c statement_timeout=3000 -c lock_timeout=3000')
    with psycopg.connect(os.environ[names[0]],**options) as api, \
         psycopg.connect(os.environ[names[1]],**options) as evidence, \
         psycopg.connect(os.environ[names[2]],**options) as workspace:
        for connection in (api,evidence,workspace):
            if connection.execute('SELECT rolsuper FROM pg_roles WHERE rolname=current_user').fetchone()[0]:
                raise TurnFailure('CONFIGURATION_MISSING','Runtime requires non-superuser connections.')
        gateway=Gateway(PostgresLedger(os.environ[names[0]]),ModelStorage(os.environ["RAIL_RAW_ROOT"],api,mount_marker=os.environ.get("RAIL_EXTERNAL_DRIVE_MARKER")),settings,profile,
            workspace_id=context["workspace_id"],source_id=os.environ["RAIL_MODEL_SOURCE_ID"],
            interactive_window=not (model_options and model_options.role_override=='eval.case' and model_options.priority_override=='batch'),
            budget_limits=dict(model_options.budget_limits) if model_options else budget_limits_from_environment())
        await asyncio.to_thread(gateway.install_qualification,record,{"kind":"agent","agent_run_id":context["agent_run_id"],"step":"qualification-record"},deadline=deadline-6,cancel=cancel)
        yield Ports(api,evidence,workspace,gateway,evidence_url=os.environ.get("RAIL_EVIDENCE_URL","http://127.0.0.1:8001"),
            workspace_url=os.environ.get("RAIL_WORKSPACE_URL","http://127.0.0.1:8002"),cancel=cancel,deadline=deadline,model_options=model_options,
            observation_sink=observation_sink)

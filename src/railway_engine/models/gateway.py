"""One paid-call path. Tasks pin a Profile; this class never silently switches it."""
import hashlib
from datetime import UTC, datetime, timedelta
import inspect
import json
import time
from uuid import uuid4

from jsonschema import validate, ValidationError

from .health import Health
from .settings import ModelUnavailable, BudgetExhausted
from .transport import HTTPTransport, build_request
from .ledger import remaining


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',',':'), ensure_ascii=False).encode()


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def output_token_allowance(profile, settings, role, requested=None):
    """Reserve visible output and reasoning together, as the provider bills them."""
    ceiling = settings.role(role)['max_output_tokens']
    visible = ceiling if requested is None else requested
    if type(visible) is not int or not 1 <= visible <= ceiling:
        raise ValueError('Invalid output token limit')
    extra = 0
    if profile.adapter == 'responses' and profile.reasoning_effort is not None:
        configured = settings.data['profiles'].get(profile.name, {}).get('reasoning_output_tokens', {})
        extra = configured.get(profile.reasoning_effort, 0)
        if type(extra) is not int or not 0 <= extra <= 32768:
            raise ValueError('Invalid reasoning token allowance')
    return visible + extra


def input_token_bound(payload):
    """Conservative per-call text bound, including schemas and tool history.

    Count UTF-8 bytes, never a character/token ratio. The envelope allowance
    covers message/template framing beyond the serialized API request. Images
    are accounted separately using their qualified bound.
    """
    items = payload.get('messages', payload.get('input', []))
    return len(encoded(payload)) + 1024 + 32 * (len(items) + len(payload.get('tools', [])))


def validate_tool_result(result, tools, tool_choice, output_schema):
    """Validate returned calls before accepting a paid result, including host invariants."""
    if result.get('validation_error'):
        raise ValueError(result['validation_error'])
    call = result.get('tool_call')
    if call:
        definition = next((t for t in tools or [] if t['name'] == call['name']), None)
        if not definition or (tool_choice and tool_choice != 'required' and call['name'] != tool_choice):
            raise ValueError('Out-of-set or wrong forced tool')
        try:
            validate(call['arguments'], definition['parameters'])
        except ValidationError as exc:
            raise ValueError('Invalid tool arguments') from exc
        if call['name'] in ('submit_plan', 'ask_user', 'decline', 'wrong_skill', 'catalogue_search', 'catalogue_coverage'):
            from railway_engine.ask.wire import decode_plan_call
            target = None
            if call['name'] == 'wrong_skill':
                choices = definition['parameters']['properties']['skill_id'].get('enum', [])
                if len(choices) != 1:
                    raise ValueError('Switch tool must name one recorded choice')
                target = choices[0]
            decode_plan_call(call['name'], call['arguments'], second_choice=target)
    elif tool_choice:
        raise ValueError('Forced tool not returned')
    elif output_schema:
        from .transport import strict_json
        output = result.get('output')
        validate(strict_json(output) if isinstance(output, str) else output, output_schema)


class Gateway:
    unavailable = ModelUnavailable

    def __init__(self, ledger, storage, settings, profile, *, workspace_id, source_id,
                 transport=None, evaluated_family=None, interactive_window=True, budget_limits=None):
        self.ledger, self.storage, self.settings, self.profile = ledger, storage, settings, profile
        self.workspace_id, self.source_id = str(workspace_id), str(source_id)
        self.transport = transport or HTTPTransport()
        self.evaluated_family = evaluated_family
        self.interactive_window = interactive_window
        self.health = Health()
        self.last_probe = None
        self.budget_limits = dict(budget_limits or {})
        self.planning_qualified = False
        self.routing_qualified = False
        self.summary_qualified = False

    def _io_config(self, *, deadline, cancel):
        from .bounded_io import connection_config
        from railway_engine.runtime.loop.host import ModelStorage
        return dict(ledger=self.ledger.connection,storage=dict(root=str(self.storage.root),
            marker=str(self.storage.marker),connection=connection_config(self.storage.db,deadline=deadline,cancel=cancel),
            model=isinstance(self.storage,ModelStorage)))

    def _store(self, value, ref, *, deadline, cancel, _io=None):
        from .bounded_io import BoundedIO
        payload=dict(value=value,metadata={
            'source_id':self.source_id,'artifact_class':'model_response',
            'durability':'unique_derived','retention_class':'unique_derived',
            'run_id':ref.get('run_id'),'media_type':'application/json'})
        if _io is not None:
            return _io.call('store',payload)
        with BoundedIO('model',self._io_config(deadline=deadline,cancel=cancel),deadline=deadline,cancel=cancel) as io:
            return io.call('store',payload)

    def install_qualification(self, record, run_ref, *, deadline=None, cancel=None):
        deadline=time.monotonic()+45 if deadline is None else deadline
        from .composition import record_matches
        if not record_matches(self.profile,record,require_critical=False):
            raise ValueError('Qualification identity mismatch')
        sha = self._store(record,run_ref,deadline=deadline,cancel=cancel)
        self.profile.capability_record_sha = sha
        self.profile.capabilities.update(record['outcomes'])
        self.planning_qualified = record_matches(self.profile, record, planning=True)
        self.routing_qualified = record_matches(self.profile, record, routing=True)
        from railway_engine.runtime.loop.summary import summary_schema_sha256
        self.summary_qualified = (record_matches(self.profile, record) and record['outcomes'].get('forced_summary') is True
                                  and record.get('summary_schema_sha256') == summary_schema_sha256())
        return sha

    def room_left(self, role):
        room = self.ledger.room_left(self.workspace_id,self.settings.role(role)['label'],self.profile.name)
        return {'money_left': room['money_left'], 'calls_left_today': room['calls_left_today'],
                'state': room['state'] if self.profile.name == 'hosted' else 'normal'}

    def complete(self, role, messages, tools, output_schema, images, run_ref, priority,
                 *, prompt_version='1', tool_choice=None, max_output_tokens=None, reuse=False, deadline=None, cancel=None):
        deadline=time.monotonic()+45 if deadline is None else deadline
        remaining(deadline, cancel)
        bounds = {'deadline':deadline, 'cancel':cancel} if deadline is not None or cancel is not None else {}
        setting = self.settings.role(role)
        role = setting['label']
        if setting['priority'] != priority:
            raise ValueError('Role priority mismatch')
        self.profile.check(role,images,self.evaluated_family)
        if not self.health.available():
            raise ModelUnavailable('Pinned profile unhealthy; retry a new task after cooldown')
        if not isinstance(run_ref,dict) or not run_ref.get('step'):
            raise ValueError('ModelRunRef requires a step')
        output_limit = output_token_allowance(self.profile, self.settings, role, max_output_tokens)
        payload = build_request(self.profile,messages,tools,output_schema,images,output_limit,tool_choice)
        identity = digest({'payload':payload,'role':role,'prompt_version':prompt_version,
                           'settings':self.settings.version,'revision':self.profile.revision,
                           'workspace':self.workspace_id,'family':self.evaluated_family,
                           'provider':self.profile.provider,'endpoint':self.profile.base_url,
                           'run_ref':run_ref if reuse else None,
                           'fresh_request':None if reuse else str(uuid4())})
        capacity = self.profile.capabilities.get('input_token_upper_bound')
        if type(capacity) is not int or capacity <= 0:
            raise ModelUnavailable('Input token upper bound unverified')
        input_bound = input_token_bound(payload)
        if input_bound > capacity:
            raise ModelUnavailable('Request exceeds conservative input capacity')
        # Images need their own measured/provider-documented worst-case bound.
        image_bound = 0
        if images:
            image_bound = self.profile.capabilities.get('image_token_upper_bound')
            if type(image_bound) is not int or image_bound <= 0:
                raise ModelUnavailable('Image token upper bound unverified')
            image_bound *= len(images)
        from .bounded_io import BoundedIO
        with BoundedIO('model',self._io_config(deadline=deadline,cancel=cancel),**bounds) as io:
            io.call('lock_enter',{'identity':identity})
            if not self.profile.capability_record_sha:
                self.profile.capability_record_sha = self._store({
                    'schema_version':1,'profile':self.profile.name,'provider':self.profile.provider,
                    'model_id':self.profile.model_id,'revision':self.profile.revision,
                    'outcomes':self.profile.capabilities},run_ref,deadline=deadline,cancel=cancel,_io=io)
            request = dict(workspace_id=self.workspace_id,role=role,profile=self.profile.name,
                provider=self.profile.provider,model_id=self.profile.model_id,model_revision=self.profile.revision,
                prompt_version=prompt_version,prefix_hash=digest(messages[:1]),input_digest=identity,
                role_setting_version=self.settings.version,capability_record_sha=self.profile.capability_record_sha,
                reasoning_effort=self.profile.reasoning_effort,
                run_ref=run_ref,priority=priority,input_bound=input_bound+image_bound,
                max_output_tokens=output_limit,attempt_no=1,retry_reason=None,
                deadline_at=(datetime.now(UTC)+timedelta(seconds=remaining(deadline,cancel))).isoformat())
            request.update(self.budget_limits)
            # Capacity is acquired before reserving money, and held across the request.
            io.call('capacity_enter',dict(profile=dict(name=self.profile.name,capabilities=self.profile.capabilities),
                                         role=setting,interactive_window=self.interactive_window))
            remaining(deadline, cancel)
            reservation = io.call('reserve',{'request':request})
            attempt = reservation['attempt_id']
            if reservation['reason'] == 'reused':
                result=io.call('read',dict(sha=reservation['response_artifact_sha'],
                    context={'purpose':'model_response_reuse','actor_context':{'workspace_id':self.workspace_id}}))
                return dict(result,cost={'reserved':0,'settled':0},attempt_id=attempt,reused_from=attempt)
            if not reservation['admitted']:
                exhausted = reservation['reason'] in {'scope_cap','run_cap','campaign_cap','role_cap','document_daily_cap','daily_calls','restricted'}
                error=(BudgetExhausted if exhausted else ModelUnavailable)(reservation['reason'])
                if reservation['reason']=='unresolved_attempt': error.unresolved_attempt_id=attempt
                raise error
            start = time.monotonic()
            result, error, status = None, None, 'ok'
            # Generation cannot consume the whole accounting deadline. Scale
            # the reserve for deliberately short test/administrative calls.
            transport_deadline = deadline - min(2, max(0, deadline-start)/4)
            try:
                remaining(deadline, cancel)
                # Test wire adapters may have the historical two-argument
                # signature; real transports always receive the absolute bound.
                parameters=inspect.signature(self.transport).parameters.values()
                accepts_bounds=any(p.kind==inspect.Parameter.VAR_KEYWORD or p.name=='deadline' for p in parameters)
                result = self.transport(self.profile,payload,
                    **({'deadline':transport_deadline,'cancel':cancel} if accepts_bounds else {}))
                remaining(deadline, cancel)
                validate_tool_result(result, tools, tool_choice, output_schema)
            except BaseException as exc:
                error = exc
                status = 'timeout' if isinstance(exc,TimeoutError) else 'rejected' if isinstance(exc,(ValueError,ValidationError)) else 'error'
            elapsed = int((time.monotonic()-start)*1000)
            result = result or {}
            response = dict(result, profile=self.profile.name,model_id=self.profile.model_id,
                            latency=elapsed,ttft=result.get('ttft'),attempt_id=attempt)
            completion=dict(status=status,usage=result.get('usage'),latency_ms=elapsed,ttft_ms=result.get('ttft'),
                            provider_request_id=result.get('provider_request_id'),response_artifact_sha=digest(response))
            if error is not None and cancel is not None and cancel.is_set():
                # The cancelled I/O session cannot save an already returned
                # receipt. Close its locks, then use the remaining original
                # accounting deadline without the generation cancellation token.
                io.close()
                settled = None
                if completion['provider_request_id']:
                    try:
                        with BoundedIO('model',{'ledger':self.ledger.connection},deadline=deadline,cancel=None) as accounting:
                            settled = accounting.call('account',dict(attempt=attempt,result=completion))['settled']
                    except Exception:
                        pass  # The reaper retains/settles the durable reservation.
                error.model_attempt_id = attempt
                error.model_cost = {'reserved':reservation['reserved'],'settled':settled}
                if settled is None:
                    error.unresolved_attempt_id = attempt
                raise error
            try:
                # A receipt records returned usage before potentially blocked
                # byte storage. It contains no generated answer text.
                io.call('stage',dict(attempt=attempt,result=completion,expires_at=request['deadline_at']))
                self._store(response,run_ref,deadline=deadline,cancel=cancel,_io=io)
                settlement=io.call('finish',dict(attempt=attempt,result=completion))
            except Exception as exc:
                exc.unresolved_attempt_id=attempt
                exc.model_attempt_id=attempt
                raise
            # Read settlement result rather than estimating billable usage here.
            settled = settlement['settled']
            self.health.record(ok=status=='ok',timeout=status=='timeout',ttft=result.get('ttft'))
            if error:
                error.model_attempt_id=attempt
                error.model_cost={'reserved':reservation['reserved'],'settled':settled}
                if settled is None: error.unresolved_attempt_id=attempt
                raise error
            return dict(response,cost={'reserved':reservation['reserved'],'settled':settled})

    def probe_health(self, run_ref, *, active=True, now=None):
        """Host ticks this at startup and during activity; no background thread."""
        now = time.monotonic() if now is None else now
        if not active or (self.last_probe is not None and now-self.last_probe < 60):
            return None
        if not self.health.available(now=now):
            return None
        self.last_probe = now
        attempted = False
        try:
            models = self.transport.list_models(self.profile)
            if self.profile.model_id not in models:
                raise ModelUnavailable('Configured model not advertised')
            role = 'final' if run_ref['kind']=='agent' else 'eval.case'
            attempted = True
            result = self.complete(role,[{'role':'system','content':'Railway model health probe v1.'},
                        {'role':'user','content':'Reply OK.'}],None,None,None,run_ref,
                        self.settings.role(role)['priority'],prompt_version='health/1',max_output_tokens=1,reuse=False)
            return {'ok':True,'attempt_id':result['attempt_id']}
        except Exception:
            if not attempted:
                self.health.record(ok=False,now=now)
            return {'ok':False,'profile':self.profile.name}

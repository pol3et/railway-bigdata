"""One paid-call path. Tasks pin a Profile; this class never silently switches it."""
import hashlib
from io import BytesIO
import json
import time
from uuid import uuid4

from jsonschema import validate, ValidationError

from .health import Health
from .settings import ModelUnavailable
from .transport import HTTPTransport, build_request
from .ledger import remaining


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',',':'), ensure_ascii=False).encode()


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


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

    def _store(self, value, ref):
        artifact = self.storage.put(BytesIO(encoded(value)), {
            'source_id':self.source_id,'artifact_class':'model_response',
            'durability':'unique_derived','retention_class':'unique_derived',
            'run_id':ref.get('run_id'),'media_type':'application/json'})
        return artifact['sha256'] if isinstance(artifact, dict) else artifact.sha256

    def install_qualification(self, record, run_ref):
        if any(record.get(key) != value for key,value in (
                ('profile',self.profile.name),('provider',self.profile.provider),
                ('model_id',self.profile.model_id),('model_revision',self.profile.revision),
                ('reasoning_effort',self.profile.reasoning_effort),
                ('family',self.profile.family))) or not record.get('qualified_at'):
            raise ValueError('Qualification identity mismatch')
        sha = self._store(record,run_ref)
        self.profile.capability_record_sha = sha
        self.profile.capabilities.update(record['outcomes'])
        return sha

    def room_left(self, role):
        room = self.ledger.room_left(self.workspace_id,self.settings.role(role)['label'],self.profile.name)
        return {'money_left': room['money_left'], 'calls_left_today': room['calls_left_today'],
                'state': room['state'] if self.profile.name == 'hosted' else 'normal'}

    def complete(self, role, messages, tools, output_schema, images, run_ref, priority,
                 *, prompt_version='1', tool_choice=None, max_output_tokens=None, reuse=False, deadline=None, cancel=None):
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
        output_limit = setting['max_output_tokens'] if max_output_tokens is None else max_output_tokens
        if type(output_limit) is not int or not 1 <= output_limit <= setting['max_output_tokens']:
            raise ValueError('Invalid output token limit')
        payload = build_request(self.profile,messages,tools,output_schema,images,output_limit,tool_choice)
        identity = digest({'payload':payload,'role':role,'prompt_version':prompt_version,
                           'settings':self.settings.version,'revision':self.profile.revision,
                           'workspace':self.workspace_id,'family':self.evaluated_family,
                           'provider':self.profile.provider,'endpoint':self.profile.base_url,
                           'fresh_request':None if reuse else str(uuid4())})
        # Reserve the qualified context bound, never a guessed tokenizer ratio.
        input_bound = self.profile.capabilities.get('input_token_upper_bound')
        if type(input_bound) is not int or input_bound <= 0:
            raise ModelUnavailable('Input token upper bound unverified')
        if len(encoded(payload)) > input_bound:
            raise ModelUnavailable('Request exceeds conservative input capacity')
        # Images need their own measured/provider-documented worst-case bound.
        image_bound = 0
        if images:
            image_bound = self.profile.capabilities.get('image_token_upper_bound')
            if type(image_bound) is not int or image_bound <= 0:
                raise ModelUnavailable('Image token upper bound unverified')
            image_bound *= len(images)
        with self.ledger.request_lock(identity, **bounds):
            if not self.profile.capability_record_sha:
                self.profile.capability_record_sha = self._store({
                    'schema_version':1,'profile':self.profile.name,'provider':self.profile.provider,
                    'model_id':self.profile.model_id,'revision':self.profile.revision,
                    'outcomes':self.profile.capabilities},run_ref)
            request = dict(workspace_id=self.workspace_id,role=role,profile=self.profile.name,
                provider=self.profile.provider,model_id=self.profile.model_id,model_revision=self.profile.revision,
                prompt_version=prompt_version,prefix_hash=digest(messages[:1]),input_digest=identity,
                role_setting_version=self.settings.version,capability_record_sha=self.profile.capability_record_sha,
                reasoning_effort=self.profile.reasoning_effort,
                run_ref=run_ref,priority=priority,input_bound=input_bound+image_bound,
                max_output_tokens=output_limit,attempt_no=1,retry_reason=None)
            request.update(self.budget_limits)
            # Capacity is acquired before reserving money, and held across the request.
            with self.ledger.capacity(self.profile,setting,self.interactive_window, **bounds):
                remaining(deadline, cancel)
                reservation = self.ledger.reserve(request, **bounds)
                attempt = reservation['attempt_id']
                if reservation['reason'] == 'reused':
                    with self.storage.open(reservation['response_artifact_sha'],{
                            'purpose':'model_response_reuse','actor_context':{'workspace_id':self.workspace_id}}) as stream:
                        result = json.load(stream)
                    return dict(result,cost={'reserved':0,'settled':0},attempt_id=attempt,reused_from=attempt)
                if not reservation['admitted']:
                    raise ModelUnavailable(reservation['reason'])
                start = time.monotonic()
                result, error, status = None, None, 'ok'
                try:
                    remaining(deadline, cancel)
                    result = self.transport(self.profile,payload, **bounds)
                    remaining(deadline, cancel)
                    if result.get('validation_error'):
                        raise ValueError(result['validation_error'])
                    call = result.get('tool_call')
                    if call:
                        definition = next((t for t in tools or [] if t['name']==call['name']),None)
                        if not definition or (tool_choice and call['name'] != tool_choice):
                            raise ValueError('Out-of-set or wrong forced tool')
                        validate(call['arguments'],definition['parameters'])
                    elif tool_choice:
                        raise ValueError('Forced tool not returned')
                    elif output_schema:
                        output = result.get('output')
                        validate(json.loads(output) if isinstance(output,str) else output,output_schema)
                except BaseException as exc:
                    error = exc
                    status = 'timeout' if isinstance(exc,TimeoutError) else 'rejected' if isinstance(exc,(ValueError,ValidationError)) else 'error'
                elapsed = int((time.monotonic()-start)*1000)
                result = result or {}
                response = dict(result, profile=self.profile.name,model_id=self.profile.model_id,
                                latency=elapsed,ttft=result.get('ttft'),attempt_id=attempt)
                sha = None
                try:
                    sha = self._store(response,run_ref)
                except Exception as exc:
                    error, status = error or exc, 'error'
                settlement = self.ledger.finish(attempt,dict(status=status,usage=result.get('usage'),
                     latency_ms=elapsed,ttft_ms=result.get('ttft'),
                     provider_request_id=result.get('provider_request_id'),response_artifact_sha=sha))
                # Read settlement result rather than estimating billable usage here.
                settled = settlement['settled']
                self.health.record(ok=status=='ok',timeout=status=='timeout',ttft=result.get('ttft'))
                if error:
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

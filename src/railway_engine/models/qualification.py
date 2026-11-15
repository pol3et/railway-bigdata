"""Observed capability outcomes; an absent runner yields null, never a guess."""
from datetime import datetime, timezone
import json

CASES = ('named_tool_choice','forced_final','forced_route','repair','out_of_set',
         'mid_system','repeat_prefix','context_overflow','cancellation','usage_fields',
         'json_schema','image_input','allowed_tools','thinking_switch','log_probabilities')


def qualify(profile, probe=None, *, cases=None, fail_fast=False):
    from .composition import profile_identity, identity_sha256
    outcomes = {case:None for case in CASES}
    outcomes.update(tool_calling=None,observed_prefix_caching=None)
    measurements = []
    def measure(case, reply):
        measurements.append({key:reply.get(key) for key in ('latency','ttft','usage','attempt_id','cost')} | {'case':case})
    if probe is not None:
        for case in (CASES if cases is None else cases):
            reply={}
            name = {'forced_final':'final_answer','forced_route':'route_decision'}.get(case,'qualification_check')
            payload = {'name':name,'schema':{'type':'object','properties':{'ok':{'type':'boolean'}},
                                           'required':['ok'],'additionalProperties':False}}
            try:
                reply = probe(case,payload)
                if reply.get('unverified'): continue
                measure(case,reply)
                if fail_fast and (reply.get('cost') or {}).get('settled') is None:
                    outcomes[case] = False
                    break
                if case in ('named_tool_choice','forced_final','forced_route'):
                    outcomes[case] = (reply.get('tool_call',{}).get('name') == name
                                      and reply['tool_call'].get('arguments') == {'ok':True})
                elif case == 'repeat_prefix':
                    second = probe(case,payload)
                    measure(case,second)
                    # Repeated input is the probe; generated text need not be byte-identical.
                    outcomes[case] = reply.get('output') is not None and second.get('output') is not None
                    if fail_fast:
                        outcomes[case] &= bool(second.get('attempt_id') and second['attempt_id'] != reply.get('attempt_id')
                                               and (second.get('cost') or {}).get('settled') is not None)
                    cached = (second.get('usage') or {}).get('cached')
                    outcomes['observed_prefix_caching'] = None if cached is None else cached > 0
                elif case == 'json_schema':
                    result = reply.get('output')
                    outcomes[case] = (json.loads(result) if isinstance(result,str) else result) == {'ok':True}
                else:
                    outcomes[case] = reply.get('observed') if type(reply.get('observed')) is bool else None
            except Exception as exc:
                if getattr(exc,'model_attempt_id',None):
                    measure(case,{'attempt_id':exc.model_attempt_id})
                outcomes[case] = False
            if fail_fast and outcomes[case] is not True: break
        outcomes['tool_calling'] = outcomes['named_tool_choice']
    return {'schema_version':2,**profile_identity(profile),'identity_sha256':identity_sha256(profile),
            'qualified_at':datetime.now(timezone.utc).isoformat(),'outcomes':outcomes,
            'measurements':measurements,'limitation':'Text/tool qualification only; untested capabilities remain null' if probe else
            'No configured qualification runner; all capabilities unverified'}


class GatewayProbe:
    """Probe adapter composed by the host: every paid probe uses the same ledger.

    Optional image, overflow, cancellation and vendor-specific probes stay null
    until the host supplies a bounded case through `extensions`. Extensions must
    call this gateway, never a provider directly.
    """
    def __init__(self, gateway, run_ref, *, extensions=None,deadline=None,max_output_tokens=64):
        self.gateway = gateway
        self.run_ref = run_ref
        self.extensions = extensions or {}
        self.deadline,self.max_output_tokens=deadline,max_output_tokens

    def __call__(self, case, payload):
        if case in self.extensions:
            return self.extensions[case](self.gateway,self.run_ref,payload)
        messages = [{'role':'system','content':'Railway qualification v1. Follow the specified output.'},
                    {'role':'user','content':'Return {"ok":true}.'}]
        from .composition import identity_sha256
        identity = identity_sha256(self.gateway.profile) if hasattr(self.gateway,'profile') else 'synthetic-test'
        kwargs = {'prompt_version':'qualification/2:'+identity,'max_output_tokens':self.max_output_tokens,'reuse':False}
        if self.deadline is not None:
            kwargs['deadline']=self.deadline
        tools, schema = None,None
        if case in ('named_tool_choice','forced_final','forced_route'):
            tools = [{'name':payload['name'],'description':'Qualification output','parameters':payload['schema']}]
            kwargs['tool_choice'] = payload['name']
        elif case == 'json_schema':
            schema = payload['schema']
        elif case == 'mid_system':
            messages += [{'role':'assistant','content':'Acknowledged.'},
                         {'role':'system','content':'Now return the word SECOND.'},
                         {'role':'user','content':'Follow the latest system instruction.'}]
        elif case not in ('repeat_prefix','usage_fields'):
            return {'unverified':True}
        role = 'eval.case' if self.run_ref['kind']=='job' else 'final'
        result = self.gateway.complete(role,messages,tools,schema,None,
                dict(self.run_ref,step='qualify:'+case),self.gateway.settings.role(role)['priority'],**kwargs)
        if case == 'mid_system':
            result['observed'] = result.get('output','').strip() == 'SECOND'
        if case == 'usage_fields':
            result['observed'] = all((result.get('usage') or {}).get(key) is not None
                                     for key in ('input','output'))
        return result

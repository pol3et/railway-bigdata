"""Bounded chat/responses adapters. The gateway alone invokes this transport."""
import json
import urllib.request
import asyncio
import time
import httpx
from copy import deepcopy
from .settings import ModelUnavailable

from .ledger import remaining
from .schema import compact_schema


QWEN_COURSE_TEMPLATE = 'qwen-course-chat-compat/1'


def qwen_course_compat(profile):
    """Explicitly opt in to the qualified Qwen course chat wire format."""
    return (getattr(profile,'name',None)=='course' and profile.adapter=='chat'
            and profile.model_id=='qwen3.8-27b'
            and profile.template_revision==QWEN_COURSE_TEMPLATE)


def build_request(profile, messages, tools, output_schema, images, max_output_tokens, tool_choice=None):
    if profile.reasoning_effort is not None and profile.adapter!='responses':
        raise ModelUnavailable('Reasoning effort requires the Responses adapter')
    messages = [dict(m) for m in messages]
    # The opted-in Qwen chat template accepts one leading system message.
    # Keep trusted system text ordered and preserve all non-system roles.
    qwen_compat = qwen_course_compat(profile)
    if qwen_compat:
        system = [m for m in messages if m['role'] == 'system']
        if any(set(m) != {'role', 'content'} or not isinstance(m['content'], str) for m in system):
            raise ModelUnavailable('Unsupported Qwen course system-message format')
        if system:
            # Generated catalogue/route metadata is JSON. Remove insignificant
            # whitespace only; preserve every key/value and every other role.
            def compact_metadata(content):
                if not content.lstrip().startswith(('{', '[')):
                    return content
                try:
                    parsed = strict_json(content)
                    return json.dumps(parsed, ensure_ascii=False, separators=(',', ':'))
                except (ValueError, TypeError):
                    return content
            messages = [{'role': 'system', 'content': '\n\n'.join(compact_metadata(m['content']) for m in system)}] + [
                m for m in messages if m['role'] != 'system']
    if tools:
        tools = [dict(tool, parameters=compact_schema(tool['parameters'])) for tool in tools]
    if output_schema:
        output_schema = compact_schema(output_schema)
    if images:
        kind = 'input_image' if profile.adapter == 'responses' else 'image_url'
        content = [{'type':kind, 'image_url':image if kind=='input_image' else {'url':image}}
                   for image in images]
        messages.append({'role':'user','content':content})
    if profile.adapter == 'chat':
        result = {'model':profile.model_id,'messages':messages,'max_tokens':max_output_tokens}
        if tools:
            result['tools'] = [{'type':'function','function':t} for t in tools]
            result['parallel_tool_calls'] = False
            # Reserve the existing output budget for visible tool arguments.
            # Other providers/profiles keep their existing behavior.
            if qwen_compat:
                result['chat_template_kwargs'] = {'enable_thinking': False}
        if output_schema:
            result['response_format'] = {'type':'json_schema','json_schema':{
                'name':'result','strict':True,'schema':output_schema}}
        if tool_choice:
            result['tool_choice'] = 'required' if tool_choice == 'required' else {'type':'function','function':{'name':tool_choice}}
    elif profile.adapter == 'responses':
        inputs = []
        for message in messages:
            if message.get('provider_items'):
                inputs.extend(deepcopy(message['provider_items']))
            elif message.get('role') == 'tool':
                inputs.append({'type':'function_call_output','call_id':message['tool_call_id'],
                               'output':message['content']})
            elif message.get('tool_calls'):
                if message.get('content'):
                    inputs.append({'role':'assistant','content':message['content']})
                inputs.extend({'type':'function_call','call_id':call['id'],**call['function']}
                              for call in message['tool_calls'])
            else:
                inputs.append(message)
        result = {'model':profile.model_id,'input':inputs,'max_output_tokens':max_output_tokens,'service_tier':'default'}
        if profile.reasoning_effort is not None:
            result['reasoning']={'effort':profile.reasoning_effort}
        if tools:
            result['tools'] = [{'type':'function',**t} for t in tools]
            result['parallel_tool_calls']=False
        if output_schema:
            result['text'] = {'format':{'type':'json_schema','name':'result','strict':True,'schema':output_schema}}
        if tool_choice:
            result['tool_choice'] = 'required' if tool_choice == 'required' else {'type':'function','name':tool_choice}
    else:
        raise ValueError('Unsupported provider adapter')
    return result


def strict_json(value):
    """Reject information-losing duplicate keys and non-JSON numeric constants."""
    def pairs(items):
        result = {}
        for key, item in items:
            if key in result: raise ValueError('Duplicate JSON key')
            result[key] = item
        return result
    def constant(_):
        raise ValueError('Nonfinite JSON value')
    return json.loads(value, object_pairs_hook=pairs, parse_constant=constant)


def normalize_qwen_document_nulls(profile, result):
    if not qwen_course_compat(profile):
        return result
    call=result.get('tool_call') or {}
    args=call.get('arguments')
    if result.get('validation_error') or call.get('name')!='docs_search' or not isinstance(args,dict):
        return result
    # 'null' and 'None' are observed provider serialization sentinels, not
    # valid timestamps, IDs, language enums, pages, or server-issued cursors.
    fields=('as_of','cursor','date_from','date_to','doc_type','document_id','language','page','project_id')
    changed={k:None for k in fields if type(args.get(k)) is str and args[k] in ('null','None')}
    if not changed: return result
    return dict(result,tool_call=dict(call,arguments=args|changed))


def normalize_response(profile, raw):
    output, calls = None, []
    if profile.adapter == 'chat':
        choices = raw.get('choices', [])
        if choices:
            message = choices[0].get('message', {})
            output = message.get('content')
            calls = [dict(c['function'], call_id=c.get('id')) for c in message.get('tool_calls', [])]
    else:
        chunks = []
        for item in raw.get('output', []):
            if item.get('type') == 'function_call':
                calls.append(item)
            elif item.get('type') == 'message':
                chunks.extend(c['text'] for c in item.get('content',[]) if c.get('type') == 'output_text')
        output = ''.join(chunks) if chunks else None
    validation_error = 'Parallel model tool calls are unsupported' if len(calls)>1 else None
    tool_call = None
    if calls:
        try:
            tool_call = {'name':calls[0]['name'],'arguments':strict_json(calls[0]['arguments']),
                         'call_id':calls[0].get('call_id')}
        except (ValueError,KeyError,TypeError):
            validation_error = 'Invalid tool arguments'
    if not calls and not output:
        validation_error = 'Provider returned an empty response'
    u = raw.get('usage')
    usage = None
    if u is not None:
        inp = 'prompt_tokens' if profile.adapter == 'chat' else 'input_tokens'
        out = 'completion_tokens' if profile.adapter == 'chat' else 'output_tokens'
        usage = {'input':u.get(inp),'cached':(u.get(inp+'_details') or {}).get('cached_tokens'),
                 'cache_write':(u.get(inp+'_details') or {}).get('cache_write_tokens',u.get('cache_write_tokens')), 'output':u.get(out),
                 'reasoning':(u.get(out+'_details') or {}).get('reasoning_tokens')}
    result={'output':output,'tool_call':tool_call,'usage':usage,'validation_error':validation_error,
            'provider_request_id':raw.get('id'),'ttft':None}
    if profile.adapter=='responses':
        result['provider_items']=deepcopy(raw.get('output',[]))
    return normalize_qwen_document_nulls(profile,result)


class HTTPTransport:
    def __init__(self, timeout=45, max_response_bytes=4_000_000):
        self.timeout = timeout
        self.max_response_bytes = max_response_bytes

    def __call__(self, profile, payload, *, deadline=None, cancel=None):
        if not profile.base_url or not profile.api_key:
            raise ValueError('Profile environment is unconfigured')
        from .composition import endpoint_url
        base = endpoint_url(profile.base_url, profile.name, profile.allow_http)
        endpoint = 'chat/completions' if profile.adapter == 'chat' else 'responses'
        deadline = min(deadline or float('inf'), time.monotonic()+self.timeout)
        async def send():
            async with httpx.AsyncClient(follow_redirects=False, timeout=remaining(deadline, cancel)) as client:
                async with client.stream('POST', base+'/'+endpoint,
                    json=payload, headers={'Authorization':'Bearer '+profile.api_key}) as response:
                    response.raise_for_status()
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        remaining(deadline, cancel)
                        data.extend(chunk)
                        if len(data)>self.max_response_bytes:
                            raise ValueError('Model response too large')
                    return normalize_response(profile, json.loads(data))
        async def bounded():
            task = asyncio.create_task(send())
            try:
                while not task.done():
                    await asyncio.wait({task}, timeout=min(.025, remaining(deadline, cancel)))
                return await task
            finally:
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        return asyncio.run(bounded())

    def list_models(self, profile):
        if not profile.base_url or not profile.api_key:
            raise ValueError('Profile environment is unconfigured')
        from .composition import endpoint_url
        base = endpoint_url(profile.base_url, profile.name, profile.allow_http)
        request = urllib.request.Request(base+'/models',
                    headers={'Authorization':'Bearer '+profile.api_key})
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None
        with urllib.request.build_opener(NoRedirect).open(request,timeout=self.timeout) as response:
            data = response.read(self.max_response_bytes+1)
        if len(data)>self.max_response_bytes:
            raise ValueError('Model list too large')
        return [row['id'] for row in json.loads(data).get('data',[])]

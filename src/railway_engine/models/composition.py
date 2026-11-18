"""Single live-profile resolver. Identity comes from configuration, never a record."""
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
import warnings

from .settings import Profile, ModelUnavailable, load_settings

COURSE_KEYS = frozenset('RAIL_COURSE_'+name for name in (
    'BASE_URL','API_KEY','MODEL','MODEL_REVISION','SERVER_REVISION','TEMPLATE_REVISION',
    'INPUT_TOKEN_UPPER_BOUND','ALLOW_HTTP'))
CRITICAL = ('named_tool_choice','forced_final','forced_route','usage_fields')
PLANNING_CRITICAL = CRITICAL + ('forced_plan',)


def selected_profile_name(environ=None):
    env = os.environ if environ is None else environ
    if 'RAIL_MODEL_PROFILE' in env:
        name = env['RAIL_MODEL_PROFILE']
        if name not in ('course','hosted','scripted'):
            raise ModelUnavailable('RAIL_MODEL_PROFILE must be hosted, course or scripted')
        return name
    warnings.warn('Set RAIL_MODEL_PROFILE explicitly; legacy profile selection is deprecated', FutureWarning, stacklevel=2)
    return 'hosted' if env.get('RAIL_HOSTED_ENV_FILE') or env.get('RAIL_HOSTED_API_KEY') else 'scripted'


def load_profile_environment(name, environ=None):
    env = dict(os.environ if environ is None else environ)
    key = 'RAIL_'+name.upper()+'_ENV_FILE'
    filename = env.get(key)
    allowed = COURSE_KEYS if name == 'course' else {'RAIL_HOSTED_API_KEY','OPENAI_KEY'}
    if not filename or (name=='hosted' and 'RAIL_HOSTED_API_KEY' in env):
        return env
    values = {}
    try:
        with Path(filename).open('rb') as stream:
            data = stream.read(65537)
        if len(data) > 65536: raise ValueError()
        for line in data.decode('utf-8').splitlines():
            field, separator, value = line.strip().partition('=')
            field = field.strip()
            if field not in allowed: continue
            if not separator or field in values: raise ValueError()
            value = value.strip()
            if value[:1] in ('"', "'"):
                quote = value[0]
                end = value.find(quote, 1)
                if end < 0 or (value[end+1:].strip() and not value[end+1:].strip().startswith('#')): raise ValueError()
                value = value[1:end]
            else:
                value = value.split(' #',1)[0].rstrip()
                if '"' in value or "'" in value: raise ValueError()
            if '\x00' in value: raise ValueError()
            values[field] = value
    except (OSError, UnicodeError, ValueError):
        raise ModelUnavailable(key+' could not be loaded') from None
    if name=='hosted':
        if 'RAIL_HOSTED_API_KEY' in values or 'OPENAI_KEY' in values:
            env.setdefault('RAIL_HOSTED_API_KEY', values.get('RAIL_HOSTED_API_KEY', values.get('OPENAI_KEY')))
    else:
        for field, value in values.items(): env.setdefault(field,value)
    return env


def endpoint_url(value, name, allow_http=False):
    try:
        parts = urlsplit(value)
        if (not parts.hostname or parts.username is not None or parts.password is not None or parts.query or parts.fragment
                or any(c.isspace() for c in value) or parts.scheme not in ('https','http')):
            raise ValueError()
        if parts.scheme == 'http' and not (name=='course' and allow_http): raise ValueError()
        _ = parts.port
        path = parts.path.rstrip('/')
        suffix = '/chat/completions' if name=='course' else '/responses'
        if path.endswith(suffix): path = path[:-len(suffix)]
        return urlunsplit((parts.scheme,parts.netloc,path,'',''))
    except (ValueError,TypeError):
        raise ModelUnavailable('Invalid model endpoint or transport policy') from None


def prompt_digest():
    root = Path(__file__).resolve().parents[3]
    paths = (sorted((root/'config/prompts').glob('*.md'))
             + sorted(p for p in (root/'config/skills').rglob('*') if p.is_file())
             + sorted((root/'contracts/tools').rglob('*.json')))
    return hashlib.sha256(b''.join(str(p.relative_to(root)).encode()+b'\0'+p.read_bytes() for p in paths)).hexdigest()


def profile_identity(profile):
    return dict(profile=profile.name,provider=profile.provider,model_id=profile.model_id,
        model_revision=profile.revision,family=profile.family,reasoning_effort=profile.reasoning_effort,
        endpoint_sha256=hashlib.sha256((profile.base_url or '').encode()).hexdigest(),adapter=profile.adapter,
        server_revision=profile.server_revision,template_revision=profile.template_revision,
        role_setting_version=profile.role_setting_version,prompt_manifest_sha256=profile.prompt_manifest_sha256,
        configured_limits=profile.configured_limits)


def identity_sha256(profile):
    return hashlib.sha256(json.dumps(profile_identity(profile),sort_keys=True,separators=(',',':')).encode()).hexdigest()


def record_matches(profile, record, *, startup=False, require_critical=True, planning=False, routing=False):
    from jsonschema import validate, ValidationError
    try:
        validate(record,json.loads(Path(__file__).with_name('qualification.schema.json').read_text()))
    except (ValidationError,ValueError,TypeError): return False
    if not isinstance(record,dict) or record.get('schema_version') != 2 or not record.get('qualified_at'): return False
    if any(record.get(key)!=value for key,value in profile_identity(profile).items()): return False
    if record.get('identity_sha256') != identity_sha256(profile): return False
    if startup and (not profile.server_revision or not profile.template_revision): return False
    if planning:
        from railway_engine.ask.wire import planning_schema_sha256
        if record.get('planning_schema_sha256') != planning_schema_sha256(): return False
    if routing:
        from railway_engine.runtime.routing.model import routing_schema_sha256
        if record.get('routing_schema_sha256') != routing_schema_sha256(): return False
    critical = PLANNING_CRITICAL if planning else CRITICAL
    return not require_critical or all(record.get('outcomes',{}).get(key) is True for key in critical)


def resolve_profile(environ=None, *, profile_name=None, record=None, planning=False):
    name = selected_profile_name(environ) if profile_name is None else profile_name
    if name not in ('course','hosted'): raise ModelUnavailable('A live hosted or course profile is required')
    env = load_profile_environment(name,environ)
    prefix = 'RAIL_'+name.upper()+'_'
    if name=='hosted':
        for key, value in {'BASE_URL':'https://api.openai.com/v1','MODEL':'gpt-6-luna','REASONING_EFFORT':'low',
                           'INPUT_TOKEN_UPPER_BOUND':'262144'}.items():
            env.setdefault(prefix+key,value)
    if any(not env.get(prefix+key,'').strip() for key in ('API_KEY','MODEL','BASE_URL','INPUT_TOKEN_UPPER_BOUND')):
        raise ModelUnavailable('Selected model profile is incompletely configured')
    try:
        bound = int(env[prefix+'INPUT_TOKEN_UPPER_BOUND'])
        if not 1<=bound<=10000000: raise ValueError()
    except (TypeError,ValueError): raise ModelUnavailable('Invalid configured input token bound') from None
    if env.get(prefix+'ALLOW_HTTP','0') not in ('0','1'): raise ModelUnavailable('Invalid course HTTP opt-in')
    allow_http = name=='course' and env.get(prefix+'ALLOW_HTTP')=='1'
    profile = Profile(name,'openai' if name=='hosted' else 'course',env[prefix+'MODEL'],
        env.get(prefix+'FAMILY'),capabilities={'input_token_upper_bound':bound,'concurrency':1},
        adapter='responses' if name=='hosted' else 'chat',revision=env.get(prefix+'MODEL_REVISION') or None,
        base_url=endpoint_url(env[prefix+'BASE_URL'],name,allow_http),api_key=env[prefix+'API_KEY'],
        reasoning_effort=(env.get(prefix+'REASONING_EFFORT') or None) if name=='hosted' else None,
        allow_http=allow_http,server_revision=env.get(prefix+'SERVER_REVISION') or None,
        template_revision=env.get(prefix+'TEMPLATE_REVISION') or None,
        role_setting_version=load_settings().version,prompt_manifest_sha256=prompt_digest(),
        configured_limits={'input_token_upper_bound':bound,'concurrency':1,'basis':'configured; not measured'})
    if record is not None:
        if not record_matches(profile,record,planning=planning): raise ModelUnavailable('Qualification identity or critical checks do not match')
        profile.capabilities.update(record['outcomes'])
        # Recorded capability outcomes cannot enlarge owner-configured capacity.
        profile.capabilities.update(input_token_upper_bound=bound,concurrency=1)
    return profile


def scripted_profile(environ=None):
    """Explicit synthetic transport identity; never a course capability claim."""
    return Profile('hosted','scripted-test','scripted-test','scripted-test',adapter='responses',
        base_url='https://synthetic.invalid/v1',api_key='synthetic-no-provider-call',
        capabilities={'input_token_upper_bound':262144,'concurrency':1},
        server_revision='synthetic/1',template_revision='synthetic/1',
        role_setting_version=load_settings().version,prompt_manifest_sha256=prompt_digest(),
        configured_limits={'input_token_upper_bound':262144,'concurrency':1,'basis':'synthetic transport'})


def profile_display(environ=None):
    env=os.environ if environ is None else environ
    if selected_profile_name(env)=='scripted':
        return dict(model='scripted-test',model_notice='Scripted model · no real model call')
    profile=resolve_profile(env)
    return dict(model=profile.model_id,model_notice=env.get('RAIL_MODEL_NOTICE',''))

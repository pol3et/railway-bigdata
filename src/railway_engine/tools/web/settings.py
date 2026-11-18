"""Search credentials are read only by rail-web, from an explicitly mounted file."""
import os
import json
from pathlib import Path


def configured_provider(policy=None):
    if policy is None:
        policy = json.loads((Path(__file__).resolve().parents[4]/'config/roles.yaml').read_text())['external_search']
    name = policy['provider']
    if name == 'duckduckgo':
        from .duckduckgo import DuckDuckGoProvider
        return DuckDuckGoProvider(policy['providers'][name])
    if name == 'tavily':
        from .provider import TavilyProvider
        provider = TavilyProvider(load_key())
        provider.settings = dict(policy['providers'][name])
        return provider
    raise ValueError('Unknown web search provider')


def load_key():
    path=os.environ.get('RAIL_WEB_ENV_FILE')
    if not path:return None
    try:
        # No aliases or environment-value fallback. Ignore every other key.
        for line in Path(path).read_text().splitlines():
            name,sep,value=line.partition('=')
            if sep and name.strip()=='TAVILY_KEY':
                value=value.strip().strip('\"\'')
                return value if value and '\r' not in value and '\n' not in value else None
    except OSError:pass
    return None

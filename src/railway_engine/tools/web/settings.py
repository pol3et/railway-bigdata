"""Search credentials are read only by rail-web, from an explicitly mounted file."""
import os
from pathlib import Path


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

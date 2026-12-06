"""Operator data root: the one place that names the default external-data locations."""
import os
from pathlib import Path
from string import Template

DEFAULT_DATA_ROOT = '~/railway-data'


def data_root(env=None):
    """Directory holding raw captures, model caches and lane data (RAIL_DATA_ROOT)."""
    env = os.environ if env is None else env
    return Path(env.get('RAIL_DATA_ROOT') or DEFAULT_DATA_ROOT).expanduser()


def default_marker(env=None):
    """Default mounted-drive marker file, inside the data root."""
    return str(data_root(env) / 'README.md')


def expand(value, env=None):
    """Expand $VAR and ${VAR} (RAIL_DATA_ROOT always resolves) and a leading ~."""
    env = os.environ if env is None else env
    merged = dict(env)
    merged['RAIL_DATA_ROOT'] = str(data_root(env))
    return str(Path(Template(value).safe_substitute(merged)).expanduser())

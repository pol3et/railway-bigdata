"""Shared inert JSON embedding for offline labelling exports."""
import json


def script_json(value) -> str:
    """Escape HTML delimiters so untrusted evidence cannot close a script tag."""
    return (json.dumps(value, ensure_ascii=False, allow_nan=False)
            .replace('&', '\\u0026').replace('<', '\\u003c').replace('>', '\\u003e')
            .replace('\u2028', '\\u2028').replace('\u2029', '\\u2029'))

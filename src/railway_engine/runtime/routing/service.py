import json
from copy import deepcopy
from pathlib import Path
from railway_engine.runtime.prompts import load_prompt

ROOT = Path(__file__).resolve().parents[4]


def router_messages(question, *, task, selection, skills=(), references=()):
    # Only allowlisted host state crosses this boundary. History, titles,
    # passages, results and arbitrary keys are deliberately not inputs.
    state = {k: deepcopy(task[k]) for k in ("intent", "metric_id", "period_from", "period_to") if isinstance(task, dict) and k in task}
    selected = [{k: s[k] for k in ("widget_id", "version", "render_hash", "kind") if k in s} for s in selection]
    cards = [dict(id=s.id, **deepcopy(s.manifest['card']), requires=deepcopy(s.manifest['requires']))
             for s in sorted(skills, key=lambda s: s.id)]
    return [dict(role="system", content=load_prompt(ROOT / "config/prompts/router.md")),
            dict(role="user", content=json.dumps(dict(question=question, task=state, skills=cards, selection=selected,
                **({'references':deepcopy(references)} if references else {})), sort_keys=True))]

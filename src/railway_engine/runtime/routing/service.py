import json
from pathlib import Path
import re
from railway_engine.runtime.prompts import load_prompt

ROOT = Path(__file__).resolve().parents[4]
ALLOWED = ("statistics", "out_of_scope")


def router_messages(question, *, task, selection):
    # Only allowlisted host state crosses this boundary. History, titles,
    # passages, results and arbitrary keys are deliberately not inputs.
    state = {k: task[k] for k in ("intent", "metric_id", "period_from", "period_to") if isinstance(task, dict) and k in task}
    selected = [{k: s[k] for k in ("widget_id", "version", "render_hash", "kind") if k in s} for s in selection]
    return [dict(role="system", content=load_prompt(ROOT / "config/prompts/router.md")),
            dict(role="user", content=json.dumps(dict(question=question, task=state, allowed=list(ALLOWED), selection=selected), sort_keys=True))]


def route(question):
    text = question.casefold()
    if any(word in text for word in ("ratio", "divide", "scalar gap", "audit", "report says", "index", "average")):
        return "out_of_scope"
    if re.search(r"\b(rail|railway|passenger|bahn|personen|verkehr|kilometres|kilometers)\b", text):
        return "statistics"
    return "out_of_scope"

# Explicit web leads

`rail-web` is an isolated, host-only MCP service. The API sends a saved offer's
public query and authenticated scope. The browser sends IDs only. There is no
model call, automatic search, provider retry, or evidence write in this service.

The active `web-search` skill/2 bundle pins this host capability: no model role,
zero model/output budget, one tool and twenty seconds. Its closed schema variant
does not relax the statistical recipe, rule-pack or operation constraints.
Both the skill and generic model-tool builders reject exposing `web_search` to
a model. Ordinary conversation routing cannot select it. Only a checked ledger
reservation authorizes the service to dispatch its saved query.

Start with `python -m railway_engine.tools.web serve --host 0.0.0.0 --port 8003`.
Compose supplies `RAIL_WEB_SEARCH_DATABASE_URL` for the restricted executor and
mounts the owner-managed `RAIL_TAVILY_ENV_FILE` only into this service. Its only
accepted credential name is `TAVILY_KEY`; no alias or environment-value fallback.
The application reads the mounted path through `RAIL_WEB_ENV_FILE`. Do not share
this file with a model service; bootstrap rejects matching file paths. A missing
key is a healthy but unavailable service and disables the button.

Bootstrap pins `config/roles.yaml.external_search` in `ops.admin_action`. The
default is three searches per conversation, fifty campaign credits, and two
reserved credits per call. Changing campaign identity or limits is a reviewed
policy change. Restarting the service never resets its ledger.

An offer is available only after checked numbers and a successful empty stored
retrieval. It is bound to the durable parent answer. One offer admits at most one
request, including retries with a new request ID. Reservation commits before
network I/O. Settlements and sanitized leads commit atomically. Unknown usage,
timeouts and interrupted sends retain their reservation. A reported cost above
the reserved amount stops further campaign admission. An unfinished attempt
blocks concurrent dispatch and requires receipt-backed administrative
reconciliation through `ops.web_reconcile`; it is never aged out or retried.

Keep records explicit consent in `acq.web_keep` and returns `pending_capture`.
No capture worker for web leads is registered in this cut. The interface says
“Saved reference; capture pending.” This queue must be drained by acquisition
only after format, rights and runner safeguards exist. Existing answers never
gain evidence from a kept reference automatically.

Provider contract: <https://docs.tavily.com/documentation/api-reference/endpoint/search>.
One advanced search requests at most five leads, preferred domains with open-web
fallback, dates only when explicitly supplied, usage, and no generated answer or
raw content. Published dates are provider estimates, not event dates.

Verification: `./scripts/check WS`, `./scripts/check-contracts`, and
`tests/engine/WS/proof.py --case all --out <text-evidence-directory>`.
The test-only Compose file owns project `b-web-search`, ports 55503/3503, and removes
its resources in `finally`. Its browser fixture uses the real explanation loop
and SQL calculator over labelled synthetic cells. The live case accepts only
`--max-search-credits 2`, mounts `RAIL_HOSTED_ENV_FILE` solely in `rail-web`, and
writes an attempt marker that prevents accidental reruns. Never delete that
marker to bypass the single-call authorization.

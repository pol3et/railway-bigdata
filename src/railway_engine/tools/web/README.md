# Consented web discovery

`rail-web` returns **untrusted references**, never statistical values, quotations
or stored evidence. A saved, authorized offer and an explicit click are required.
Replays read the existing receipt. Keep records a pending acquisition request;
capture, rights checks and later evidence use retain their existing boundaries.

## Service operation

Start with `python -m railway_engine.tools.web serve --host 0.0.0.0 --port 8003`.
Compose supplies `RAIL_WEB_SEARCH_DATABASE_URL` for the restricted executor.
The browser sends IDs only; the API supplies the saved public query and
authenticated scope. The host-only `web-search` skill pins one tool, no model
role or model budget, and a twenty-second deadline. Model tool builders reject
exposing `web_search`; a committed ledger reservation authorizes dispatch.

For Tavily, Compose mounts the owner-managed `RAIL_TAVILY_ENV_FILE` only into
`rail-web`, which receives its path as `RAIL_WEB_ENV_FILE`. The sole accepted
credential name remains `TAVILY_KEY`, without aliases or environment-value
fallback. Never mount the credential file into a model service. A missing key
disables Tavily. Health reports local configuration, not upstream reachability.

## Provider configuration

`config/roles.yaml` → `external_search.provider` selects exactly `tavily`
(default) or `duckduckgo`. There is no automatic fallback between providers. The
normal bootstrap installs this policy through `ops.web_policy_set`; apply the
appended migration, rebuild the runtime with the lockfile, and restart `rail-web`
when changing provider or execution settings. A changed policy invalidates old
unspent offers; saved receipts stay readable.

Each entry in `external_search.providers` has independent `session_searches`
(per conversation, within the campaign) and `campaign_searches` ceilings. Every
reserved search counts, including cancellation or failure. A retry belongs to
that bounded search, so DuckDuckGo's default ceiling is at most two network
attempts per reserved search. SQL serializes reservation/settlement and allows
only one search at a time per campaign. A missing settlement blocks further
dispatch instead of silently releasing it.

Unknown paid usage retains its reservation; a reported paid overrun stops
further campaign admission. An unfinished attempt requires receipt-backed
administrative reconciliation through `ops.web_reconcile`. Restarting the
service does not reset limits or release that attempt.

| Provider | Conversation | Campaign | Credit reservation | Execution |
| --- | ---: | ---: | ---: | --- |
| DuckDuckGo | 3 searches | 50 searches | 0 | 5-second attempts, at most 2, 1-second backoff |
| Tavily | 3 searches | 25 searches, 50 credits | 2 | Existing single advanced REST request |

Changing a numeric SQL budget alone does not require a service restart. Changing
the provider, per-call cost, timeout, attempts or backoff does: a mismatched
service fails closed. DuckDuckGo failures have known zero credit cost; uncertain
Tavily receipts retain their reservation. Only Tavily reads the existing isolated
credential file. No model calls are involved.

## DuckDuckGo boundary and limitations

The pinned [ddgs 9.16.1](https://pypi.org/project/ddgs/9.16.1/) library uses the
DuckDuckGo backend only, one page, five results and TLS verification. It runs
headlessly in a child with a minimal environment; deadline/cancellation kills
and reaps that child. Response output is capped at 256 KiB. The adapter checks
the pinned engine and disables [primp redirects](https://pypi.org/project/primp/2.0.1/)
before dispatch. It never fetches result URLs.

Preferred domains reorder returned leads; they do not exclude other public
sources. Publication dates remain unknown. Arbitrary publication-date filters
are unsupported and fail closed instead of being silently dropped. Empty
results, upstream errors and throttling are distinct when the library permits;
an ambiguous upstream exception is reported as failure, never as proof that
the web has no relevant material. Rate/provider errors allow one bounded
backoff retry; timeouts stop the search. No CAPTCHA bypass or paid retry exists.

The library is MIT-licensed and describes educational use. Its licence does not
grant rights to the search service or result content. [DuckDuckGo terms](https://duckduckgo.com/terms)
and [acceptable use](https://duckduckgo.com/acceptable-use) apply. No guaranteed
numeric rate allowance or availability SLA was found; the configured ceilings
are local policy, not a promise from DuckDuckGo. Search can be blocked.

## Verification

Run `./scripts/check WS`, `./scripts/check U` and `./scripts/check-contracts`
with the lane's test database URL and `PYTHONPATH=$PWD/src`. WS uses fake network
responses and real disposable PostgreSQL databases for authorization, separate
provider limits, upgrades and the API → MCP → ledger → Keep path. The standalone
`tests/engine/WS/ddg_smoke.py` checks the real headless worker and native dependency
in a network-disabled container using `recorded_ddg_worker.py` as its network double.

The existing Tavily proof remains `tests/engine/WS/proof.py --case all --out
<text-evidence-directory>`. Its separate `--case live` requires an explicitly
authorized two-credit cap and an attempt marker preventing accidental reruns;
never delete that marker to retry uncertain billing. This lane did not run it.

Optional real-network check (never required by the deterministic suite):

```sh
RAIL_DDG_LIVE_SMOKE=1 PYTHONPATH=$PWD/src .venv/bin/python -m pytest tests/engine/WS/test_duckduckgo.py::test_live_duckduckgo_smoke -q
```

Statistics-gap discovery offers are not added here. Current offers originate
from checked explain-change answers after successful empty held-document search.
The Hungary investigation recommends compiled held-source alternatives first,
then explicit discovery when those cannot meet the requested scope.

DuckDuckGo stays opt-in: on 18 November 2026 its HTML endpoint answered this
development host with an HTTP 202 challenge page, so live success is not
qualified. Switch the default only after `RAIL_DDG_LIVE_SMOKE=1` passes on the
host that will serve it.

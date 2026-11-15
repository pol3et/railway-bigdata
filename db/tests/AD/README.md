# Lane AD acceptance

Uses P's checksummed, manifest-ordered migration runner with merged owners
DA/DB/DC/T/S/G/R/J/H. No private migrations, extra grants, mock service, or
provider stand-in. Synthetic fixture rows are confined to a uniquely named
disposable database, dropped after the suite. They are not course data.

From this worktree:

```sh
uv sync --frozen --group dev
RAIL_TEST_POSTGRES_PORT=55448 docker compose --env-file /dev/null -p eng-ad \
  -f infra/containers/compose.test.yaml up -d --wait
RAIL_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55448/postgres \
  ./scripts/check AD -q -s --tb=short \
  --basetemp=<home>/.cache/agents/pytest/eng-ad
RAIL_TEST_POSTGRES_PORT=55448 docker compose --env-file /dev/null -p eng-ad \
  -f infra/containers/compose.test.yaml down --volumes --remove-orphans
```

Only Postgres publishes a host port, loopback 55448. The browser fixture extends
P's actual pinned admin service, replaces its migration dependency with the test
database, and applies the production AD command override. It starts and removes
that private service automatically. The connection is an actual `admin_ro`
login, not a superuser using `SET ROLE`.

Playwright is already locked in the dev group. Supply an installed browser via
`RAIL_TEST_CHROMIUM_EXECUTABLE` if its bundled Chromium revision is unavailable;
the test fails rather than skipping or downloading a browser. The recorded Mac
acceptance used:

```sh
export RAIL_TEST_CHROMIUM_EXECUTABLE='<home>/Library/Caches/ms-playwright/chromium-1254/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'
```

On Docker Desktop, unpublished container addresses are not directly routable
from the host browser. Playwright's request routing relays actual HTTP bytes to
the private pgweb process using `docker exec ... curl`. There is no proxy listener,
fake response or alternate application. The Chromium page loads pgweb's real
assets, selects every native Template menu item, runs it, checks current results,
and displays a denied DELETE. Separately, direct SQL tests prove nine mutation
paths fail under `admin_ro` without client read-only mode.

`RAIL_AD_BROWSER_EVIDENCE_DIR` optionally saves a storage-result screenshot to a
scratch directory. Keep images outside `.ship/`.

The four named plan tests cover executable saved SQL, actual role denial, storage
reconciliation and visibility of failed/held runs. Additional checks cover
native query discovery, current feedback, message-count fanout, signed ledger
accounting, real H backlog items and deterministic exports. Expected synthetic
totals: seven run attempts; seven registered files, 444 bytes, 384 present and 60
removed; settled 600, outstanding reservation 2000, adjustment -50, liability
2550 micro USD. No model or external data call is made by these checks.

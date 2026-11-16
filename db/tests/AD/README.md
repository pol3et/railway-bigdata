# Lane AD acceptance

Uses P's checksummed migration runner with the complete authoritative manifest.
No private migrations, extra grants, mock service, or provider stand-in. Synthetic
fixture rows live in a uniquely named disposable database, dropped after the suite.
They are not course data.

From this worktree:

```sh
./scripts/check AD -q -ra
# Optional private port override (never the shared server's 55430):
RAIL_AD_TEST_POSTGRES_PORT=55449 ./scripts/check AD -q -ra
```

The session fixture starts and removes its private `eng-ad-scope-test` compose
project and volume. Only Postgres publishes a host port, loopback 55448 by default.
The fixture overrides `RAIL_TEST_DATABASE_URL` locally so seeded rows and pgweb
use this same database; it never sets `RAIL_TEST_POSTGRES_PORT`. The browser
extends P's pinned admin service and applies the production AD command override.
Its connection is an actual `admin_ro` login, not a superuser using `SET ROLE`.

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

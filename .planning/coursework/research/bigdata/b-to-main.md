# Engine preparation for main — 2026-11-16

Local research: config/models/rates.json, models/settings.py, models/cli.py,
models/composition.py, tests/engine/BS/test_profiles.py and test_qualification.py.
The default course manifest has no rate; the loader already requires an explicit
no-charge basis for zero course cards. Bind a zero-only course template to the
configured model; preserve paid/hosted identity checks and HTTP opt-in defaults.
Use the existing local stub and real PostgreSQL ledger for regression evidence.
No external API claims, hosted calls, or owner credential reads are required.
Checks: check-contracts, BS (profiles), G (gateway/settings), B (source acquisition), ST (startup/stream).
Documentation sources will be merged engine code and committed evidence only.

## Executed verification

2026-11-16, this worktree, Python 3.12.15 from the existing eng-int environment;
PYTHONPATH points to this worktree's src. Every check used
`RAIL_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55430/postgres`.
No RAIL_TEST_POSTGRES_PORT was set; no hosted calls were made.

| Command | Executed result |
| --- | --- |
| `./scripts/check-contracts` | 62 passed |
| `./scripts/check BS` | 74 passed |
| `./scripts/check G` | 68 passed |
| `./scripts/check B` | 44 passed |
| `./scripts/check ST` | 30 passed; 6 legacy profile-selection warnings |

Initial system Python lacked pytest; reused the existing Python 3.12.15 environment.
Initial contracts check lacked TypeScript; reused the cached compiler at
`~/.cache/agents/typescript/b-truth-tf/node_modules/.bin` via PATH, then passed.
The first BS run exposed startup's identity-free card validation; the loader now
validates the public template without credentials, and startup binds/provisions
it after the container returns its public model identity. The final BS run passed.
Its local stub qualification test records six calls and nonempty zero-amount
spend entries using the default course card. This is not live course qualification.

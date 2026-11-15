# Verified frozen legacy import (lane I)

This synchronous migration command reads the frozen development corpus. It does
not collect new data, train a model, or make human labels. The seed and its builder
remain unchanged. The fixed seed SHA-256 is pinned in `__init__.py`; each held
source file is checked against its declared hash before publication. Inputs stay
in memory after verification, so a second file read cannot substitute new bytes.
All import writes use the migration identity, in a single SQL transaction (or a
savepoint inside the caller's transaction). A transaction-scoped manifest lock
and append-only `ops.admin_action` receipt make reruns and concurrent calls inert.
No business table is added by migration 0022.

## Command

P discovers `railway_engine.<component>.cli:main`. Use:

```sh
python -m railway_engine seed_import import --manifest /absolute/path/to/prototype/datasets/seed.json
```

The plan's **future** `seed import` alias is absent from P's fixed loader. Adding
it requires P-owned wiring; lane I does not add files outside its owned package.
`python -m railway_engine.seed_import import ...` also works.

`RAIL_MIGRATOR_DATABASE_URL` must identify the trusted migration role, which can
`SET ROLE data_owner`. `RAIL_RAW_ROOT` must already exist on the T9 drive, with
`<data-drive>/README.md` present. No fallback or `.env` read occurs. Apply manifest
migrations before running; do not run this command from a migration. By default
it writes the accounting projection to `output/seed-import/accounting.json`.
`--out` chooses another text evidence destination. `--verify-only` checks and
reconciles the input without opening a database or publishing rows; its output
explicitly has `published=false`.

When the larger historical handoff is present, supply `--handoff /absolute/path/to/railway_statistics.csv
--handoff-sha256 a1d5d633884426370d483e1211eaee1916d7743ae60f6c3d50685c2e45ddf2d1`.
It is registered as `legacy_export`, `unique_derived`. No evidence, observation,
reading or answer-eligible row refers to its contents. A different/added handoff
cannot silently alter an already completed import.

## Reconciliation and provenance

All 404 IDs have an action/reason and map to canonical record and
`entity_identifier` IDs (`legacy_seed`, namespace = legacy source). Statistical
IDs attach to the source-document entity anchor because the shared identifier
schema references entities; the manifest separately identifies each observation.
Publishers have distinct sources, datasets and series even when two publishers
share the same derived CSV bytes. Original-backed records use `inherited`;
102 derived rows and the research transcription use `inherited_unverified`.
Derived CSV evidence is a transcription of unavailable publisher bytes. Its
retained CSV artifact is never labelled as an original publisher response.

JSON-stat expands the entire stored response: 88 freight and 280 network cells.
**These actual frozen files contain no absent cells.** Synthetic tests separately
prove absent/suppressed cells stay explicit nulls. The workbook adds 114 ERA
cells, national ODS adds one, and derived CSV adds 102: 585 observations. Numbers
come from JSON decimal lexemes, XLSX/ODS XML values, CSV fields and namespaced TED
XPath text; no numeric value is parsed through binary floating point. Exactly
two `contract_value` balances preserve EUR cents, unknown price basis and the
B0106-01 scope; their difference is not a payment or project cost. Reconciliation
retains seed and source values, including 35 corrected float-rounded ERA values.

The five saved web records become excerpt/transcription documents, passages,
attributed statements and claims. Exact quotes are verified against these stored
excerpts, not unavailable web editions. Publication dates keep day/month
precision separately from capture time. The conditional forecast and its
limitations remain explicit; no forecast-attainment or cost verdict is imported.

The four old code edges use predicates outside the frozen assertion enum
(`tested_by`, `compared_with`, `conditional_on`, `modified_to`). They are stored
as **undecided coarse `about` candidates**, with the exact original edge in
`method_ref`, proposal features, subject references and receipt. No original predicate is discarded
or treated as an accepted equivalent. `legacy_rule@1` has null scores and
probabilities; no reviewer, verdict or decision is invented. The existing H
registry's `match.passage_about_project` kind holds the pending candidates;
H's interactive intake currently enables only contract/funding creation, so
these generic migrated edges are not claimed to have a completed review UI.

R handles content-addressed durable bytes and verified reopening; T handles
canonical publication, record clocks and as-of selection. If a process dies
between file rename and outer SQL commit, R's bounded orphan reconciliation
applies. This lane does not claim a distributed atomic filesystem transaction.

## Reproduce verification

Use the unchanged seed in its original location (this engine branch does not
track `prototype/`), and a disposable server with only loopback port 55449:

```sh
uv sync --frozen --group dev
RAIL_TEST_POSTGRES_PORT=55449 docker compose --env-file /dev/null -p eng-i -f infra/containers/compose.test.yaml up -d --wait
RAIL_LEGACY_MANIFEST=/absolute/path/to/prototype/datasets/seed.json RAIL_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55449/postgres ./scripts/check I -q --basetemp=<home>/.cache/agents/pytest/eng-i
```

Only I's tests run. The database fixture delegates to P's migration runner with
owners DA/DB/DC/T/S/R/G/J/H/I; K's not-yet-landed reference file is excluded.
Tests create and drop their own databases and remove their own T9 directories.
`db/tests/I/acceptance.py --manifest ... --out ... [--handoff ... --handoff-sha256 ...]`
executes the actual CLI twice as `migrator`, compares receipts and checks typed
rows. Set `PYTHONPATH=.:src` to run that script. Stop/remove the lane Compose
volume afterward with the same project name and `down --volumes --remove-orphans`.

Local research: the frozen seed/originals and old relation definitions, M §3.16,
T/R/H interfaces and integration notes. Ref returned “Not enough credits”.
Fallback primary documentation:
[Python JSON decimal decoding](https://docs.python.org/3/library/json.html),
[PostgreSQL transaction-level advisory locks](https://www.postgresql.org/docs/18/explicit-locking.html#ADVISORY-LOCKS).

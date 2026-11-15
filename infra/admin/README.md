# Plain admin browser

P supplies the pinned pgweb 0.17.0 container, read-only `/queries` mount and
`RAIL_ADMIN_RO_DATABASE_URL` connection. S supplies `admin_ro` and the admin
views; R supplies `admin.v_storage`; H supplies review items and decisions.
This directory adds native pgweb Local Queries. It contains no admin application
or mutation controls, and publishes no port.

Apply the AD override after P's root Compose file, with the owner's connection
already in the environment:

```sh
docker compose --env-file /dev/null -p railway-engine \
  -f compose.yaml -f infra/admin/compose.yaml up -d admin
```

The override keeps P's read-only, locked-session, no-SSH flags and adds
`--queries-dir=/queries/queries` and a ten-second query timeout. P's current
`scripts/dev` uses only the root Compose file: its owner must include this
override (or add the query-directory flag to the base service) during integration.
Mounting `/queries` alone does not activate pgweb's Local Queries menu. Access
the browser through the platform's private admin connection; this lane adds no
host listener.

In pgweb, open the **Query** tab, choose a **Template**, then **Run Query**.
All sixteen templates are available only for the `admin_ro` connection in
read-only mode. Database grants also deny mutations when client read-only mode
is absent. Do not connect the browser with a migration or writer role.

`saved-queries.sql` is the canonical SQL catalogue. `queries/*.sql` are
deterministic native pgweb exports. After editing a named block:

```sh
.venv/bin/python infra/admin/export_queries.py
.venv/bin/python infra/admin/export_queries.py --check
```

Queries 01–03 show flows, jobs and attempts, including failed/held attempts and
their errors/hold reasons. An attempt is a run row; retries remain separate.
Direct submissions have a NULL flow key. Queries 04–07 show conversations,
messages, current feedback (including `cleared`) and cases. Message counts are
exact and do not multiply when feedback has several historical rows.

Queries 08–09 retain signed integer micro-dollar ledger amounts. Settlements,
outstanding reservations (reservation plus release) and adjustments are separate.
Unknown usage retains its reservation. Liability includes all signed entries;
it is not a claim of known paid spend or a provider's remaining budget.

Queries 10–11 use S's backlog definition: no applied decision. They do not claim
that an unconfirmed proposal or an imported verdict has been applied.
Queries 12–13 group registered storage by retention class, source and present/
removed state, with last-use instants and individual hashes. Sum only `present`
bytes for current registered use. Removed artifacts retain provenance; dry-run
cleanup does not remove them. These are register totals, not a filesystem scan
or a claim that every registered byte has just been verified on disk.

Queries 14–16 add documents, sources and host budgets. Empty results are valid.
Details have a stable order and a 200-row preview limit; edit the SQL to page or
filter further. Aggregate queries cover all matching rows. No deferred table is
referenced. No example overview numbers are seeded by the application.

Acceptance and the private-browser test relay are documented in
[`db/tests/AD/README.md`](../../db/tests/AD/README.md).

Configuration research: Ref returned `Not enough credits`; the fallback was the
official versioned pgweb source:

- [Options and default query directory](https://github.com/sosedoff/pgweb/blob/v0.17.0/pkg/command/options.go)
- [Native query metadata and role/mode filtering](https://github.com/sosedoff/pgweb/blob/v0.17.0/pkg/queries/metadata.go)
- [Local query file loading](https://github.com/sosedoff/pgweb/blob/v0.17.0/pkg/queries/store.go)

Acceptance exercises the actual pinned image; these references are not execution
evidence by themselves.

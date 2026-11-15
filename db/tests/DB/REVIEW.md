# DB table and constraint review matrix

Scope: migrations 0008–0013, 42 business tables. Source: data-model specification
M §§3.5–3.9, 3.18, 7.2–7.3; PLAN wave-zero contracts; rulings F2/F4/F5/F7/F15.
No production fixture, collector, parser, canonical writer, reviewer UI or serving
view is implemented here. Every listed table is owned by `data_owner` and rejects
UPDATE, DELETE and TRUNCATE with the shared statement trigger. Every declared FK
uses DELETE RESTRICT. No tier-3 table is created.

## Mechanical review

`record` below means a fixed, non-null discriminator and composite FK to
`core.record(id,kind)`. Representation tables deliberately have no record envelope.

| Table | Key / references | Local checks and indexes |
|---|---|---|
| stats.series | UUID; unique dataset/series key; dataset, parent series | generated required A/Q/M frequency; dimensions object; positive multiplier; paired derivation fields |
| stats.observation | record; series; unique id/series/period | finite numeric; value XOR missing reason; publisher-only vocabulary; raw flags preserved; period syntax/range; content hash; series/period and flags indexes |
| stats.edition_observation | reading/series/period; evidence; observation/series/period FK | present iff observation exists; absent has no observation; composite FK enforces X5 |
| entity.entity | record; origin source; unique present source/namespace/key | entity type enum; paired native key fields |
| entity.entity_name | record; entity | name kind; nonempty name; generated normalisation and lookup index |
| entity.entity_identifier | record; entity | reported/verified/disputed; nonempty range; lookup index, deliberately no cross-entity uniqueness |
| entity.organisation | record; entity; optional publisher source | F4 fields preserved |
| entity.project | record; entity | scope, project kind, country codes |
| entity.funding_record | record; entity; programme identity | grant/cohesion operation/recovery milestone |
| entity.contract | record; entity; source; document | document FK installed after document table exists |
| entity.party_role | record; party/context identities | F4 roles enum; qualifiers object |
| fact.statement | record; subject/value record; prior statement | one typed value; subject ID or label; role enum; finite number; no self supersession |
| fact.money_flow | record via `record_kind`; entity identities | business `kind` remains money-kind enum; finite exact amount and raw text; ISO-shaped currency; context ID or label |
| fact.claim | record; passage; speaker; statement | modality/polarity; quote required; confidence 0–1; verified defaults false |
| fact.assertion | record; subject/object records | predicates/basis; score 0–1; no self link; no mutable status column |
| fact.assertion_evidence | assertion/evidence/role | supports/contradicts/matched_on |
| doc.document | UUID; unique edition/artifact; issuer | document types, retention/display enums; full capture/excerpt display default |
| doc.parse_run | reading FK/PK; optional output artifact | status, JSON object containers, finite duration |
| doc.page | reading/page; parse run; image/OCR artifacts | positive page/size, quadrant rotation, page status/confidence |
| doc.passage | UUID; unique reading/ordinal; document, evidence, reading/page | same-edition trigger; offsets; PDF and normalised boxes; strength/rights enums |
| doc.doc_table | UUID; unique reading/table key; reading/document/passage | composite FK prevents mixing readings/documents |
| doc.table_cell | table/row/column; evidence | value XOR reason; finite numeric; publisher reasons plus not_yet_published; box/strength checks |
| doc.chunk | UUID; unique reading/ordinal; document/reading | same-edition trigger; generated language-configured tsvector; GIN keyword index; qualified BM25 per language |
| doc.chunk_passage | chunk/passage; unique chunk/ordinal | positive span; trigger requires same reading/document and offsets within chunk |
| doc.chunk_embedding | chunk/model/revision | positive dimension; input hash; ready iff vector present; vector dimensions match |
| doc.reader_cell | UUID; unique reading/table/row/column; reading/page; comparison run | F2; finite normalised number; boxes; independent shadow reading retained |
| catalog.column_semantics | UUID; unique semantics key/version | measure/rollup/status enums; positive scale; flag-rules object |
| catalog.metric | UUID; unique metric key/version; semantics and ratio metrics | version and lifecycle |
| catalog.metric_binding | UUID; unique binding key/version; metric/dataset/semantics/parent | frequency; conversion scale/offset; JSON object containers |
| catalog.preference_policy | UUID; unique policy key/version; metric | ties enum; nonnegative tolerance; scope object |
| catalog.preference_rule | policy/ordinal; unique policy/binding | condition mode; version and lifecycle |
| catalog.term | UUID; unique normalised term/language/target/version | target/origin/status enums; generated normalisation and tsvector; GIN |
| review.item_kind | key | label space; automation defaults false; funding/contract rejection cannot be enabled |
| review.proposer_version | UUID; unique proposer key/version | method/status; prompt hash; future training reference nullable |
| review.policy_version | UUID; unique policy key/version; kind/proposer/approver | bands default off; audit fraction; on requires approval |
| review.item | UUID; kind/subject/workspace/prior item | payload hash; origin; inclusion probability; subject index |
| review.proposal | UUID; item/proposer/model call/run | probability; finite score; hash; unique item/id for decision FK |
| review.bundle | UUID; unique hash | nonempty item array; assignment; timestamp ordering |
| review.verdict | UUID; item/bundle/person; unique item/person/revision | human identity required; positive revision; time nonnegative |
| review.decision | UUID; item/policy/person/effect; same-item proposal/verdict/reversal | exactly one actor; basis/actor and basis/label consistency; reversal reference; rejection/label/policy guard; time index |
| eval.case_pool | case ID/version | pool enum; payload/hash; immutable |
| eval.case_exposure | UUID; composite case/version FK | exposure-kind enum; lookup index |

## Semantic decisions and integration boundaries

- `fact.money_flow.kind` is already the specified business money kind. Its envelope
  discriminator is `record_kind`; every other typed table uses `kind`.
- X5 is enforced by a composite FK, rather than a redundant match trigger. It also
  protects a referenced observation's key against subsequent schema extensions.
- Catalogue term uniqueness includes `version`: the prose's unversioned unique
  key conflicts with its requirement that changed catalogue versions coexist.
- `programme_id` references the generic entity identity. The specialised
  `entity.funding_programme` table remains deferred. Nullable future structure,
  calibrator, training and promotion IDs have no FK to missing tables.
- Source identities use the specified unique native key. Canonical writers must
  resolve existing identities rather than reinsert them on a reparse.
- Column-specific JSON containers are checked as objects here. Closed schema
  validation is performed by the C contracts and T/K/H writer paths; these
  migrations do not invent local copies of those schemas. Reference arrays in
  bundles/bindings likewise need the owning writer's membership checks.
- Link state is the SQL-only `fact.link_status_at(R)` from M §3.9, including its
  deterministic `(decided_at,id)` ordering. H owns decision application and
  stronger intake rules. No status is stored on an assertion.
- `eval.dev_cases` has a security barrier, is owned by `view_owner`, and exposes
  only development rows. The evaluation role can read pools and append exposure;
  the prompt builder can only read the development view. H owns exposure and
  promotion guards, human confirmation and pre-label independence.
- T/S own primary-reading publication/serving predicates. DB verifies reading
  provenance, stores both reader outputs, and denies direct document-reader
  access. Its primary-only test query is not a production serving view.
- Embedding indexes need a registered model revision and dimension; F owns that
  registration. No arbitrary model is seeded by this schema lane.

## Reproduction

Only the disposable `eng-db` compose project is used. It publishes loopback port
55413, and no other host port. The image digest is pinned in the lane test compose.
The merged DA provider is required: there is no foundation stand-in or fallback.
The explicit test manifest applies 0001–0013 in its declared order. It and the
test runner remain stand-ins for C/P; no files are applied by discovery order.
The Python dependencies are test-local (`pytest`, `psycopg[binary]`); P owns the
repository dependency manifest.

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python pytest 'psycopg[binary]'
docker compose --project-name eng-db -f db/tests/DB/compose.yaml up -d --wait
.venv/bin/python -m pytest -q db/tests/DB
# Repeat: digest/version records skip previously applied migrations.
.venv/bin/python -m pytest -q db/tests/DB
docker compose --project-name eng-db -f db/tests/DB/compose.yaml down -v
```

After changing a migration before merge, recreate this disposable volume. The
harness refuses a changed digest rather than quietly accepting schema drift.
`public.db_lane_migration` is test-runner metadata, not a business table.

Research: Ref returned `Not enough credits`. The fallback consulted the official
[PostgreSQL constraints documentation](https://www.postgresql.org/docs/18/ddl-constraints.html)
for composite FKs, null checks and cross-table constraints.

Keyword indexes follow DA's recorded extension qualification. The built-in GIN
path was executed here; an image with a qualified BM25 extension was not
available. Conditional BM25 DDL follows the extension's
[official index documentation](https://github.com/timescale/pg_textsearch#creating-indexes).

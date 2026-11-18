# News and checked claims (N)

This package reads registered WARC responses without a browser, preserves their
main HTML text and DOM table cells, and publishes bounded model extractions as
attributed proposals. It never selects a preferred source or resolves a project
identity. There is no opt-out detector or excerpt-only storage path (F19).

## HTML

`read_warc(bytes, source_url, expected_sha=...)` requires exactly one successful
HTML response for the requested URL. It checks the WARC hash and bounds compressed
input, decoded response size and record count. HTTP charset, document metadata and
UTF-8 fallback preserve characters; script/style/navigation/footer/hidden content
is excluded. It extracts paragraphs, headings, lists, table cells/spans, byline,
publication-date metadata and language. Links remain data and are never fetched.

Each block retains its exact decoded DOM text, source XPath, element-local Unicode
positions and 32-character quote context. Long elements are split without dropping
text. `resolve_warc_region` resolves the locator against the captured response,
including its HTTP charset. `resolve_html_region` accepts the already extracted
HTML bytes and an optional encoding. XPath evaluation accepts only generated
absolute element paths. Blocks are native_verified, with instruction-like flags.

`NewsParser(storage, handoff, run_id=...).parse_structure(artifact_sha, hints,
policy)` implements C's parse port and returns a complete `doc-model/1`. HTML has
no invented PDF pages or images. DOM cells retain text, header status and spans;
numeric table normalization remains Q's work and is explicitly `not_run`.

`NewsPublisher(connection, storage, read_connection=...).publish(handoff,
edition_id, run_id)` publishes that HTML representation using T's real canonical
writer under registered `doc.parse@1`. Optional `reading_context` accepts the
existing parse/on-request processor, configuration and primary/shadow role.
The caller owns the transaction; storage must share its publication connection.
Use a separate explicitly supplied read-only metadata connection under deployment
roles. Document/passage/evidence policy is full original retention, cited excerpts
with the original source URL. The model retains C's R0–R4 handoff metadata; the
stored document carries `keep_full_show_excerpt_link`. Byline and raw issue date
are preserved in `doc.parse_run.reader_plan.metadata`.

**Job integration:** E's existing parse/on-request jobs dispatch saved WARC to
`NewsParseService` before constructing PDF services. `NewsParser` prepares the
verified HTML once, outside J's publication fence; `NewsPublisher` reuses it and
persists the complete closed `ParseResult` with the reading. Publication, job
completion and bounded embed/claim continuations share the fence. HTML has no
page-image call; PDF keeps its existing path and image contract. Page selections
are refused for HTML. No model role is qualified by this adapter.

The two reviewed press seeds explicitly register `source_kind: news`, so fresh
captures receive excerpt display. Seeding still uses `ON CONFLICT DO NOTHING`:
existing source metadata and earlier capture rights are not rewritten. An older
installation whose press rows were registered as `document` needs a reviewed,
new correctly typed source identity before recapture; source rows are append-only.
The parser refuses incompatible
capture rights rather than coercing them. See `docs/PARSER_HANDOFF_STATUS.md` for
the verified E/N/F/R/contracts results (271 passing checks).

## Claims

`register_processors(jobs)` registers the canonical `doc.claim_extract@1` manifest
on `batch.doc.claim_extract`, separate from interactive work. The payload is C's
unchanged `{reading_id, passage_ids, role, prompt_version, model, input_digest}`.
N limits each batch to ten passages; E already emits this form. Input hashes are
checked against the exact published model blocks, and passage/model text and
strength must agree. The original registered file must still be readable.
Generated text and superseded/non-primary readings cannot become claim sources.

J's Python manifest validator names identity placeholders `role_label/model_id`,
while C/E use `role/model`. The N registration adapter validates equivalent names,
then calls J's real immutable SQL registry with C's actual payload names. No private
payload aliases, registry update or budget bypass is used. All other manifest
fields are validated; use this adapter instead of passing the canonical JSON
straight to J's Python loader. C/J should unify this encoding at integration.

M6 uses only G's `Gateway.complete`, role `doc.claim_extract`, batch priority,
closed Pydantic output, `tools=None`, `images=None`, and one schema repair. A
number/date/money/modality prefilter avoids narrative calls. Each source slice is
at most 1,200 UTF-8 bytes with overlap; this conservatively bounds source tokens.
Text is datamarked, JSON-delimited and accompanied by metadata and language examples.
G handles qualification, reservation, accounting, retries and response reuse. N
never calls a provider directly or silently falls back to another profile.
M6 explicitly requests G's saved-response reuse, including on publication retries;
there is no private response cache or budget bypass.

Quote checks apply NFC, whitespace collapse, letter-only line-end hyphen joining,
and quote/dash unification, preserving case and digits. Unique matches map back to
original text/offsets, satisfying T's exact stored-substring constraint. Both the
model quote and recovered original are bounded to 400 characters. Value tokens,
locale separators, scale/unit/currency and supported date interval/precision must
agree. Decimal scaling is exact even beyond the default Decimal precision.
Ambiguous/missing quotes are rejected; mismatched numbers/dates, bare-value quotes,
lost/truncated conditions and future-as-fact cues require review. Condition checks
are conservative lexical checks, **not** the deferred M7 entailment model.
Unsupported expressions are review cases, never guessed values.

`ClaimService` uses J's fenced publication transaction. `ClaimPublisher` writes a
separate claim reading on the source edition, preserving capture time. Quote-valid
proposals retain source strength and page status; OCR/model text never acquires
native verification. Review cases retain the quote as text, with no authoritative
numeric/date value. Grounded budgets/contracts also produce exact `money_flow`
rows and a claim-linked statement reference; they never become payments. Other
amounts remain typed statements with extraction qualifiers. Conditions, reporting
chains, determination, interval precision and check status stay in qualifiers.

T exposes only the latest reading per processor/edition, so each new batch publishes
an immutable cumulative snapshot for that text reading and model/prompt setting.
Edition-scoped locking serializes batches. Older results remain immutable; replay
returns the stored exact result. Freshness is rechecked after T has acquired the
dataset publication lock. Failed/terminated publications leave no canonical rows,
and retries reuse the paid G response.

## Operation and evidence

P's actual command is:

```sh
python -m railway_engine component documents.news claims \
  --manifest output/checkpoint/documents.json \
  --model ACTUAL_PINNED_MODEL --prompt-version claims/1
```

The manifest is `{"documents": [<DocumentHandoff>, ...]}`. This command queues
already published primary text and reports missing parses. It does not fetch,
publish HTML, start workers or make model calls. `--wait` is optional and bounded
to 60 seconds. The component is also runnable as
`python -m railway_engine.documents.news claims ...`. P's dispatcher does not yet
provide the plan's illustrative `documents claims` alias.

The worker handler consumes public `RAIL_NEWS_CONFIG` JSON with exactly
`profile`, `qualification_sha`, `model_source_id`, `prompt_version`, `output_dir`.
Qualification is a real registered G artifact with the same model/profile identity.
Credentials come only from G's configured environment names. Other environment
names: `RAIL_JOB_DATABASE_URL`, `RAIL_ADMIN_RO_DATABASE_URL`, `RAIL_DATABASE_URL`,
`RAIL_RAW_ROOT`. The worker needs job_runner/doc_writer capability; the explicitly
bound storage/model connection needs R/G permissions. The known raw-schema grants
are an integration prerequisite, not bypassed here.

Each result registers its check report with R, includes rejection/review counts,
and optionally writes `claim-measurements/1` JSON under the configured small-output
directory (normally `output/checkpoint/claims`). The human sample lists at most 30
checks, with `reviewed=0` and `status=pending`; generating it never claims human
confirmation. A profile/model identity accompanies it. Live corpus accuracy,
human-labelled accuracy and the real opening dates require captured inputs and
actual qualified model/human runs; synthetic acceptance does not establish them.

Tests use real manifest migrations, PostgreSQL, T, R, J and G. Only source documents
and model wire replies are synthetic; no provider service stand-in remains. E/D's
own suites are not run or repaired by N. No model weights or hosted calls are used.
`lxml==6.1.3` is already in P's lock via document dependencies; P must include it
and N's `processors.json` in the worker package.

```sh
uv sync --python 3.12 --frozen
uv pip install --python .venv/bin/python 'lxml==6.1.3'
RAIL_TEST_POSTGRES_PORT=55451 docker compose --env-file /dev/null -p eng-n \
  -f infra/containers/compose.test.yaml up -d --wait
./scripts/check N -q -p no:cacheprovider --basetemp=<home>/.cache/agents/pytest/eng-n
RAIL_TEST_POSTGRES_PORT=55451 docker compose --env-file /dev/null -p eng-n \
  -f infra/containers/compose.test.yaml down -v
```

Research: local contracts/provider source first. Ref was out of credits; official
[warcio API](https://warcio.readthedocs.io/en/latest/api.html) and
[lxml parser documentation](https://lxml.de/parsing.html) supplied the fallback.

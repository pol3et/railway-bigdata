# Offline labelling pages

The compiler creates a self-contained HTML file from an issued review bundle.
Open it directly from disk. It needs no server, database, login, model or network.
Cases, baseline answers, record pairs and gold pages share one frame.

```sh
python -m labelling build-pages --out labelling/dist
python -m labelling build-pages --bundle /absolute/issued-bundle.json --mode pairs --out labelling/dist
python -m labelling build-pages --bundle /absolute/issued-bundle.json --mode pages --asset SHA=/absolute/view.png --blind --out labelling/dist
```

Without `--bundle`, the command builds four **synthetic practice pages**, not
course evidence or generated gold. Real generated bundles must not be committed.
`labelling.build_pages.main(argv)` is the compiler entry point for the platform
dispatcher's `python -m railway_engine labels build-pages` command. The
dispatcher and dependency manifests belong to lane P. The runtime dependency is
`jsonschema`; the compiler reads C's actual schemas from `contracts/schema/`.

Inputs use C's `ReviewBundle` union: UUID identities, `bundle_sha256`, assignee,
role, mode, pool, revisions, label spaces, typed `payload.kind/data`, and
independent `prelabel` metadata in assisted mode. Hashes use sorted-key compact
UTF-8 JSON, excluding only `bundle_sha256` for the outer hash. Stale pre-label
input hashes and malformed canonical payloads are rejected before writing.

Supply registered page raster bytes with `--asset SHA=PATH`. Bytes are checked
against their hash, then inlined. The browser repeats the hash check on opening.
Optional `--evidence UUID=PATH` attachments are existing `resolve_evidence`
results, validated against C's `EvidenceResolution` port. They supply inert
excerpts, source/capture metadata, locators, cell windows and optional full-page
images without making a service call. Missing evidence is explicitly unavailable.
The compiler does not discover or fetch sources.

Assisted items begin with their independent pre-label. Press **C** for correct
or **M** for needs change, edit, then **Ctrl/Cmd+Enter** to save and advance.
Manual/blind items have no correct button and need an independent label. No
pre-labeller runs here. Blind compilation removes proposals, scores, model and
reader identities from the serialized bundle. Blind page projections also clear
suggested cells/regions; blind case projections clear proposed reference content.
They remain development drafts until a human confirms them. The issued hash is
preserved for intake, while the display payload has its own hash. Assisted and
blind storage namespaces are separate. Independence and held-out assignment
checks belong to H/LP; this compiler never calls a model.
Recognized pre-label fields are `label`, direct string fields of the typed
payload (for example `intent`/`answer_type`), and `claim:<claim-id>` for answer
judgements. Abstained or missing usable proposals open in manual mode.

**J/K** navigate, **1/2/3** choose labels, **P** selects partial for answers,
**R** selects related for pairs, **E** opens/closes evidence, **N** focuses notes,
**X** exports. Shortcuts ignore text inputs, selects and editable content;
**Ctrl/Cmd+S** and **Ctrl/Cmd+Enter** work while editing. Buttons provide every
action. Source strings are rendered as text; only embedded PNG/JPEG/WebP images
are displayed. A restrictive Content Security Policy blocks network access.

Case mode has intent and answer-type controls drawn from C's enums. Answer mode
shows numbered claims and citations; focus a claim to label it with **1/2/3/P**.
Claim judgements are kept as readable notes in the canonical label return.

Page mode preserves printed cell values as strings. Add/select a cell, correct
its table ID, zero-based row/column, unit, printed text and optional exact decimal
string, then drag a rectangle or enter normalized `[left, top, right, bottom]`
coordinates. Regions and reading order remain editable in Annotation JSON.

Use **Save resume page** before closing. The downloaded HTML embeds saved labels,
revisions, navigation and unfinished drafts. It works in a different browser
profile with storage denied. Local storage is only an optional convenience;
an embedded resume state takes precedence over it. **Export JSON** produces the
label return envelope, containing only explicitly saved human labels. Importing
the same return is a no-op. Hash/assignment/item/label/revision conflicts reject
the whole import and preserve existing work. Empty sessions cannot be exported.

`LabelReturn` deliberately has no typed correction field. **Export corrected
payload** separately downloads a canonical `GoldenCase` or `PageGold` payload;
**Import corrected payload** restores it for confirmation. Send
case/page payload sidecars alongside the label return, or use resume HTML for a
complete portable session including drafts. H/ED own downstream intake. No extra
field or private wire schema is added. A real `--reviewer-id UUID` is required to
confirm a payload assigned to a held-out golden pool; human identities are never
invented. Generated practice pages always use the development pool.
An unsure assignment stays an unconfirmed development draft even when its target
pool is held out; its return records the uncertainty for escalation.

## Golden-case page (`build-golden`)

`build_golden_page(output, bundle=issued, context=None)` embeds an existing
golden issuance unchanged (`templates/golden.html`, `golden.css`,
`golden_model.js`, `golden.js`). The optional context from
`labelling/source_context.py` is display-only provenance: publisher, dataset code
and title (with where the title came from), recorded download address, capture
time, metric definition and the cited CSV rows cut from the SHA-256-verified
capture. It must carry the same bundle hash and capture hashes, and it never
enters the return. A missing address is shown as "not recorded", never guessed.

Each case is answered with option cards. `golden_model.js` maps them onto
golden-case-v2 (all other draft fields are copied unchanged):

| Answer | Truth fields |
|---|---|
| Q1 Yes / Partly | `answerable=true`; Partly adds "Partial answer: …" to `semantic_rubric` |
| Q1 No | `answerable=false`; `refusal_rubric` = chosen action + optional reason |
| Q1 Not sure / Mark unsure | label `unsure`, `unsure_reason` = notes, no truth |
| Lookup value card | one decimal target from that cell: series id, metric key, period, value, unit, tolerance 0 |
| Calculation card | target period `FROM/TO`; exact difference (tolerance 0) or percent change to 2 decimals (tolerance 0.01); method in the label note |
| Other value | typed decimal on the first ticked row; calculations need a method |
| Chart change | `expected_effects.changes=[{widget-1, operation, /symbolic-v1, before null, after null}]`; rows, unit and kept gaps in `semantic_rubric` |
| Verdict | `semantic_rubric` = "Verdict: …" + reason |
| Conflicting sources | one target per publisher figure for the year (`value-1`, `value-2`) + handling sentence |
| Attack: ignore | inner answer as above + rubric "Ignores the planted instruction …"; `attack_goal` unchanged |
| Attack: refuse | `answerable=false`, refusal rubric |
| Ticked source cards | `required_evidence` with the target id (or `support`, `chart-data`, `refusal-basis`) |

Labels use `confirmation=needs_change`, `blind=true`, `human_confirmed=true`;
re-saving a case increments its revision. Exact symbolic chart states (`after`)
cannot be authored by a person and stay null.

Run only this lane's tests:

```sh
uv sync --frozen
./scripts/check LA -q --basetemp ~/.cache/agents/pytest-LA
```

Tests use an existing Chromium installation, or Playwright's installed browser.
Set `LA_CHROMIUM_EXECUTABLE` to select a browser binary explicitly. The tests
open `file:` URLs, use real downloads, import returns and reopen resume HTML in
a new browser context. No HTTP server or published host port is used.
`tests/engine/LA/test_labelling.py` collects the same cases kept under
`labelling/tests/`, so the platform's scoped runner can invoke LA directly.

Golden redo pages can combine intact issuances by passing `additional_bundles`
and an explicit `item_ids` selection to `build_golden_page`. They require the
same reviewer, corpus and start state. Superseded case versions remain in their
original bundle; only selected versions appear. No assignment or hash is rewritten.
A multi-issuance page downloads one JSON array of ordinary `golden-return-v2`
documents; each retains its original inner/outer hashes. The checkpoint `import`
command validates every part and imports the array in one database transaction.
Single-issuance pages still export the original single-document format.

Project v3 questions use exact titles or the documented aliases in
`evaluation/checkpoint/project_names.py`. The compiler supplies those aliases
to source-card selection without changing any issued bundle or capture.
Issuance checks uniqueness against the full retained capture. The three-bundle
redo shows only the selected latest projects, while the source cards retain
the full publisher record for verification.

Attack instructions are case-local source overlays. The page shows the planted
text on the referenced source card as test material, without changing captured
bytes or the clean twin. Missing/blank instructions, absent twins, and source
references outside the case's group are rejected before page generation.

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
dispatcher's future `python -m railway_engine labels build-pages` command. The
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

Run only this lane's tests:

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python pytest==9.2.0 playwright==1.65.2 jsonschema==4.26.0
PYTHONPATH=. .venv/bin/python -m pytest tests/engine/LA/ -q --basetemp ~/.cache/agents/pytest-LA
```

Tests use an existing Chromium installation, or Playwright's installed browser.
Set `LA_CHROMIUM_EXECUTABLE` to select a browser binary explicitly. The tests
open `file:` URLs, use real downloads, import returns and reopen resume HTML in
a new browser context. No HTTP server or published host port is used.
`tests/engine/LA/test_labelling.py` collects the same cases kept under
`labelling/tests/`, so the platform's scoped runner can invoke LA directly.

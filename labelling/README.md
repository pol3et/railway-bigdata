# Offline labelling pages

The compiler creates a self-contained HTML file from an issued review bundle.
Open it directly from disk. It needs no server, database, login, model or network.
Cases, baseline answers, record pairs and gold pages share one frame.

```sh
python -m labelling build-pages --out labelling/dist
python -m labelling build-pages --bundle /absolute/issued-bundle.json --mode pairs --out labelling/dist
python -m labelling build-pages --bundle /absolute/issued-bundle.json --mode pages --blind --out labelling/dist
```

Without `--bundle`, the command builds four **synthetic practice pages**, not
course evidence or generated gold. Real generated bundles must not be committed.
`labelling.build_pages.main(argv)` is the compiler entry point for the platform
dispatcher's future `python -m railway_engine labels build-pages` command. The
dispatcher and dependency manifests belong to lane P.

Assisted items begin with their independent pre-label. Press **C** for correct
or **M** for needs change, edit, then **Ctrl/Cmd+Enter** to save and advance.
Manual/blind items have no correct button and need an independent label. No
pre-labeller runs here. Blind compilation removes proposals, scores, model and
reader identities from the serialized bundle. It preserves the issued bundle
hash for intake and separately hashes the sanitized display payload.

**J/K** navigate, **1/2/3** choose labels, **P** selects partial for answers,
**R** selects related for pairs, **E** opens/closes evidence, **N** focuses notes,
**X** exports. Shortcuts ignore text inputs, selects and editable content;
**Ctrl/Cmd+S** and **Ctrl/Cmd+Enter** work while editing. Buttons provide every
action. Source strings are rendered as text; only embedded PNG/JPEG/WebP images
are displayed. A restrictive Content Security Policy blocks network access.

Page mode preserves printed cell values as strings. Add/select a cell, correct
its row, column, spans, unit and printed value, and drag a rectangle or enter its
normalized `[left, top, right, bottom]` coordinates. Blocks in reading order,
anchors, numbers, dates and chart readings remain editable in Annotation JSON.

Use **Save resume page** before closing. The downloaded HTML embeds saved labels,
revisions, navigation and unfinished drafts. It works in a different browser
profile with storage denied. Local storage is only an optional convenience;
an embedded resume state takes precedence over it. **Export JSON** produces the
label return envelope, containing only explicitly saved human labels. Importing
the same return is a no-op. Hash/assignment/item/label/revision conflicts reject
the whole import and preserve existing work. Intake database writes belong to H.

Run only this lane's tests:

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python pytest playwright jsonschema
PYTHONPATH=. .venv/bin/python -m pytest labelling/tests -q --basetemp ~/.cache/agents/pytest-LA
```

Tests use an existing Chromium installation, or Playwright's installed browser.
Set `LA_CHROMIUM_EXECUTABLE` to select a browser binary explicitly. The tests
open `file:` URLs, use real downloads, import returns and reopen resume HTML in
a new browser context. No HTTP server or published host port is used.

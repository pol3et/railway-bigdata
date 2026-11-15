# Five widget views (VW)

`registry.tsx` implements C's generated `ViewModule` interface. `createRendererHost`
in `host.tsx` implements U's `RendererHost`; pass it to `WorkspaceProvider` through
the existing composition ports in `web/src/board/README.md`. Import
`widgets/widgets.css` beside U's `design/tokens.css` at the composition root.
No U, W, ST, TW or application-route files are changed by this lane.

```tsx
const rendererHost = createRendererHost({
  onSelect: selection => savePinnedSelection(selection),
  onOpenMark: mark => openEvidence(mark),
  onEdit: action => commitControl(action),
  allowedPresets: widget => compiledChoicesFor(widget.widgetId, widget.version),
});
```

These callbacks belong to the host; they are not extra VW endpoints. The server
compiler's README describes the complete snapshot to deliver before mounting.
Use `allowed_presets` from that same result for the view picker. Without edit
callbacks the host renders read-only; without supplied choices it offers only
the current view. Base periods come from the saved parameter domain or the
materialized period labels. No client calculation decides whether a base works.

Controls send exactly one action on selection, with widget ID and base version.
The transport injects the authenticated C RequestContext, sets `origin=control`,
uses a stable idempotency key for retries, and invokes W's `control`. Only its
committed new snapshot replaces the controlled value. Refusals keep the old
value and show the error. U's existing chat-bar `onUndo` callback performs turn
undo through W; `Controls.onUndo` is also an optional entry point for another
host. Keep it off in the tile host to avoid duplicate Undo buttons. No model,
fetch, legend toggle, brush, estimate toggle or calculation is invoked here.

## Drawing and identity

Line and bar use a single Vega-Lite adapter. All library imports/options,
SVG hatching, focus, status styling and pixel layout live in `adapter/vega.ts`.
React draws key numbers, tables/quotes and statement-role comparisons. The
adapter reads only supplied layer rows; it neither aggregates nor derives data.
Decimal strings become JavaScript numbers only for chart positions. Exact
stored strings remain in labels, accessible tables, source details and tooltips.
Unsupported marks fail explicitly and show the exact table fallback.

U's CSS tokens supply colors, fonts and surfaces, including the eight series
colors. Every closed status/flag/missing term has a shared marker definition.
Missing bands/slots retain reasons; n/a and series edges have no grey band.
Publisher estimates are distinct from `≈ chart`; the latter carries supplied
uncertainty. Partial marks have coverage labels and reporting-member names.

Source buttons and SVG marks work with Enter/Space. Selection includes the saved
widget/version and materialization hash. Highlighting matches the full mark key,
so a stale row ID cannot highlight a newer version. Every asynchronous chart
mount owns and disposes its own node. The host must supply new immutable props
for a new committed result and replace the selection on version changes.

The installed lock pins Vega 6.4.0 / Vega-Lite 6.5.0. Local compiler verification
requires `break-paths-show-domains`; the current documentation's shorter
`break-paths` spelling is not accepted by that installed version. The SVG add-on
uses Vega scene items only inside the adapter and is covered by real browser
checks. Research: [invalid data](https://vega.github.io/vega-lite/docs/invalid-data.html)
and [View API](https://vega.github.io/vega/docs/api/view/); local contracts and the
read-only chart experiment were consulted first. Ref could not run due to credits.

## Reproduce acceptance

Run from the worktree. P owns manifests and locks; none changed for VW.

```sh
uv sync --python 3.12 --frozen
npm ci --prefix web --ignore-scripts --no-audit --no-fund
RAIL_TEST_POSTGRES_PORT=55452 docker compose --env-file /dev/null \
  -f infra/containers/compose.test.yaml -p eng-vw up -d --wait
./scripts/check VW -q
node --import ./web/node_modules/tsx/dist/loader.mjs \
  --test web/src/widgets/__tests__/*.test.tsx
uvx ruff check src/railway_engine/widgets/presets tests/engine/VW
.venv/bin/python -m compileall -q src/railway_engine/widgets/presets tests/engine/VW
RAIL_TEST_POSTGRES_PORT=55452 docker compose --env-file /dev/null \
  -f infra/containers/compose.test.yaml -p eng-vw down --volumes --remove-orphans
```

VW's pytest bridge runs Node tests and scoped strict TypeScript compilation;
P's runner needs no modification. Browser checks bundle the real renderer,
launch installed Chromium through Python Playwright, abort HTTP requests, and
use no host port. Set `RAIL_TEST_BROWSER_EXECUTABLE` if the browser is elsewhere.
Screenshots go to `~/.cache/agents/pytest/eng-vw/`: every preset in complete, gaps,
partial-total, empty and error states at 640/350 px, plus C contract fixtures at
minimum widths (key number 220 px). Browser version is recorded alongside them.

The W/S/T/V control test uses a migrated disposable PostgreSQL database, real
publication and provenance, one committed base edit, idempotent retry and undo,
and verifies no model-call increase. Fixtures and screenshots are synthetic
development evidence, not live retrieval, course results or human look ratings.
No provider stand-ins remain. Full application wiring is an integration-owner
follow-up; these checks do not claim a live TW/ST/Next application.

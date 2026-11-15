# Workspace shell integration

This lane projects recorded `ClientStreamPart` objects from `../generated/contracts.ts`.
`createBoardStore` and `Workspace` are the composition entry points. They neither open a
stream nor fetch evidence. `applyPart(part, runId)` accepts optional persisted `seq`
metadata; replay is also idempotent when only SDK parts are available. Source parts may
precede widgets. Widget identity is `widgetId`, and older versions cannot replace a head.

Composition supplies:

- `rendererHost`: the view registry adapter. It receives the unchanged generated widget
  and the measured body size. The shell does no charting or numeric computation.
- `answerBindings`: synchronous lookups from generated answer value references to resolved
  `CellView` objects, and from quote references to stored `DocumentRead` objects. No lookup
  means an unavailable chip. Raw digits in claim prose are refused. The shell does not
  invent missing values or display unbound model prose.
- `layoutRepository`: report-scoped `load` and `save`. Saves debounce for 800 ms, retain a
  local layout-only draft on failure, and retry with backoff. The repository adapter maps
  shell layout items to the report API shape; it never stores render tables in layout.
- `onSend`, `onAnswer`, `onEvidence`, `onFetch`, and `onUndo`: direct user-action callbacks.
  The choice payload is exactly `{answerTo:{questionId,choiceId}}`. Fetch passes a held
  link ID. Only expose `onUndo` when the most recent assistant edit is undoable; the
  callback performs turn undo and delivers its new version through the normal part port.
  Fetch status and feedback are supplied by their owning feature lanes.

`WorkspaceProvider` exposes these ports to the Next routes. `loadReport` can restore
server-owned user messages and question choices; `subscribe` delivers parts and accepted
user messages, without this lane implementing a transport. `/` retains drafts on failure;
`/r/[reportId]` retains widget snapshots and restores layout. A provider without live
services shows an explicit connection state. Mount the provider around the routes when
Z's composition is available; the app layout currently has no dependency on the absent
Z module. That mount is a U-owned integration follow-up, not a live-service claim.

Call `store.dispose()` when abandoning a manually mounted store. The route adapter does
this automatically, stopping save timers while leaving any layout draft available.

## Reproduce the lane checks

P owns the dependency manifest and lock. The lane used Node 24.22.0 and these direct,
unlocked installations while P's runner was absent:

```sh
npm install --prefix web --no-save --package-lock=false --ignore-scripts react@19.3.1 react-dom@19.3.1 zustand@5.1.0 react-grid-layout@2.3.0 tsx@4.23.15 typescript@7.0.2 jsdom@31.0.1 @types/react@19.3.0 @types/react-dom@19.3.0 @types/node@26.6.6 @types/jsdom@30.0.0
node --import ./web/node_modules/tsx/dist/loader.mjs --test web/src/board/__tests__/*.test.tsx
cd web
./node_modules/.bin/tsc --noEmit --strict --skipLibCheck --jsx react-jsx --module esnext --moduleResolution bundler --target es2022 --lib es2022,dom,dom.iterable --types node,react,react-dom src/design/css.d.ts src/board/*.ts src/board/*.tsx src/conversation/*.tsx src/conversation/cards/*.tsx src/board/__tests__/*.ts src/board/__tests__/*.tsx app/page.tsx app/layout.tsx 'app/r/[reportId]/page.tsx'
```

The eight named acceptance cases use C's actual generated types and canonical example
specification, plus the shared development records. The renderer and in-memory report
repository are test composition adapters, not evidence of a live chart or report service.
All UI answer fixtures are synthetic. Source fixture truth labels are retained separately.
Do not use these recordings as course data, graded gold or demonstration evidence.

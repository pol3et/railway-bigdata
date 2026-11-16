# Widget view transition repair — 2026-11-17

Scope: lane b-view-fix at integration 29e5738. No demo access, GitHub calls,
fetch or push. Evidence and handoff live at
`<home>/work/railway-bigdata/.ship/orchestration/railway-design/lanes/b-view-fix/a1/`.

Local research: `widgets/versions/patches.py` replaces a null encoding with an
entire object, while `contracts/schema/widget.schema.json` only accepts typed
items, strings, booleans, null and string arrays. Its recursive add drops empty
objects. Numeric leaves exist in view schema version and widget slots/layout;
encoding format and scale domains are strings in the current IR. Numeric changes
must preserve JSON types. Controls takes its
options from allowed presets but does not clear errors on discard/version change.

Plan: first add real W/WorkspaceTools transition and undo tests plus round-trip
tests over projected and compiled IR. Reproduce before editing runtime code.
Then decompose container changes, explicitly preserve empty containers and
numeric leaves with a narrow schema extension, regenerate bindings, improve
validation messages/fields, and test Apply/Discard/failure behavior. No moves
or import relocation. Run W, VW, C, TW (if touched), ST (if touched), U and
check-contracts using the disposable server at 55430.

External research: Ref search returned “Not enough credits”. Context7 succeeded
for `/python-jsonschema/jsonschema`; its upstream
[validation error documentation](https://python-jsonschema.readthedocs.io/en/stable/errors/)
documents `absolute_path`, nested `context`, and the heuristic `best_match` for
oneOf errors. Preserve structured error codes and use paths without exposing
schema internals to widget users.

Storage: existing Mac data volume is 59% used; reuse existing dependency trees,
do not install/copy dependencies or create large artifacts on the Mac.

Confirmed reproduction:
- Initial property tests reject whole encoding objects at null/container changes;
  the initial matrix needed two fixture corrections: quarterly source frequency
  and probing undo in a savepoint because redo is intentionally deferred.
- With those corrections, loading integration 29e5738's original diff in memory
  produces 4 failures / 26 passes: key_number ↔ bar and key_number ↔ table.
- The real `WidgetActions.mutate → WorkspaceTools.control → WidgetVersions`
  path also fails both key_number → bar/table tests with the original diff.
- `root-cause.log` confirms the exact `/view/ir/layers/0/encoding/text`
  object-valued replace and `field: null`. Leaving key_number fails while building
  the inverse operations in `_commit`; the transaction rolls back the edit.
  Entering key_number fails in the forward diff. Both use the same repaired walk.
- Browser regression first exposed the frozen-contract message. A later test
  confirmed materialization failures also needed the shared control error adapter.

Implementation:
- Container type changes remove the old value and add leaves. Explicit empty
  seeds preserve empty/numeric-key objects and list positions during replacement.
  Heterogeneous arrays, length changes, number leaves and boolean/number JSON
  distinctions round-trip. Typed Step/Annotation/Parameter/Control items and the
  100-operation bound remain. The schema adds numbers and closed empty objects
  only; nonempty untyped objects remain invalid. All bindings/digests regenerated.
- A compile-time rejection test exposed that generated TypeScript `{}` admitted
  arbitrary objects. Closed empty schemas now generate `{ [key: string]: never }`;
  positive number/empty patches and negative arbitrary-object patches compile
  as expected. `types-before.log` records the failing pre-fix expectation.
- Known patch paths survive validation errors. A shared control-result adapter
  preserves codes/repair details and supplies a preset/base field when unknown,
  including validation after rendering. The UI also suppresses legacy jargon.
- Controls continues using allowed_presets and retains failed drafts for retry;
  discard, version/widget change and selecting the committed value clear state.
  An integration test through web services verifies the board remains unchanged.

Verification (all synthetic, isolated databases at 55430; no demo writes):
- Transition matrix: 30 cases across eight widget-bearing answer shapes; 28
  ordered preset pairs, 56 forward/back commits and 56 exact-hash undo probes.
  Table-only record-list/passage cases verify creation and allowed presets.
  Clarification/refusal do not carry widgets.
- Property tests cover 25 stored view pairs, 17 compatible compiled IR pairs,
  256 mixed shape pairs, absent/empty containers, numeric fields, invalid objects
  and malformed patch errors. Whole incompatible compiled views may exceed the
  existing patch bound; they are not advertised transitions.
- `./scripts/check W -q`: 381 passed; `TW`: 43; `VW`: 50; `C`: 64; `BE`: 37.
- `./scripts/check U`: 38 tests passed and full web typecheck passed.
- `./scripts/check-contracts -q`: 62 passed, including regeneration checks.
- All commands used `PATH=<home>/work/wt/railway-bigdata/eng-demo/.venv/bin:$PATH`
  and `RAIL_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55430/postgres`.
  A temporary dependency symlink reused installed web packages without copying.
- The test server briefly went offline with Docker unavailable, then recovered;
  the complete required checks ran successfully after recovery.

Evidence: `root-cause.log`, `matrix-original-diff.log`, `api-original-diff.log`, `web-before.log`,
`control-errors-before.log`, `check-{W,TW,VW,C,BE,U}.log`, `contracts.log` in the
absolute lane report folder above. Original-diff reproduction used a disposable
script at `~/.cache/agents/view-fix/reproduce_original_diff.py`; no source checkout
was reverted. No model calls, live collection, publication or course-data claims.

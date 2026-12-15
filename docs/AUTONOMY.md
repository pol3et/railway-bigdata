# Autonomy

The agent may read held evidence, search within its granted tools and budgets,
compute deterministic results, and draft an answer with a new chart. The first
answer can create the initial report. These actions preserve existing saved work.

Changing a saved chart, undoing it through chat, or adding a chart to an existing
report needs a person. The agent prepares a proposal with a before/after preview;
it cannot accept that proposal. The report shows what will change and offers
**Accept change** and **Reject change**. Acceptance creates a new version and
updates report history. Rejection leaves the saved chart and report unchanged.
An unanswered proposal expires after 15 minutes. A changed chart head invalidates
the proposed edit, even if someone accepted its old preview.

The model run stops at its first proposal. A request containing several edits
therefore needs another follow-up after the person accepts the first change;
acceptance does not silently execute the rest of the request.

Direct human controls remain direct. Moving a report to Trash and removing a
chart first show a confirmation naming the item and explaining recovery. Cancel
keeps it in place; confirmed removal remains reversible through report history.

One additive `serve.approval` record stores the exact request, full-change digest,
bounded preview, local-user identity, creation and expiry times, decision and
decision time, and application receipt. Decisions use the same-origin local UI
API. Only its database role can accept or reject; workspace/model tools have no
decision grant. Execution without acceptance returns `APPROVAL_REQUIRED` and
explains why. Repeated acceptance/application reuses the receipt.

Accepted changes use a new direct-action transaction, so waiting for a person
does not extend or revive the model run. The approved digest is checked again
against deterministic computation before publication. New draft charts waiting
to join a report are excluded from interrupted-run recovery publication.

The existing job `approval` hold concerns external-host policy and unresolved
model calls. It has no saved-work preview or human decision UI, so it is not used
as a second saved-work approval mechanism.

This is a single local-user application, not an account or authentication system.
The agent's tool surface cannot impersonate that local user's decision endpoint.
Any future export or public publishing feature must require the same explicit
human review before execution: it can disclose or distribute work outside the
current report. Neither feature exists in this version.

## Tools on the defense demonstration path

Count model-visible names for the statistics → selected-chart edit → document
question path, not files in `contracts/tools/`. The registry is
[profiles.json](../contracts/tools/profiles.json); active skill manifests and
phase-specific lists further restrict it.

| Phase | Model-visible tools | Count |
|---|---|---:|
| Route selection | `route_decision` | 1 |
| Statistics planning | `submit_plan`, `ask_user`, `decline`, `report_not_held`, `catalogue_search`, `catalogue_coverage`; `wrong_skill` only when a second skill is offered | 6, or 7 with that choice |
| Statistics narration after checked execution | `summary_draft` | 1 |
| Selected-chart edit interpretation | `plan_edit` | 1 |
| Selected-chart edit execution | `final_answer`, `catalog_search`, `stats_query`, `step_rescale`, `step_append`, `widget_annotate`, `widget_reconfigure` | 7 |
| Document question | `docs_search`, `docs_read`, `render_widget`, `final_answer` | 4 |

This is a union of 20 possible distinct names across these routes, including
routing and control/narration functions. It is not 20 tools offered at once or
20 tools observed in a run. Lookup can offer only `catalogue_search`; repair
omits `wrong_skill`; edit execution can temporarily omit `widget_reconfigure`.
The shared-demo traces show these successful tool calls:
`catalogue_search`, `docs_read`, `docs_search`, `plan_edit`, `publish_statistics`, `render_widget`, `route_decision`, `snapshot`, `step_rescale`, `submit_plan`. Host computation and automatic rendering are not
additional model choices. `widget_undo`, `widget_view` and `control_patch` are
user-only controls. The web-search skill is separate and is not counted here.

PR [#7](https://github.com/pol3et/railway-bigdata/pull/7) introduced saved-work
approval. PR [#20](https://github.com/pol3et/railway-bigdata/pull/20) extended it
to chart type, the complete country series and period changes. Before/after
previews include the series and period scope; the digest binds the full result,
not just the visible row sample. Run finish reason `approval_required` records
the waiting boundary; it is not a named guard receipt. A proposal is an outcome awaiting a person, not an applied edit.
The agent has no approval-decision tool. These permissions protect saved work;
they do not prove that a proposal is a sensible analytical choice.

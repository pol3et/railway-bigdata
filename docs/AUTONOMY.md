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

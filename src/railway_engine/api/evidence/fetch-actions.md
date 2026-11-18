# Saved source offers

The browser sends `{conversation_id, request_id, offer_id}` to `POST /api/fetch`.
It cannot supply a URL, snapshot, purpose, page hint, user identity or patch body.
The server checks the conversation owner and the saved answer before acquiring
the offer's held `acq.link_ref`. GET requests only read durable state.

## Producer transaction

Source relevance belongs to the planner's checked presentation. A held link by
itself is not evidence that it answers a question. The transport does not select
sources or synthesize offers from a question or a URL.

The statistics presentation now selects up to three `document_link` references
whose `found_in_record_id` belongs to the selected persisted results' input
lineage. `conv.fetch_offer_candidates` verifies the active caller, conversation,
run, task, pipeline and evidence-manifest presence for every handle; it excludes
links first seen after the admitted snapshot. Unrelated registry links and
user-message URLs are never promoted. “Fetch linked source” states this recorded
relationship without asserting that downloading it will fill a numeric gap.

Within the same bounded transaction as the answer publication:

1. Publish the compiled Ask with an empty `ask-field-merge/1` suggestion patch.
   Its `compiled` proof must have the same pipeline and snapshot hashes as the
   saved Ask, with positive observed coverage. This is the future “Ask again”
   action; it is not displayed until readable publication is proven.
2. Call `conv.fetch_offer_put(context, offer)` through the producer connection.
   The closed offer is defined in `contracts/schema/fetch.schema.json` and holds
   the workspace, conversation, origin run, held link, snapshot hash, stored Ask
   reference and patch reference. Generate its UUID on the server.
3. Include `{kind: "fetch_source", label: "Fetch source", ref: offer_id}` in that
   answer's `next_actions`, then commit. Finish the producer in a later
   transaction; the stored Ask commit guard requires a live producer.

`publish_reading` performs these steps with the checked statistics answer in one
transaction. Its empty retry patch is saved privately alongside the visible
offers and does not become a normal suggestion. An exception after registration
rolls back the Ask, offer and answer together.

Only `rail_agent_writer` can register an offer. An offer becomes readable only
when the originating saved answer names it. The empty patch is checked against
the saved Ask; an offer from another conversation or an unoffered link is denied.
An immutable receipt is unique per workspace, conversation, held link and
snapshot. Replayed requests are resolved before DNS, quotas or job submission.
Failed receipts do not create a second job tree on another click.

## Progress and another answer

`GET /api/fetch/offers/{offer_id}?conversation_id=...` restores a control after
reload and projects a shared receipt onto this offer's own Ask action. The
request-ID GET represents the original offer. All fetch responses are private
and uncached, including outer middleware errors.

The `acq.fetch@2` graph admits page images and `doc.parse_on_request@2`; parsing
has no enrichment children and cannot use vision model calls. Existing scheduled
and CLI processors retain their versioned behavior. Unsupported formats stay
terminal `stored` with an explanation. This path does not invoke native source
collection or statistics ingestion.

`parsed` requires a published primary reading with readable passages, permitted
document display/retention, and a verified association with this capture. An
unchanged capture uses `core.edition_capture`, never hash equality alone.
Partial-page coverage is stated. Only then does status return the shared
stream contract's `ChipOption`.

The web dispatches that action through the B2 stored Ask path with `message:null`.
The planner freezes fresh evidence and compiles it before producing a child
answer. It may remain partial; fetching never changes the earlier answer.
The browser harness executes this production path with fixture statistics and
explicitly synthetic record-to-link lineage, then downloads a real public PDF.
It proves the emitter and retry mechanics, not live source relevance or numeric
extraction from that PDF. A directly seeded answer card remains transport-only
evidence.

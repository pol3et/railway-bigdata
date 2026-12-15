# Golden set protocol

## Current engine defense set

The canonical engine set is [defense-v1.json](../src/railway_engine/evaluation/golden/defense-v1.json).
It retains 60 answer records: 55 confirmed cases across 15 families and five
excluded records. One A3 passage-relevance pair is separate. Eight derived clean
attack controls are execution inputs, not additional independent labels.

| Round | Who and what | Recorded time | Provenance |
|---|---|---|---|
| Round 1 | 25 manually confirmed engine questions and expected values, refusals or effects. The committed record identifies a confirming actor UUID; its mapping to a named person is **to confirm**. | 16 November 2026 | Each original payload hash, `confirmed_by`, `confirmed_at`, corpus and state pins are retained. |
| A2 | Andrey reviewed issued options and sources, could reword a question or supply an alternative answer, and marked realism and uncertainty. 30 of 35 returned cases are eligible. | Labels saved 8–9 December; export 9 December 2026 at 11:53:27Z | Issued case-file hashes, page-build hash, return hash, labeller hash and each original choice are retained. |
| A3 | Andrey's Koralm relevance task supplies one independently confirmed, blind passage pair, counted separately from answer questions. | The set retains the return hash and label, but does not establish a labelling timestamp. **To confirm** from the original return. | Issued bundle identity, opened evidence and human-confirmation fields are retained. |

The A2 task used English source cards beside original evidence. A selected option
is a human confirmation of an assisted label, not proof that the person authored
the question or answer unaided. Do not equate these labels with unassisted gold.
See [the A2 task](../tasks/andrey/A2-golden-round-2.md) and
[the importer](../src/railway_engine/evaluation/checkpoint/golden.py).

Excluded records remain in the file, with their reason:

- `r2-redo-conflict-hu-1`: unrealistic.
- `r2-projects-corridor-missing-links`, `r2-projects-koralm-ridership`,
  `r2-new-compare-hu-at-change`, `r2-new-notheld-at-network`: unsure.

Answerability is explicitly true for 19 eligible cases, false for 11 and unknown
for 25. Unknowns stay outside refusal denominators. Keep human `other` answers
verbatim even when they disagree with the intended task; explain disagreements
rather than silently rewriting the reference.

## Held-out status and exposure limits

The intended separation is development material for prompt/skill tuning and sealed
cases for evaluation. The database's `guard_exposure` rejects tuning exposures
(`prompt_manifest`, `proposer_version`, `few_shot`) for held-out cases.
`guard_case` prevents exposed development cases or groups from promotion and
keeps groups and twins in one set. Evaluation runs record exposure receipts;
final qualification requires a verified three-arm gate. Labels and original
source/state pins must not be rebound to fit a later answer.

These controls establish the recorded workflow, not a complete historical proof
of non-exposure. Questions and expected answers are committed and visible to
maintainers. This documentation audit also read representative cases. Prior QA,
demo and repair inputs must be reconciled with prompt manifests, skill revisions
and exposure receipts before claiming every case was unseen during tuning.
A sealed label alone does not establish that claim. Held-out audit outcome:
[held out audit: measured reading and source](../output/evaluation/final/slot-summaries.md#held_out_audit). Report exposed or unverified cases separately, and do not
use them to claim an uncontaminated test score. The demo script is demonstration
material, not evidence of held-out status.

Before measurement, freeze model, prompts, skills, source and state hashes. Use
identical pins for all arms; retain invalid, failed and no-response attempts.
If a question or group was used to tune behavior, record that exposure and exclude
it from the uncontaminated cohort. Report both the scheduled and eligible counts.
Human judge agreement is a separate A5 task; it is not supplied by A2 or A3.
See [evaluation](EVALUATION.md) and [the results skeleton](defense/REPORT.md).

## Historical news protocol

The following GAP-043 protocol concerns the retired news harness, not the current
engine defense set. Its synthetic-fixture caveat does not describe defense-v1.

# GAP-043 historical news protocol

This protocol is for the future real labeled corpus. The current PR ships only
the deterministic harness plus a small synthetic seed fixture. The synthetic
fixture is not real model-quality evidence.

## Data-Availability Blocker

The current committed GAP-033 Silver sample cannot support real gold labeling:

- `NewsFeature` rows do not carry original article `title` or `body`; they keep
  only model outputs such as `summary_en`, which cannot be used as gold labels.
- The raw Bronze sample that contained title/body is ignored under
  `output/evidence/**/bronze/` and is absent from this checkout.
- URL slugs and model predictions are not enough to label reliable event type,
  sentiment, operators, monetary amounts, or duplicate groups.

Real labeling is therefore gated on an owner-approved bounded re-extraction
that retains labelable article evidence. Do not label from `summary_en`, and do
not fabricate article text.

The orchestrator directive referenced
`output/evidence/orch/gap-043/GOLDEN_SET_PROTOCOL.md`, but that file is not
present in this checkout. This committed protocol is reconstructed from the
GAP-043 directive plus the existing `docs/SPEC_NEWS_PREPROCESSING.md` and
`docs/GAP_TASKS.md` constraints.

## Corpus Shape

The real corpus should be supplied to the harness with `--golden-set <path>`.
Rows must include:

- `article_id`, `partition`, `source`, `url`, `published_date`.
- Evidence fields: `title` or a hash/excerpt/fetch-fixture reference; do not
  commit full third-party article bodies to the public repo.
- Gold labels: `language_gold`, `is_rail_related_gold`, `country_gold`,
  `event_type_gold`, `sentiment_gold`, `operators_gold`, `rail_lines_gold`,
  `monetary_amount_eur_gold`, `monetary_currency_gold`, `dup_group_id_gold`.

Partitions are mandatory:

- `TUNE`: threshold selection and prompt/dedup/FX/HU-offset iteration.
- `TEST`: frozen held-out gate and baseline reporting.

Never tune on `TEST`.

## Event Taxonomy

The harness stores the canonical 10-way event labels, then gates on the
collapsed 4-way taxonomy:

- `disruption`: `accident`, `strike`, `service_change`, `delay`,
  `line_closure`
- `development`: `investment`, `line_opening`, `financial`
- `policy`: `policy`
- `other`: `other`

The mapping is implemented as `railway_lakehouse.eval.news.EVENT_SUPERCLASS`.
Changing it invalidates baselines.

## Labeling Rules

- `is_rail_related_gold`: true only when the article is materially about rail
  transport, infrastructure, services, operators, policy, safety, or finance.
- `country_gold`: `HU`, `AT`, or `other`, based on the article's railway
  subject, not merely the publisher's location.
- `event_type_gold`: choose the most specific 10-way label supported by the
  article evidence; use `other` for non-rail or unsupported cases.
- `sentiment_gold`: document polarity about the rail subject: `negative`,
  `neutral`, or `positive`. If the target later changes to rail-system stance,
  document that baseline-invalidating decision.
- `operators_gold` and `rail_lines_gold`: list canonical names explicitly
  stated in the evidence. Empty list means no supported mention.
- `monetary_amount_eur_gold`: normalized EUR amount only when the evidence
  states an amount or explicit EUR equivalent; record original currency in
  `monetary_currency_gold`.
- `dup_group_id_gold`: same id for articles describing the same underlying
  event, including cross-border HU/AT duplicates and Dec-31/Jan-1 date-window
  cases.

## Agreement

Where feasible, run two independent stronger-than-pipeline labelers. Record
Cohen's kappa per categorical field. If agreement is weak for a field, mark
that field report-only until the rubric is clarified and labels are reviewed.

## Evidence And Copyright

Store enough evidence for audit without copying full third-party text:

- URL and fetch metadata.
- Content hash.
- Short excerpt within copyright limits.
- Optional private/local fetch fixture path if the owner approves it.

The public repo must not commit full article bodies or private/personal data.

## Harness Caveat

Every manifest carries this caveat:

`Agent-labeled silver-standard reference (Sonnet labelers, not human gold). Gates fire on NON-REGRESSION; absolute numbers are indicative only.`

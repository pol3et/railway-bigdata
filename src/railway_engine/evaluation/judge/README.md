# Independent answer judging

Use `scripts/judge` from a checkout with Python 3.12 and the project's `jsonschema`
dependency installed. Judging data must stay outside Git repositories. Keep the
original run immutable: make a fresh private copy of its judging inputs first.
The commands refuse to replace existing result files.

```sh
scripts/judge bundle --run "$RUN" --count 30 --seed 20261214 --out-dir "$RAIL_DATA_ROOT/defense/j-judge/check-01"
scripts/judge grade --run "$RUN" --bundle "$RAIL_DATA_ROOT/defense/j-judge/check-01/bundle.json" --seed 20261214
scripts/judge agreement --judge-results "$RUN/judge-results.json" --human-return "$RETURN" --bundle "$RAIL_DATA_ROOT/defense/j-judge/check-01/bundle.json" --out-dir "$AGREEMENT"
```

Omit `--bundle` to grade the complete run; `--limit 10` caps distinct selected
items. Selection visits every eligible family before repeating a family, balancing
arms within each family without replacement. A count at least as large as the
number of eligible families guarantees coverage of them all. A second
shuffle determines call order. Seeds are recorded. `join --run "$RUN" --out-dir
"$SUMMARY"` regenerates summaries without making model calls.

## Inputs and output

Keep `judge-blinded.json`, `judge-map.json`, and exactly one
`checkpoint/*/suite.json` in the private run copy. Retain `qualification.json`
and/or `run.txt` with answering model identity; `--answering-model` can supplement
it. The suite supplies the original `family`, falling back to `category`, and
question language. Missing joins and duplicate item IDs fail explicitly.

The judge sees only question, expected answer, reference sources, gold source
references, actual answer, rubric, checked values, checked quotes, checked
evidence, and public prior context. It never sees the private map, case IDs,
arm labels or model identity. Explicit identity names found inside the exported
answer are also redacted using the run's identity metadata. Instructions inside
the data are treated as untrusted content.

Claude Sonnet runs through `claude -p --model sonnet --output-format json`, with
built-in tools, MCP discovery and project settings disabled. JSON Schema is
passed without its draft declaration for CLI compatibility, then validated
locally with Draft 2020-12. If Claude is unavailable, the only fallback is
`codex exec --model gpt-6.1-sol`, with repository instructions and external tools
disabled. The answering model must differ from the grader. If neither CLI can
run, stop immediately and report both errors. Authentication stays with the
owner; the command never reads credentials.

One item is sent per call. Invalid JSON/schema output gets one retry; a second
invalid output is a failure, never an invented verdict. CLI failures are recorded
as failures; both CLIs being unavailable stops the command. Each attempt records
model, CLI version, exact prompt SHA-256, elapsed seconds, available usage and
CLI-reported list-price cost in `judge-results.json` and `run.txt`. Subscription
billing is not inferred from that price estimate. Raw prompts and answer keys
are not written into logs.

`judged-results.json` and `.md` join results back to arm and original family only
after grading. Failed items stay in scheduled denominators. The three verdicts
are correctness (`correct`, `partly`, `wrong`), behaviour (`answered`,
`not_held`, `refused`, `other`), and support (`yes`, `partly`, `no`), with a
single-line reason. Missing citations count as no support.

## Checking the judge with Andrey

`bundle` renders every non-English item before sampling. One item per call goes
through subscription `claude -p --model claude-sonnet-5-5`, with the same isolated
settings and default temperature as grading. API-key and cloud-provider routing
variables are removed from the child environment. There is no rendering fallback;
if that channel cannot run, the command stops. Authentication stays with the owner.

The model translates the question, reference key, answer, context and displayed
evidence. It must preserve numbers, units, dates, source names and citation markers.
Each text field is checked for identical numeric tokens and citation markers,
including multiplicity; structured unit/source/citation literals are checked too.
Invalid output is retried once, then excluded with a reason. These lexical checks
do not prove semantic translation quality. The model must preserve source mistakes
and omissions rather than repair an answer.

Version 2 bundles add `translated` and `translation` to each item. The latter holds
the original and rendered display fields, source digest, language and call evidence.
The existing A5 schema validates the base fields and the judge package validates
the extension. A projection goes through the existing page builder; the issued
page embeds the full bundle and adds a visible translated tag and a one-click
original-text disclosure. The original A5 return schema is unchanged. Older
version 1 bundles remain readable. `grade --bundle` verifies original content
against the run and grades the original blinded item, never its rendering.

The private bundle directory also contains `renderings.json` for all attempted
items (including valid unselected renderings), `rendering-attempts.jsonl` flushed
after each call, and `sample-manifest.json` with exclusions and family coverage.
Use a fresh output directory for each invocation. Output is confined to
`RAIL_DATA_ROOT/defense/j-judge/`. The sealed golden set is never edited. Real cases
and answer keys never belong in Git.

The page displays the supplied key, actual claim/coverage/limitation text, and
resolved citations from the actual answer. Held reference sources are clearly
separate from answer citations. The export does not contain final widget series,
so chart references are shown as references; a chart is never fabricated from
the key. This limits what a human or model can verify for widget cases.

`agreement` validates Andrey's return and its bundle ID. When grading used
`--bundle`, it also checks the exact bundle hash. Percent agreement and
unweighted Cohen's kappa are reported separately for all three questions, with
n and confusion matrices (human rows, model columns), overall and separately for
translated and native items. Each split retains failure, missing and cannot-tell
counts. A5's detailed labels map
as follows: `said_not_held` → `not_held`; `asked_to_clarify` and `followed_attack`
→ `other`; `supports` → `yes`; `does_not_support` and `no_citation` → `no`.
`cannot_tell` is excluded only from correctness, with its count reported.
Missing model results, failed model judgments and unreturned human items are
counted explicitly. Kappa is null when there are no pairs or when expected
agreement is one. A synthetic return tests the command and is never evidence
of human agreement.

Run deterministic checks with `scripts/check JJ` or `python -m pytest tests/engine/JJ`.

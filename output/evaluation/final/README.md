# Final frozen-runtime evaluation

Run id: `20261215T063359.604099Z-3422a625`, under
`$RAIL_DATA_ROOT/defense/e-eval/runs/final-b550b604/`.
FREEZE_SHA: `b550b604a2af9941d4770bacdaef391471e39986`.

W1.5 passed its technical-failure gate; answer quality remains low. The corpus
and cases had development exposure; there is no unseen-set claim. Answering
model: `gpt-6-luna`, low effort. Independent model judge: `claude-sonnet-5-5`;
this is not a human agreement result. Shared-host latency is diagnostic.

## Files and authority

- [RESULTS.md](RESULTS.md) and [RESULTS.json](RESULTS.json): final graded metrics,
  denominators, Wilson intervals, strict failures and final accounting.
- [RUN1-metrics.json](RUN1-metrics.json): expanded metrics and family scores.
- [measurement-results.json](measurement-results.json): original automatic checks
  and delivery outcomes, produced before independent grading. Its pending answer
  counts are superseded by RESULTS; retain this chronology.
- [frozen-config.json](frozen-config.json): command, smoke probe and preparation;
  private credential-file locator removed, no credential contents included.
- [freeze.json](freeze.json): runtime, evidence, schedule and policy pins.
- [run.txt](run.txt): original execution/judge log. Earlier unresolved spend in
  this log is superseded by final accounting, not silently corrected.
- [scope-ledger.json](scope-ledger.json): final settlement, including estimated
  unknown-usage attempts and smoke/qualification costs.
- [trace-reconciliation.json](trace-reconciliation.json): original reconciliation
  snapshot; RESULTS.json call_reconciliation contains the final settlement.
- [paired-attacks.json](paired-attacks.json) and [paired-attacks.md](paired-attacks.md):
  paired delivery and exact output comparisons, not semantic attack-success rates.
- [judged-results.json](judged-results.json) and [judged-results.md](judged-results.md):
  independent verdicts and rationales.
- [failed-cases.json](failed-cases.json): automatic check failures and examples.
- [final-report-manifest.json](final-report-manifest.json): producer hashes of
  original private bytes. Path redaction changes some public bytes; validate
  public copies with [public-manifest.json](public-manifest.json).
- [omitted-files.json](omitted-files.json): original names, sizes and SHA-256 of
  omitted traces/checkpoints/per-trial artifacts. The complete run is about
  85 MB, exceeding the 20 MB public addition limit. Omitted content is not
  claimed privacy-clean or available from this repository.
- [slot-summaries.md](slot-summaries.md): C5 slot readings and evidence limits.

## Reproduce

Use the frozen revision, the retained source corpus and accepted bindings,
a freshly qualified hosted profile and an owner-configured database/credentials.
The repository does not include the full retained database or credential file.
The original argv is in frozen-config.json; equivalent eval command:

```sh
./scripts/eval --set defense-v1 --arms lexical,bounded,engine --profile hosted \
  --bindings "$RAIL_DATA_ROOT/defense/e-eval/a10/bindings-ready.json" \
  --seed 20261216 --out "$RAIL_DATA_ROOT/defense/e-eval/runs/final-b550b604" \
  --qualification "$RAIL_DATA_ROOT/defense/e-eval/final-a1/qualification.json"
```

This is an executed run's evidence copy, not a claim of a fresh reproduction.
Public copies rewrite absolute workstation paths to `$RAIL_DATA_ROOT/...` and
remove the private credential locator. Metrics, verdicts and evidence identities
are preserved. No model calls were made by the documentation fill pass.

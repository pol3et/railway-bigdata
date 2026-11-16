# Synthetic three-arm conformance evidence

These four Docker rehearsals ran source commit `5651133` on the merged integration
base `9f89449`. They use synthetic cases, synthetic reviewer labels and a scripted
provider transport. They are **not course Qwen qualification, independent human
labels or model-quality measurements**. No hosted calls were made.

Each rehearsal activates a separate audited experiment and runs 27 scheduled
trials: three cases, three arms and three repeats. The real factories, gateway
ledger, PostgreSQL permissions, evidence/workspace MCP services and reset paths
run against the lane-owned Docker stack. Each journal was replayed in a fresh
Python process with networking disabled, with identical scoring results.

| Directory | Scripted calls | Terminal outcomes |
|---|---:|---|
| `normal-0236ff53` | 42 | 15 completed, 9 failed, 3 unsupported |
| `crash-6eca882e` | 1 | 1 unresolved, 26 cancelled |
| `timeout-1e460be5` | 1 | 1 unresolved, 26 cancelled |
| `cancel-c37f4729` | 1 | 1 unresolved, 26 cancelled |

Normal-use failures are expected and retained: the guarded engine rejects three
deliberately corrupted statistics drafts; six agent document trials cannot make
a fresh call through the current runtime route. Lexical cannot restore the seeded
widget state, so those three trials stay unsupported. Lexical document quotations
retain exact text without inventing numeric facts. The predeclared common
reasoning cohort is empty; every report therefore has a null ranking.

`result.json` and `trial-summary.json` summarize each rehearsal. The timestamped
`runs/` directory contains the frozen corpus/cases/state, activation receipt,
schedule, implementation pins, events/outcomes, artifact hashes, synthetic
judgments, scores, capabilities and paired counts. Raw model trace storage used
the T9 lane data directory. PostgreSQL containers, networks and volumes were
removed after each scenario.

Reproduction from the source checkout, using the lane's existing runtime images
and T9 drive:

```sh
.venv/bin/python tests/engine/EA/system.py --project b-eval-three-arms --port 55484 --transport scripted --case normal
.venv/bin/python tests/engine/EA/system.py --project b-eval-three-arms --port 55484 --transport scripted --case interrupted
```

The independently labelled fifty-case core and qualified course Qwen campaign
remain owner-supplied follow-up work. These fixtures establish harness behavior
only; failure counts and missing capabilities must not be hidden from that run.

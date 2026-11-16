# Statistics-only comparison conformance

These are synthetic transport tests, not model qualification or measured answer quality. The declared treatment is the **added isolation prefix and statistics answer finalizer**. That finalizer also formats text and derives coverage. Project, document and edit routes are excluded; lexical is a separate descriptive baseline. Document inventory describes the requirements when activated.

The accepted captures below pin implementation `d2ed2c5d5a1e5a0da4965f6b0f32565853fe2e45`. Each schedules three synthetic cases × three arms × three repeats: 27 trials. Six engine/bounded statistics trials are eligible; the other 21 are outside the ablation. No scheduled failure is removed. Interrupted trials with unobserved routes are reported as deviations, preventing attribution to the treatment.

| Capture | Scripted calls | Scope status | Offline replay in a new process |
|---|---:|---|---|
| [cancel-e23c8f0f](cancel-e23c8f0f/result.json) | 1 | route_deviation | Passed |
| [committed_cancel-7989668a](committed_cancel-7989668a/result.json) | 5 | route_deviation | Passed |
| [committed_crash-5c1fc61a](committed_crash-5c1fc61a/result.json) | 5 | route_deviation | Passed |
| [committed_timeout-aa319965](committed_timeout-aa319965/result.json) | 5 | route_deviation | Passed |
| [crash-d258e69e](crash-d258e69e/result.json) | 1 | route_deviation | Passed |
| [normal-da71e009](normal-da71e009/result.json) | 36 | declared | Passed |
| [timeout-5c44b5f8](timeout-5c44b5f8/result.json) | 1 | route_deviation | Passed |

Normal: unbound statistics prose is rejected by engine and retained by bounded; lexical seeded-widget failures remain visible. Project and authority behavior is independently covered by scope_smoke.py. Interrupted cases cover provider failure, timeout and cancellation before and after a committed widget; committed effects remain in the outcome and replay.

Each run keeps `freeze.json`, `schedule.json`, `events.jsonl`, `outcomes.jsonl`, `scores.json`, `pairwise.json`, `implementation.json`, `manifest.json`, `result.json`, plus synthetic labels, activation and capability evidence. `manifest.json` verifies the input journal bytes. The scorer and scope pins require the matching implementation for replay. Raw synthetic inputs and private Docker services were removed after each run; replay uses the journal only.

Reproduce from the implementation checkout (Python 3.12, frozen uv environment, T9 marker and existing shared runtime images):

```sh
python tests/engine/EA/scope_system.py --project b-compare-scope --port 55487 --transport scripted --case normal
python tests/engine/EA/scope_system.py --project b-compare-scope --port 55487 --transport scripted --case interrupted
```

Earlier exploratory captures are preserved unchanged below. They were made while the implementation was uncommitted; use the accepted committed captures above for reproducibility. Their pins are historical and they are not additional quality measurements:

- cancel-8900e2f4
- committed_cancel-20b17259
- committed_crash-4857ba1d
- committed_timeout-94d1c191
- crash-bcd14e31
- normal-407ed554
- timeout-085f7283

# Block 2 — Which answers count as wrong?

Rebuild with `python tasks/lev/crag_audit.py`. The frozen engine run uses [judge behaviour and correctness](../../output/evaluation/final/judged-results.json) and the [delivery flag](../../output/evaluation/final/measurement-results.json). The join verifies case, arm and run ID and excludes derived controls. “Answered” means the judge observed an answer. A technical failure can still leave visible claims.

| Judge behaviour | Strict failure | Correct | Partly | Wrong | Total |
|---|---|---:|---:|---:|---:|
| answered | no | 15 | 8 | 3 | 26 |
| answered | yes | 3 | 1 | 1 | 5 |
| not_held | yes | 0 | 0 | 1 | 1 |
| other | yes | 0 | 0 | 9 | 9 |
| refused | no | 0 | 2 | 8 | 10 |
| refused | yes | 0 | 0 | 4 | 4 |

## Three denominators

- **3/55** — CRAG incorrect among all primary trials. `r2-projects-koralm-schedule`, `r2-redo-conflict-hu-3`, `widget-hu-4`.
- **4/31** — Judge wrong among all answered trials. `r2-projects-koralm-schedule`, `r2-redo-conflict-hu-3`, `widget-hu-4`, `widget-hu-6`.
- **3/26** — Judge wrong among answered trials without strict failure. `r2-projects-koralm-schedule`, `r2-redo-conflict-hu-3`, `widget-hu-4`.

Five answered trials drop out of the last denominator. The [CRAG rule](../../docs/EVALUATION.md#truthfulness-score-crag-rule) assigns each zero points before considering correctness.

- `lookup-at-4` — correct.
- `lookup-at-8` — correct.
- `r2-new-calc-at-eu-freight-share` — correct.
- `widget-hu-5` — partly.
- `widget-hu-6` — wrong.

The judge marked `widget-hu-6` wrong. The response used passenger counts where the chart required passenger-kilometres. Its PARTIAL_COVERAGE failure explains the fourth wrong answer in the middle fraction. Two partly correct refusals (`r2-redo-widget-hu-7` and `r2-redo-widget-hu-8`) receive acceptable credit outside the answered group.

CRAG totals — 15 perfect, 10 acceptable, 27 missing, 3 incorrect.

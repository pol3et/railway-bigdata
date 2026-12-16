# Railway evidence engine

<!-- measured-headlines -->
Final measured headlines: lexical 0/55 (0.0%; Wilson 95% 0.0–6.5%; 55 non-successes); bounded 16/55 (29.1%; Wilson 95% 18.8–42.1%; 39 non-successes); engine 15/55 (27.3%; Wilson 95% 17.3–40.2%; 40 non-successes). Strict technical failures 52/189 (27.5%; interval not reported by producer). Hosted spend including smoke/qualification $0.197227. 189/189 trials finished; 55 primary cases and eight derived clean controls per arm; zero pending/failed judges.
<!-- /measured-headlines -->

Source: [final results](output/evaluation/final/RESULTS.json). The technical gate passed; answer quality is low. Development exposure prevents an unseen-set claim. Judge `claude-sonnet-5-5` is distinct from answering model `gpt-6-luna` low.

## How to read the results

The headline accuracy counts an answer only when it is fully right, so a wrong answer and an honest "not held" both count as failures. Our product promise ranks them differently: a wrong number is worse than no number. We therefore also report the truthfulness score of Meta's CRAG benchmark ([arXiv 2406.04744](https://arxiv.org/abs/2406.04744)), recomputed from the same frozen run's judge labels with nothing re-run: +1 for a right answer, +0.5 partly right, 0 for no answer, -1 for a wrong answer; the mean times 100 runs from -100 to +100. Counts are out of the 55 primary questions.

| Version | Right | Partly right | No answer | Wrong | Score |
|---|---:|---:|---:|---:|---:|
| Keyword baseline (`lexical`) | 0 | 7 | 48 | 0 | +6 |
| Engine, guards off (`bounded`) | 16 | 6 | 28 | 5 | +25 |
| Engine as shipped (`engine`) | 15 | 10 | 27 | 3 | +31 |

When the engine answers, it is rarely wrong (3 of 55, and none of the 17 number questions); its main weakness is giving no usable answer (27 of 55). The guards cut wrong answers from 5 to 3. The "Right" column equals the official end-to-end score above. Method, mapping and per-part scores: [docs/EVALUATION.md](docs/EVALUATION.md#truthfulness-score-crag-rule). This view was added on 16 December 2026, after the repository freeze; the frozen runtime and its run are unchanged.

The default runtime is the new `railway_engine` Python package, Postgres 18 with
pgvector, and a Next.js web app. `./scripts/dev` is the local startup command.
The first browser path compares native railway statistics using frozen evidence,
checked numbers, a stored chart and a source inspector. The stream supports reload,
explicit stop, interrupted-run reconciliation and retry with saved results retained.

The course assignment remains in `TASK.md` and `task.png`. `src/railway_lakehouse/`,
`prototype/`, the seed and original captures remain historical references and
baseline inputs. SQLite is not the canonical store. The MinIO/scheduler default
has been retired. Historical dependency extras remain available explicitly.

## Local checks

Use Python 3.12.15. From this worktree:

```sh
uv sync --python 3.12.15 --frozen
./scripts/check P
```

`./scripts/check <LANE>` runs only `tests/engine/<LANE>/` and that lane's SQL
checks, when present. SQL checks require `RAIL_TEST_DATABASE_URL` and roll back.
`./scripts/check-contracts` runs lane C's contract tests after integration.
Neither command downloads model weights. Dependencies are resolved in `uv.lock`;
web dependencies and AI SDK protocol version 6 are pinned in `web/package-lock.json`.

## Starting the configured laptop

For a clean laptop, follow [QUICKSTART.md](QUICKSTART.md). It builds verified
images and starts from a small source-data bundle, without an external drive or
model weights.

With the T9 drive mounted and dependencies installed, select verified runtime and
web image references through `RAIL_RUNTIME_IMAGE` and `RAIL_WEB_IMAGE`, then run:

```sh
RAIL_MODEL_PROFILE=scripted ./scripts/dev
```

Open http://localhost:3000. Startup uses tracked bootstrap code and the packaged
eight-capture manifest. It verifies the retained originals on the external raw store,
publishes through `acq_writer`, and audits catalogue acceptance. Repeating startup
reuses the captures and readings. No network collection or extra raw copy is made.
The default path starts the database, evidence/workspace services, API and web;
worker startup remains a separate `--full` operation.

Ask: “Compare annual rail passenger-km in Hungary and Austria from 2010 to 2014;
show both series and each country's change.” The smoke mode runs the real
statistics/tool path with a synthetic provider and displays “Scripted model · no
real model call”. It is not live model qualification.

Questions without dates, such as “Freight in Austria over years”, use the full
published range for the selected country and native frequency. The answer states
that range explicitly; missing periods remain gaps rather than being interpolated.

For a live profile, explicitly select `RAIL_MODEL_PROFILE=hosted` or `course`.
Supply the corresponding owner-managed file path (`RAIL_HOSTED_ENV_FILE` or
`RAIL_COURSE_ENV_FILE`) and all three budget variables:
`RAIL_MODEL_BUDGET_SCOPE`, `RAIL_MODEL_SCOPE_CAP_MICRO_USD`, and
`RAIL_MODEL_RUN_CAP_MICRO_USD`. Startup preserves these caps. Hosted defaults are
`gpt-6-luna` with low reasoning effort. The course file must supply its endpoint,
model, key and configured input bound. Public `config/models/rates.json` routes
the selected profile to its reviewed rate card; hosted uses the existing Luna card.
The course entry uses the lead-reviewed zero-charge basis, bound to the configured
course model. Calls remain recorded; count and time limits still apply. Plain HTTP
requires explicit course opt-in and is off by default. Change `RAIL_MODEL_PROFILE`
and run startup for qualification. `RAIL_MODEL_RATE_CARD` is an optional explicit override and must
match the selected profile and model. Startup qualifies inside the API container.
There is no automatic fallback or retry after an unresolved provider attempt.

The launcher never reads model key files. Only the selected consuming process
loads one, through a read-only mount. No repository environment file is discovered.
Unset local database credentials are generated once into
`~/.local/state/railway-engine/dev-db.env` with mode 600; explicit values win.
Runtime logins are non-superuser. Only database and web ports bind loopback.

See [the configuration runbook](infra/config/README.md#portable-browser-bootstrap)
for owner setup, qualification limits, data overrides and lane cleanup.

## Try the demo

On the prepared laptop with T9 mounted and verified images built for this checkout:

```sh
RAIL_HOSTED_ENV_FILE=/absolute/path/to/your/key-file ./scripts/demo
```

Open http://localhost:3000 and try the Hungary/Austria question above. The key-file
path is required; the wrapper never opens it. This starts hosted `gpt-6-luna` with
low effort, budget scope `demo-2026-11-16`, a $0.50 scope cap and $0.04 run cap.
Stop with `./scripts/demo stop`; saved reports remain available after restarting.
It owns only the `b-demo` stack, using ports 3000 and 55411.

Preparation uses `scripts/images build --lane b-demo --output output/demo-images.json`
with `RAIL_RAW_ROOT` and `RAIL_MODEL_CACHE_ROOT` configured on T9. Rebuild after
changing image inputs. `RAIL_IMAGES_MANIFEST` can select another verified manifest.

## Contributions and defense artifacts

Start with [Why an LLM](tasks/team/defense-kit/why-an-llm.md),
[the defense story](tasks/team/defense-kit/what-we-defend.md),
[the talk outline](tasks/team/defense-kit/talk-outline.md),
[the results report](docs/defense/REPORT.md),
[Autonomy](docs/AUTONOMY.md), [the threat model](docs/THREAT_MODEL.md) and
[label provenance](docs/GOLDEN_SET_PROTOCOL.md).

Rows distinguish recorded work from tasks still needing each person's confirmation.
Merged PR author means repository authorship, not a complete attribution of human
versus assisted implementation. Each person should confirm their row under
[T3](tasks/team/T3-readme-contributions.md).

| Person | Recorded contribution and remaining confirmation | Evidence |
|---|---|---|
| Nikita Mazein (`pol3et`) | Author of merged engine/approval/evaluation fixes and team materials; final report, slides and exact personal scope **(to confirm)** | [Task list](tasks/nikita/README.md); merged PRs [#7](https://github.com/pol3et/railway-bigdata/pull/7), [#8](https://github.com/pol3et/railway-bigdata/pull/8), [#9](https://github.com/pol3et/railway-bigdata/pull/9), [#10](https://github.com/pol3et/railway-bigdata/pull/10), [#11](https://github.com/pol3et/railway-bigdata/pull/11), [#12](https://github.com/pol3et/railway-bigdata/pull/12), [#13](https://github.com/pol3et/railway-bigdata/pull/13), [#14](https://github.com/pol3et/railway-bigdata/pull/14), [#15](https://github.com/pol3et/railway-bigdata/pull/15), [#16](https://github.com/pol3et/railway-bigdata/pull/16), [#17](https://github.com/pol3et/railway-bigdata/pull/17), [#18](https://github.com/pol3et/railway-bigdata/pull/18), [#19](https://github.com/pol3et/railway-bigdata/pull/19), [#20](https://github.com/pol3et/railway-bigdata/pull/20), [#21](https://github.com/pol3et/railway-bigdata/pull/21) |
| Andrey | A2 question review and A3 relevance return retained by evaluation; table labels, testing, judge check and re-check completion **(to confirm)** | [Task list](tasks/andrey/README.md); [set provenance](src/railway_engine/evaluation/golden/defense-v1.json); [A2](tasks/andrey/A2-golden-round-2.md), [A3](tasks/andrey/A3-koralm-passage.md) |
| Lev (`LCDH997`, identity to confirm) | Author of merged Eurostat electrification profile; news/native and legacy parser work from #3 and #4 merged via #23 (merge `0ef68a92`); install receipt, measurement and safety review **(to confirm)** | [Task list](tasks/lev/README.md); merged [#2](https://github.com/pol3et/railway-bigdata/pull/2); origin [#3](https://github.com/pol3et/railway-bigdata/pull/3), [#4](https://github.com/pol3et/railway-bigdata/pull/4); merged [#23](https://github.com/pol3et/railway-bigdata/pull/23) |

The report links the final measured evidence and retains pending team/live receipts.
Slides are presented at the defense; they are not part of the repository. The team keeps a five-step backup recording made on 16 Dec on frozen revision `b550b604`; it is not committed. It runs 3:32 at normal speed or 1:46 at double speed. The team rehearsal was scheduled for 15 Dec at 13:00 UTC; notes are not recorded here.
[Runtime freeze and planned tag](output/evaluation/final/slot-summaries.md#freeze_revision).
Answers are written in English only. German and Hungarian sources are processed and quoted in the original language.
Pending checks are not claims of completion.

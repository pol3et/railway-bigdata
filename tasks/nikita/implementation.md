# Nikita-side implementation items (I1 to I23)

These are the build items that the team tasks wait on. One line each.

| Id | Item | Needed by | Unlocks |
|---|---|---|---|
| I1 | Rebuild the local stack: pull the pgvector pg18 image by digest, build the runtime and web images, migrate, bootstrap (start pulls tonight; slow network) | Mon 7 Dec | I4, I5, I11 |
| I2 | `QUICKSTART.md` for a clean laptop without the external drive | Tue 8 Dec, 12:00 | L2 |
| I3 | Data bundle: source captures only (8 statistics and about 11 PDFs, about 90 MB), tarball with SHA-256 manifest and a load config with relative paths; hosted per D10 | Tue 8 Dec, 12:00 | L2, I4 |
| I4 | Load all loadable documents keyword-only (4 GiB database memory); optional embeddings from the local cache | Tue 8 Dec | A4, L3, A2 document cases |
| I5 | Restore the review database dump (25 clean truths); convert and import A2 returns; import A3 | Wed 9 Dec | I7, L4 |
| I6 | Import the A1 labels; wire the snippet score into the documents evaluation | Wed 9 Dec | criterion 3 numbers |
| I7 | One evaluation command: three arms on the golden set with any OpenAI-compatible profile; writes results table, per-family counts, retrieval and refusal metrics, cost, latency, run folder | Thu 10 Dec, 12:00 | L4 |
| I8 | Fix A: typed derivation block (operands in order, sign, method rendered from the evaluated expression) | Sat 12 Dec | A6, calculation cases |
| I9 | Fix B: sources compared at runtime, nothing hard-coded. Publisher facts are data; the tool returns every publisher's value side by side with the difference; the agent picks one, says why and flags disagreement; remove the hard-coded Eurostat bonus in the catalogue lookup (decision D2) | Sat 12 Dec | A6, conflict cases |
| I10 | Merge all 8 finished lane branches (D5), each re-tested live; keep the speed and loading-placeholder ones minimal | Tue 8 Dec | quality |
| I11 | Shared demo for testers: stack on your laptop, shared through Tailscale (device share to Andrey, app exposed with `tailscale serve`), spend cap, open only in testing windows | Wed 9 Dec, 10:00 | A4, A6 |
| I12 | Judge: model judge, always a different model from the answering model, plus code scorer; blinded judge bundle from run 1; agreement and kappa against A5 | Fri 11 Dec, 20:00 (bundle); Sat 12 Dec (numbers) | A5, criterion 2 |
| I13 | `docs/THREAT_MODEL.md`: assets, attackers, threats, guards, tests, before and after numbers | Fri 11 Dec | L5 |
| I14 | `docs/EVAL_REPORT.md`: why an LLM, set, arms, numbers, error analysis, cost and latency, safety, limits | Mon 14 Dec, 12:00 | slides |
| I15 | Share of schema-valid outputs (first try, after repair) computed from traces | Fri 11 Dec | criterion 1 |
| I16 | Human approval step for consequential actions (report export or publish, stored-chart overwrite); shown in the demo | Thu 10 Dec | criterion 5 |
| I17 | README rewrite: setup (link to quickstart), architecture, data, models, contributions table, slides link | Sat 12 Dec | T3 |
| I18 | Export final-run traces to `output/evaluation/final/` | Sun 13 Dec | criterion 6 |
| I19 | Findings intake: merge findings files into one ranked table; new golden-case candidates from them | Thu 10 Dec, 18:00 | N6 |
| I20 | Assemble and publish the team materials after the build briefs | Sun 6 / Mon 7 Dec | N1 |
| I21 | OpenTelemetry spans around each model call, tool call and loop step, exported to a local Phoenix container and to a file for the final run | Fri 11 Dec | criterion 6 traces, L5 |
| I22 | Web cache (planned, after the urgent first days): when the agent uses a web search result, fetch the page once, store it raw, parse it and add it to document search; later questions search our store first and use paid search only when nothing is found | only if time allows before the freeze | I23 |
| I23 | Claim vs actual (planned, after I22): for any stored document (a fetched news article or one of our reports) show each claim with its quote next to the matching statistic, in a table and a chart; when no statistic matches, say so. Koralm documents are the first test case (decision D9) | only if time allows before the freeze | Andrey's use case |

See [README.md](README.md) for the people-side tasks.

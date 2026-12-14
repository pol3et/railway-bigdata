# L4 · Course-model check run (optional, short)

**Owner:** Lev · **Time:** about 1 hour (mostly waiting) · **When:** after your clean install ([L2](L2-clean-install.md)) · **Send back by:** Tue 15 Dec, 12:00 (+04:00), so it can go into the report before the freeze at 20:00

## What this is and why

The main measurement (all questions, three systems) now runs on Nikita's machine with the hosted model. Your run adds a second, independent data point: the same command on a **different model** (the course Qwen model) and a **different machine** (your install from the quickstart alone).

It shows two things at the defense: anyone can run the measurement from the README, and the agent's results are not tied to one model.

The three systems: the baseline (`lexical`), version 1 (`bounded`, the agent) and version 2 (`engine`, the agent with guards).

## What you need

- Your working install from [L2](L2-clean-install.md), updated to the latest main (`git pull`, then restart the stack as QUICKSTART.md says).
- The university VPN connected.
- The course variables in your own local env file, never committed: `RAIL_COURSE_BASE_URL`, `RAIL_COURSE_API_KEY`, `RAIL_COURSE_MODEL`, `RAIL_COURSE_INPUT_TOKEN_UPPER_BOUND` (see QUICKSTART.md, "course model"). Ask the course owner for the values.
- **Model rule:** you do not get Nikita's API key.

## Steps

1. Update to the latest main and restart the stack.
2. Set a budget scope and caps, as docs/EVALUATION.md says (`RAIL_MODEL_BUDGET_SCOPE`, `RAIL_MODEL_SCOPE_CAP_MICRO_USD`, `RAIL_MODEL_RUN_CAP_MICRO_USD`).
3. Run 10 cases on all three systems:

   ```sh
   ./scripts/eval --set defense-v1 --arms lexical,bounded,engine \
     --profile course --limit 10 --bindings "$RAIL_EVAL_BINDINGS" \
     --out "$RAIL_DATA_ROOT/defense/e-eval/runs/course"
   ```

   `--limit 10` takes questions from every family before repeating one, with a fixed seed, so your 10 cases match ours.
4. Rename the output folder to `<date>_<commit>_<model>`, for example `2026-12-15_a66cd93a_qwen`.
5. If time allows and the 10 cases look fine, run again without `--limit` (the full set).

## What to send back

Zip the run folder and send it to Nikita in Telegram or as a shared drive link. You do not need to grade the answers: we grade them blind with a different model.

The folder already holds the results per system, the traces of every model call, cost and latency, the commit and model, and the failed cases (failures are counted, never dropped).

## Done when

- All three systems finished on the 10 cases; failures are counted, not dropped.
- The folder is named with date, commit and model, and sent.

## If something is unclear

Write in the team chat. If the command stops, send the last 30 lines of its output.

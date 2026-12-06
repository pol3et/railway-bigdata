# L4 · Run the measurement

**Owner:** Lev · **Time:** about 3 hours in total (mostly waiting) · **Starts:** Thu 10 Dec, evening (dry run) · **Send back by:** Sun 13 Dec (final run)

## What this is and why

You run the one evaluation command on the full golden set for three systems: the baseline (`lexical`), version 1 (`bounded`, the agent) and version 2 (`engine`, the agent with guards). The numbers from your runs are the numbers we show in the defense.

It helps the criteria about the golden set (baseline plus two versions compared by one command), structured output (share of valid outputs from the traces) and LLMOps (traces, cost and latency next to quality).

Three runs:

| Run | When | What |
|---|---|---|
| Dry run | Thu 10 Dec, evening, about 1 hour | 10 cases only, to find problems early |
| Run 1 | Fri 11 Dec, about 1.5 hours including waiting | All three arms, full golden set, the model you chose |
| Final run | Sun 13 Dec, about 1 hour | Same, with the frozen config Nikita announces |

## What you need

- The one command, written by Nikita (item I7, ready Thu 10 Dec, 12:00). Nikita posts how to run it in Telegram.
- The golden set imported (item I5, Wed 9 Dec).
- A working model. **Model rule: you do not get Nikita's API key. Run the measurement with the course model (Qwen, through the university VPN) or with your own key, on any OpenAI-compatible model.** The judge must be a different model from the answering model. Write down which models you used (answering and judge).
- Your own working install from [L2](L2-clean-install.md).

## Steps

1. Update to the latest main and rebuild as the command's instructions say.
2. Dry run (Thu 10 Dec): run the command on 10 cases. Check that all three arms finish and write a results folder. Report problems at once.
3. Run 1 (Fri 11 Dec): run the command on the full set for all three arms.
4. Final run (Sun 13 Dec): wait for Nikita's message that the config is frozen, update to that commit, run again.
5. Name each run folder with the date, the commit and the model, for example `2026-12-13_<commit>_<model>`.
6. Check the folder (see below), then send it.

**The results folder must contain:**

- the results table (per arm, per family of questions)
- retrieval numbers and over-refusal numbers
- traces of every model call (the folder the command writes)
- cost and latency per arm
- the commit hash and the model name, written in a small text file
- the list of failed cases (failures are counted, never dropped)

## What to send back

The results folder (zip it), to Nikita in Telegram or a shared drive link, after each run: dry run Thu 10 Dec night, run 1 Fri 11 Dec (Nikita needs it by 20:00 for the judge check), final run Sun 13 Dec.

## Done when

- All three arms finished on all cases; failures are counted, not dropped.
- The run folder is named with date, commit and model.
- The folder holds everything in the list above.

## If something is unclear

Write in the team chat. If the command stops, send the last 30 lines of its output.

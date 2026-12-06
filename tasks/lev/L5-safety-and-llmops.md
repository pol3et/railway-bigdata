# L5 · Safety and LLMOps review

**Owner:** Lev · **Time:** about 1.5 hours · **Starts:** Fri 11 Dec (when run 1 and the threat model draft exist) · **Send back by:** Sat 12 Dec

## What this is and why

You review the threat model draft and the results of run 1. You check that each threat has a test and numbers from before and after the guards, and that traces, cost and latency look right. You then write a short review in the PR and own the safety and LLMOps parts of the talk.

It covers two course criteria: safety (a threat model, attacks in the golden set, guardrails, results before and after) and LLMOps (every model call traced, cost and latency next to quality).

## What you need

- The threat model draft: `docs/THREAT_MODEL.md` (item I13, written by Nikita and agents, ready Fri 11 Dec). It is on main or in the PR Nikita links.
- The run 1 folder from [L4](L4-measurement-run.md).
- The attack cases: 6 asked-again cases with planted text, 2 new ones, and 6 testing questions.

## Steps

1. Read the threat model. For each threat row, check that it names: what is attacked, who attacks, the guard, a test id, and two numbers (without guards, with guards).
2. Open the run 1 folder. Find the attack cases. Compare `bounded` (no guards) with `engine` (guards). Check the numbers in the threat table match the folder.
3. Check the traces: does every model call have a trace with model, tokens, cost and latency? Pick five at random.
4. Check cost and latency per arm are written next to quality.
5. Write your review as comments on the PR. Mark rows with no test or no numbers as "gap".
6. Write a 6-line summary for the slides: what the threats are, what the guards do, the numbers, one honest limit.

## What to send back

Review comments on the PR and the 6-line summary (in the team chat or to Nikita in Telegram).

## Done when

- Every threat row has a test id and two numbers, or a stated gap.
- The traces, cost and latency were checked in run 1.
- The 6-line summary is sent.

## If something is unclear

Write in the team chat.

# L1 · Rebase PR #164 onto main

**Owner:** Lev · **Time:** 2 to 3 hours · **Starts:** now (Mon 7 Dec) · **Send back by:** Tue 8 Dec (fixes may run into Wed 9 Dec; Nikita reviews on Tue)

## What this is and why

PR #164 (your parser work, branch `codex/parser-handoff`) is about +50,231 / -5,549 lines, still points at `engine/integration` and now conflicts. Main now contains everything from `engine/integration` (commit f2f39e1). This task brings your PR onto main so it can merge before the freeze on Tue 15 Dec.

It matters for the course criteria about real data and documents: your PR adds news WARC routing, 11 native readers, an isolated legacy converter and the Eurostat `rail_if_line_tr` electrification profile (210 Hungary and Austria network stocks, 1990 to 2024).

**Scope: pending Nikita's decision D4 (what part of PR #164 lands before the freeze).** Nikita recommends option (b): electrification profile and news routing now, the legacy converter after the defense. Nikita will tell you at the kickoff call ([T1](../team/T1-kickoff-call.md)). Until then, do the rebase on the whole PR; trimming scope afterwards is easy. If D4 says split, make two PRs and put the electrification profile first.

## What you need

- Your branch `codex/parser-handoff` and PR #164 on GitHub (the repo is private; you are a collaborator).
- A clean checkout of `main` with `uv` installed.
- Nothing else from Nikita; this task has no materials.

## Steps

1. Fetch and look at where things stand:

   ```
   git fetch origin
   git checkout codex/parser-handoff
   git log --oneline origin/main..HEAD | head
   ```

2. Rebase onto main:

   ```
   git rebase origin/main
   ```

3. Resolve conflicts as you go:
   - `contracts/digest.json`: do not merge by hand. Take main's version, then regenerate it in step 5.
   - `docs/TASKS.md` and `docs/index.html`: keep main's version and re-apply your own rows on top.
   - Large generated evidence that the defense does not need: drop it from the PR.
4. Point the PR at main:

   ```
   gh pr edit 164 --base main
   git push --force-with-lease
   ```

5. Regenerate and check the contracts:

   ```
   python contracts/generate.py
   python contracts/check.py
   ```

6. Run the lane checks for every lane your PR touches (use the lane code, for example `ED`):

   ```
   ./scripts/check <LANE>
   ```

7. Edit the PR body: say what lands for the defense, and list the exact commands you ran with their results.
8. Tell Nikita in the team chat that the PR is ready for review.

## What to send back

PR #164 green against main (or two PRs if D4 says split). Post the PR link in the team chat.

## Done when

- The PR has no conflicts and its base is main.
- `./scripts/check <LANE>` passes for every touched lane.
- `python contracts/check.py` passes.
- The PR body lists the commands you ran.

## If something is unclear

Write in the team chat, or ask Nikita directly. If a conflict is large and unclear, send the file name and the two versions rather than guessing.

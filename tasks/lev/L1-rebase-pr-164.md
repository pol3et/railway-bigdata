# L1 · Reopen PR #164 in the new repository

**Owner:** Lev · **Time:** about 3 to 4 hours across three parts · **Starts:** now (Mon 7 Dec) · **Send back by:** part 1 on Tue 8 Dec; parts 2 and 3 by Wed 9 Dec (Nikita reviews each part as it arrives)

## What this is and why

Your parser work (PR #164, about +50,000 / -5,500 lines) lives in the old private repository, which is now only an archive. The project moved to a new public repository, https://github.com/pol3et/railway-bigdata. Your branch `codex/parser-handoff` is already in the new repository, with history that matches the new `main`. This task reopens your work there as pull requests, in parts, most important first, so each part can merge before the freeze on Tue 15 Dec.

It matters for the course criteria about real data and documents. Your work adds the Eurostat `rail_if_line_tr` electrification profile (210 Hungary and Austria network stocks, 1990 to 2024), 11 native readers, news routing and an isolated legacy converter.

## The three parts

| Part | Content | Note |
|---|---|---|
| 1 | The Eurostat electrification profile | Only if it separates cleanly from the rest. If it does not, say so in the team chat and we merge parts 1 and 2 together. |
| 2 | The native readers and the news routing | |
| 3 | The legacy converter | Lowest priority. |

All parts target `main`.

## What you need

- A GitHub account. Accept the collaborator invite for the new repository first.
- A fresh clone of the NEW repository (see step 1).
- `uv` installed.
- Nothing else from Nikita; this task has no materials.

## Steps

1. Accept the collaborator invite, then make a fresh clone of the new repository in a new empty folder:

   ```
   git clone https://github.com/pol3et/railway-bigdata.git
   cd railway-bigdata
   ```

   Do not push from your old clones. They have a different history and a push from them would be rejected or would create a mess.

2. Look at your branch:

   ```
   git fetch origin
   git checkout codex/parser-handoff
   git log --oneline origin/main..HEAD | head
   ```

3. For each part, create a branch from `main` that holds only that part's files, for example:

   ```
   git checkout -b parser/part-1-electrification origin/main
   git checkout codex/parser-handoff -- <the files of that part>
   ```

   Start with part 1, then 2, then 3.
4. Conflicts, if any:
   - `contracts/digest.json`: do not merge by hand. Take main's version, then regenerate it in step 5.
   - `docs/TASKS.md` and `docs/index.html`: keep main's version and re-apply your own rows on top.
   - Large generated evidence that the defense does not need: leave it out.
5. Regenerate and check the contracts:

   ```
   python contracts/generate.py
   python contracts/check.py
   ```

6. Run the lane checks for every lane the part touches (use the lane code, for example `ED`):

   ```
   ./scripts/check <LANE>
   ```

7. Open the pull request against `main`. In the body say what lands and list the exact commands you ran with their results.
8. CI must be green. The GitHub Actions check "Engine scoped checks" is being extended to run the checks for the lanes a PR touches plus the contracts check, and it is required before merge. It must pass, and the same `./scripts/check <lanes>` must pass on your laptop.
9. Tell Nikita in the team chat that the part is ready for review. Then start the next part.

## What to send back

Up to three pull requests against `main`, one per part. Post each link in the team chat.

## Done when

- Each part is a pull request with base `main` and no conflicts.
- CI "Engine scoped checks" is green on each part.
- `./scripts/check <LANE>` passes locally for every touched lane, and `python contracts/check.py` passes.
- Each PR body lists the commands you ran.

## If something is unclear

Write in the team chat, or ask Nikita directly. If a conflict is large and unclear, send the file name and the two versions rather than guessing.

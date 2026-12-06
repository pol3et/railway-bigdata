# Tasks for the railway defense

**Goal:** Defend the railway evidence engine on 16 Dec 20:25 and get the top mark.

The defense is online, 15 minutes of talk, 20:25 to 20:50. The repository freezes on Tue 15 Dec. This folder holds every task for the three of us, one Markdown file per task, with the materials next to it.

Plan page: https://pol3et.github.io/railway-bigdata/

## The four goals

1. **It works.** The system answers railway questions with sources, and we measure how well.
2. **Anyone can run it.** A clean laptop can start it by following the quickstart.
3. **It is safe.** We know the attacks, the guards and the numbers before and after.
4. **We can show it.** A live demo, a backup recording, and everyone able to answer questions.

## Who does what

| Person | Role | Tasks | Time | Start here |
|---|---|---|---|---|
| Andrey | QA, testing and labelling; no code | 7 (A1 to A7) | about 8.5 hours | [andrey/README.md](andrey/README.md) |
| Lev | Coding teammate (parsers) | 6 (L1 to L6) | about 15 hours | [lev/README.md](lev/README.md) |
| Nikita | Builds with agents, reviews, merges | 9 (N1 to N9) plus the build items | see list | [nikita/README.md](nikita/README.md) |
| All three | Calls, check-ins, rehearsals, defense | 6 (T1 to T6) | see list | [team/README.md](team/README.md) |

Times include calls and rehearsals.

## Overview pages

- [Schedule, 6 to 16 Dec](team/schedule.md): day by day, with a column for each person
- [Grading map](team/grading-map.md): the 8 grading criteria, which tasks cover each, and what is still missing
- [Nikita's build items](nikita/implementation.md): the I1 to I23 list that tasks wait on

## How tasks work

- **One file per task.** Open it and read from the top: what and why, what you need, steps, what to send back, done when.
- **Materials sit next to the task.** HTML pages, scripts and kits are in the folders beside the task file.
- **Send results in Telegram.** Every return from Andrey is one file. Nikita imports them.
- **The repository is public.** Task files (Markdown) open on GitHub. Nikita also sends every file in Telegram as a fallback.
- **HTML pages open directly in the browser** through the links in each task (they start with `https://pol3et.github.io/railway-bigdata/tasks/`). Your answers stay in your browser. At the end the page exports a JSON file; send it to Nikita in Telegram.
- **Stuck?** Write in the team chat.

Repository: https://github.com/pol3et/railway-bigdata. Links to Markdown files follow the pattern `https://github.com/pol3et/railway-bigdata/blob/main/tasks/<folder>/<file>`, for example [Andrey's list](https://github.com/pol3et/railway-bigdata/blob/main/tasks/andrey/README.md).

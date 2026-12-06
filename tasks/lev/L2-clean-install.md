# L2 · Clean install from the quickstart

**Owner:** Lev · **Time:** about 1.5 hours · **Starts:** Tue 8 Dec, afternoon (when Nikita posts "quickstart ready" in Telegram) · **Send back by:** Tue 8 Dec, 22:00

## What this is and why

On your own laptop, follow only the quickstart from a fresh clone: install, download the data bundle, start the stack, ask the first question. Write down every snag. This is our clean-environment proof for the course: the system must run from a clean machine by following the README, without Nikita's external drive.

It helps the LLMOps criterion (runs from a clean environment, pinned dependencies, traced model calls). It is the only proof of this we will have, so be strict: do exactly what the page says and nothing else.

## What you need

- The quickstart: [QUICKSTART.md](../../QUICKSTART.md). Nikita writes it later (item I2, ready by Tue 8 Dec, 12:00), so the link may not work until then.
- The data bundle link, posted by Nikita in Telegram (source captures only, about 90 MB, with a SHA-256 manifest).
- Docker Desktop and `uv` on your laptop.
- Nikita also sends the bundle link and a copy of the quickstart in Telegram.

## Steps

1. Wait for "quickstart ready" in Telegram. Note the start time.
2. Make a fresh clone in a new empty folder. Do not reuse an old checkout.
3. Follow `QUICKSTART.md` line by line. Do not skip steps and do not use knowledge from earlier work.
4. After each step note: ok, or problem with the exact error text (copy it, do not retype).
5. Start the stack and ask the first question from the quickstart. Take a screenshot of the first answer showing a citation.
6. Note the end time.
7. Fill in the install report below and send it with the screenshot.

**Install report template** (copy it into a file named `install-report-lev.md`):

```
Machine:
OS and version:
Output of: uname -a
Docker version:
uv version:
Start time:
End time:
Total minutes:

Steps (one line each: ok, or problem + exact error):
1.
2.
3.

First question asked:
First answer had a citation: yes / no
Screenshot file:
Anything I had to do that the quickstart did not say:
```

## What to send back

`install-report-lev.md` and the screenshot, in the team chat or Telegram to Nikita, by Tue 8 Dec, 22:00.

## Done when

- You got an answer with a citation on your laptop, or you sent a precise list of blockers with exact errors.
- The report has machine, OS, Docker version, start and end time, every step marked ok or problem, and the screenshot.

## If something is unclear

Write in the team chat. A blocker is a good result: report it exactly, do not work around it silently.

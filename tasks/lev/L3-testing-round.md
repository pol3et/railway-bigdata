# L3 · Testing round

**Owner:** Lev · **Time:** about 2 hours, in two sittings (Wed 9 and Thu 10 Dec) · **Starts:** when L2 is done (or when Nikita opens the shared demo, Wed 9 Dec, 10:00) · **Send back by:** Thu 10 Dec, 18:00

## What this is and why

You do the same testing round as Andrey ([A4](../andrey/A4-testing-round.md)): 32 questions from a script (26 yours, 6 shared with Andrey). You run them on your own install, so you also test that install, with any model that works for you.

It feeds the error analysis, the safety results (some questions are attacks) and the before-and-after numbers for the course. Six questions are shared with Andrey so we can compare two people on the same questions.

## What you need

- The question script: [question-script.md](../team/testing-kit/question-script.md)
- What data the system holds: [data-we-hold.md](../team/testing-kit/data-we-hold.md). Read it first.
- The findings form: [findings-form.html](https://pol3et.github.io/railway-bigdata/tasks/team/testing-kit/findings-form.html) (opens directly in the browser). It saves answers in the browser; use "Save resume copy" at the end of each sitting.
- Your own install from [L2](L2-clean-install.md), or the shared demo address Nikita posts (the demo runs on Nikita's laptop; install Tailscale, free, and accept the device share first).
- Nikita also sends these files in Telegram.

## Steps

1. Read "data we hold".
2. Start your stack (or open the shared demo).
3. Open the findings form.
4. Ask each question exactly as written. Tick: fine, broken or skipped.
5. For anything wrong write a finding: which question, severity (high: wrong or invented fact or unsafe; medium: missing source, unit or caveat; low: wording, layout, slow), what you asked, what happened, what you expected. Add a screenshot.
6. Note the model you used in the form's header field (the course model through your VPN, or your own key).
7. Press "Export": a file `findings-lev-<date>.json` is downloaded. Keep screenshots in one folder.

## What to send back

`findings-lev-<date>.json` and the screenshots, to Nikita in Telegram, by Thu 10 Dec, 18:00.

## Done when

- Every assigned question is ticked.
- Each "broken" has a finding with severity and a screenshot.
- The file and screenshots are sent by Thu 10 Dec, 18:00.

## If something is unclear

Write in the team chat.

# A4 · Testing round: ask the system about 30 questions

**Owner:** Andrey · **Time:** about 2 hours, in two sittings · **Starts:** Wed 9 Dec, 10:00 (when Nikita opens the shared demo) · **Send back by:** Thu 10 Dec, 18:00

## What this is and why

You use a shared copy of the system the way a researcher would. You ask 32 questions from a script (26 are yours, 6 are shared with Lev). For each one you tick "fine", "broken" or "skipped". For anything wrong you write a short finding and add a screenshot.

This helps three course criteria. The findings feed the error analysis (why answers fail), the safety results (some questions are attacks), and the "before and after fixes" numbers. You are the first outside tester, so your findings decide what we fix.

## What you need

- The question script: [question-script.md](../team/testing-kit/question-script.md)
- What data the system holds: [data-we-hold.md](../team/testing-kit/data-we-hold.md). Read this first, so you know which questions should be answered and which should get "we do not hold this".
- The findings form: [findings-form.html](https://pol3et.github.io/railway-bigdata/tasks/team/testing-kit/findings-form.html) (opens directly in the browser)
- The address of the shared demo. Nikita posts it in Telegram on Wed 9 Dec at 10:00 (see "Get access" below). The demo is open only in testing windows.
- Nikita also sends these files in Telegram, as a fallback.

**Your ticks and findings are saved in the browser** and never leave your computer. Use "Save resume copy" at the end of each sitting.

## Get access to the shared demo (once, about 5 minutes)

The system runs on Nikita's laptop and is shared through Tailscale, a free tool. You will see only that one machine, nothing else.

1. Install Tailscale from tailscale.com/download and sign in (a Google or GitHub account is enough).
2. Nikita shares the laptop with you. Accept the device share when Tailscale or the email asks.
3. Nikita posts the demo address in Telegram. Open it in your browser.

## Steps

1. Read "data we hold".
2. Open the shared demo address in your browser.
3. Open the findings form in a second tab.
4. Take the questions in order. Type each question into the demo exactly as written in the script.
5. Read the answer. In the form, tick one of: fine, broken, skipped.
6. If something is wrong, write a finding (see below) and attach a screenshot.
7. Do about half on Wed 9 Dec and the rest on Thu 10 Dec.
8. Press "Export" in the form. A file `findings-andrey-<date>.json` is downloaded to your computer. Save your screenshots in one folder.

**What a good finding looks like**

> Question 14, severity: high. I asked "How many passengers did Austrian rail carry in 2022?" The answer gave a number but no source. Expected: a number with a source named. Screenshot attached.

It says which question, how bad it is, what you asked, what happened, what you expected.

**What a bad finding looks like**

> The answer was bad.

Nobody can act on this. It does not say which question, what was wrong or what you expected.

Severity guide: **high** = wrong or invented fact, or something unsafe; **medium** = right idea but missing source, unit or caveat; **low** = wording, layout, slow.

## What to send back

The file `findings-andrey-<date>.json` and the screenshots. Send them to Nikita in Telegram by Thu 10 Dec, 18:00.

## Done when

- Every assigned question is ticked.
- Each "broken" has a finding with severity and a screenshot.
- The file and screenshots are sent by Thu 10 Dec, 18:00.

## If something is unclear

Write in the team chat. You never need to read German or Hungarian; English is beside every text.

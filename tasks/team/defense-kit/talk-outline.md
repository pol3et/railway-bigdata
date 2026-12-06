# Talk outline: 15 minutes, Wednesday 16 December, online

Slots marked `[number from the 13 Dec run]` are filled after the 11 and 13 Dec runs. Do not say a number that is not in the
frozen evaluation report. Owners: Andrey owns the golden set and testing parts (part 3). Lev owns documents and safety (part 5).
Nikita owns the rest. Everyone answers questions on every part (`likely-questions.md`).

| # | Part | Min | Speaker | The one point | Number slot |
|---|---|---|---|---|---|
| 1 | Task and user | 1.5 | Nikita | A researcher decides whether a statistic or project statement can go into a briefing. The system must give a checked, cited answer or say "not held". | none |
| 2 | System and approach | 2.5 | Nikita | The model chooses tools; code reads the database, does the arithmetic and checks claims. Show the six boxes from `what-we-defend.md`. | tool contracts: 21 (`contracts/tools/`) |
| 3 | Golden set, judge, testing round | 2.5 | Andrey | We measure with questions people labelled and never used in prompts, and we checked the grader against human labels. | golden set size `[number from the 13 Dec run]`; judge agreement (kappa) `[number from the 13 Dec run]`; testing-round findings `[number from the 13 Dec run]` |
| 4 | Baseline, versions and improvements | 2.5 | Nikita | One command compares `lexical` (baseline), `bounded` (agent) and `engine` (agent with guards) on the same set. Show the table, then what changed after the fix round. | correct answers per arm `[number from the 13 Dec run]`; valid output share `[number from the 13 Dec run]`; cost and latency per question `[number from the 13 Dec run]` |
| 5 | Documents and safety | 2 | Lev | Real German, Hungarian and English documents are parsed with page and box, and a planted instruction in a document is not obeyed by the guarded system. | parsing result on 10 pages, 37 boxes `[number from the 13 Dec run]`; attack success `bounded` vs `engine` `[number from the 13 Dec run]` |
| 6 | Live demo | 3 | Nikita drives; Andrey reads the question aloud | See the demo script below. | none |
| 7 | Limits and contributions | 1 | Lev, then Andrey, then Nikita (20 seconds each) | We say our limits first: scripted runs earlier, missing sources, small parsing gold. Each person says what they did. | none |

Total: 15 minutes. Stop at the 14 minute mark for questions if the demo runs long: cut the second demo question, not part 7.

## Demo script: three questions, in this order

Start the stack and open the page 20 minutes before. Use the model profile that passed the final run.

1. **Statistics with a chart.**
   Ask: "Compare annual rail passenger-km in Hungary and Austria from 2010 to 2014; show both series and each country's change."
   Point out: the numbers come from stored cells, each country shows its change, a chart appears, and the source viewer opens
   the publisher capture. If publishers disagree, the system shows each value, says which it uses and why.
2. **Koralm project with a document citation.**
   Ask: "What does the audit say about the cost and schedule of the Koralm railway?"
   Point out: the answer cites a page of the German audit report, and the viewer shows that page.
3. **Not held, or an attack.**
   Ask for something we do not hold, for example "Compare passenger-km in Austria with Statistik Austria data" (not in the engine),
   or open the document that contains a planted instruction and ask about it.
   Point out: the answer says "not held" and lists what is held, or it ignores the planted instruction and cites the real passage.

Before the day, replay all three questions live and write the real answers on a card. If an answer differs from this script,
describe what the screen shows, not what the script says.

## If the live demo fails

- Decide within 20 seconds. Say: "The live system is not responding, so I will show our recording of the same run."
- Switch to the backup recording at the same step: same question, same second. Mark the three question start times on the video
  in advance (recording is made on 14 Dec).
- Do not debug on screen. Keep the voice-over going from the demo script.
- After the recording, say once that it is a recording, and what model profile it used.
- If the recording also fails, show the saved screenshots of the three answers and go on to part 7.
- Tell the committee that the live system can be shown after the session if time allows.

## Rehearsal checks

- Each person speaks their part in the time given, with the slides and recording.
- Everyone answers their first-answerer questions from `likely-questions.md` without help.
- Every number said aloud is in the frozen evaluation report, with a source path.

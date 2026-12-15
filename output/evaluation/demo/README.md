# Live demo evidence — 15 December

The frozen release `b550b604` was exercised with hosted `gpt-6-luna` at low effort. The earlier script used this order: open a fresh report for Hungary and Austria passenger-km and endpoint changes; open the Czechia freight source in a fresh report; return to the saved passenger chart, preview and accept indexing, inspect version 2 and Back; open the corridor-plan quotation and page; reload the original report; show the model and settled dollar cost on an answer label.

The earlier set B quotation is from the European Commission, *Fifth Work Plan for the Baltic-Adriatic Corridor*, physical PDF page 13, printed page 7: “The Corridor involves 9 rail and 7 road cross-border sections as reported in Table 1 below.” The full sentence, document, page image and visible highlight passed in each set B run. The answer label shows the model and a dollar amount marked **settled**; the home screen itself does not show the model name.

| Series and run | Checks passed | Duration (s) | One-minute load range | Outcome |
|---|---:|---:|---:|---|
| Shared a1 run 1 | 13/13 | 98.866 | 4.55–6.08 | Pass |
| Shared a1 run 2 | 13/13 | 98.093 | 4.68–6.08 | Pass |
| Shared a1 run 3 | 12/13 | 101.078 | 4.88–5.77 | Quotation timed out |
| Shared a2 set A run 1 | 9/13 | 300 limit | 10.07–13.69 | Opening partial; run timed out during quotation, three checks incomplete |
| Shared a2 set A run 2 | 13/13 | 111.712 | 7.67–12.15 | Pass |
| Shared a2 set A run 3 | 13/13 | 106.364 | 7.29–11.89 | Pass |
| Shared a2 set B run 1 | 13/13 | 120.475 | 10.43–12.48 | Pass |
| Shared a2 set B run 2 | 13/13 | 100.262 | 9.44–11.96 | Pass |
| Shared a2 set B run 3 | 13/13 | 101.372 | 7.76–9.85 | Pass |
| Round 3 isolated run 1 | 14/16 | 153.391 | 6.66–10.54 | Quotation cut; model absent on home |
| Round 3 isolated run 2 | 14/16 | 167.842 | 10.42–16.10 | Quotation cut; model absent on home |
| Round 3 isolated run 3 | 14/16 | 135.260 | 7.05–12.58 | Quotation cut; model absent on home |

Seven of nine shared-demo runs were clean, including three consecutive clean set B runs. In a1 run 3 the quotation returned partial after a timeout; the other checks passed. In set A run 1 the opening returned partial with missing endpoint summaries, and the overall run timed out at 300 seconds during quotation inspection; quotation, reload and model-cost checks did not complete. Set A used the Koralm audit baseline quotation on physical page 36, printed page 468. The a1 and set B runs used the corridor-plan quotation on physical page 13, printed page 7.

The earlier isolated-stack runs used the old script. All three returned a quotation cut at the stored passage boundary from the Austrian Court of Audit Koralmbahn report, physical page 17, printed page 15; all three also lacked the model name on the home screen. They are not clean demo passes. Their answer labels did show model and cost. Load ranges above use sampled one-minute host load; durations are run timings, not recording lengths.

The set B run 2 backup recording was deleted on 15 Dec. The team keeps a new five-step backup recording made on 16 Dec on frozen revision `b550b604`, outside the repository. It runs 3:32 at normal speed or 1:46 at double speed. The [current demo script](../../../tests/acceptance/demo/DEMO_SCRIPT.md) gives the steps and qualification results. Second-device access has not been measured; Andrey's assigned check is pending.

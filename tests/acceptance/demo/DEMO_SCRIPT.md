# Five-minute defense demo

Use the frozen release `b550b604` on the shared demo, with hosted `gpt-6-luna`
and low effort. Begin each repetition in a fresh browser context. The chart is
saved automatically; confirm the Saved indicator before editing it.

Observed shared-demo replay: **2/3 clean**, in 98.866, 98.093 and 101.078 seconds.
The quotation candidate first passed 3/3 fresh-report trials. In the third full
repetition, the quotation ended partial with `TIMEOUT`; no full quotation or page
citation was returned. Every other check passed in all three repetitions. The
backup recording is clean run 2. Three consecutive clean repetitions remain unproven.

Run these steps in this exact order:

1. Show the loaded home page. Start a fresh report and ask: “Show the annual rail passenger-km series for Hungary and Austria for 2010 through 2014. For each country separately, show the endpoint summary from 2010 to 2014: the 2014 value minus the 2010 value, in the native unit MIO_PKM.” Show all ten source values and open a value's source cell. Hungary: 7,653, 7,763, 7,769, 7,806, 7,710; endpoint change +57. Austria: 10,263, 10,778, 11,211, 11,804, 11,981; endpoint change +1,718. All values use million passenger-km. Retain this chart report URL.
2. Start a fresh report and ask: “Show the stored Eurostat rail freight tonne-kilometres value for Czechia in 2017, using its native unit MIO_TKM. No unit conversion or other calculation.” Show 15,843 million tonne-km and open its original source.
3. Return to the opening chart report. Confirm Saved. On its ten-value passenger-km chart, use Widget menu → Ask about this widget. Ask: “Index to 2010”. Review Before and After acceptance; the stored chart remains unchanged while the proposal is pending. Accept change. Show the receipt “Change applied — version 2” and the indexed chart. Version 2 here is the chart version; report history also includes the endpoint summaries. Click Back and show the exact original chart, native values and source citations restored.
4. Start a fresh report and ask: “In the stored Fifth Work Plan for the Baltic-Adriatic Corridor, quote the complete sentence beginning "The Corridor involves" about rail and road cross-border sections. Show its document and page citation.” The complete answer sentence is: “The Corridor involves 9 rail and 7 road cross-border sections as reported in Table 1 below.” Open its document citation and Open page 13. This is physical PDF page 13, printed page 7, in the European Commission Fifth Work Plan for the Baltic-Adriatic Corridor (`5th_workplan_bac.pdf`). Scroll the highlighted passage into view. The entire sentence is held in passage `4853a974-9453-5635-8bb3-deb228d19a18` of document `dd2cea3f-babb-5142-b299-01233d4bfc5f`.
5. Return to the opening chart report and reload. Show that the opening and Index conversation and the restored board persist exactly.
6. Scroll to an answer label. Show `gpt-6-luna` and its dollar amount marked settled. The model and cost demonstration uses the answer label.

For source checking, the browser harness opens all visible numeric citations and
checks each original country/year/value, both endpoint changes, the quotation's
original PDF bytes, physical page image hash and visible highlight. Index values
are checked independently against the native source arithmetic. Acceptance checks
also verify the preview, unchanged pending board and refusal of execution before
acceptance. Back must restore the exact saved board.

Record each repetition with Playwright video, close the browser context to flush
it, and retain the per-step results, native traces, screenshots, approval receipts
and timings. Every check must pass within 300 seconds in each of three consecutive
runs. Access from a second device is a separate, unmeasured condition.

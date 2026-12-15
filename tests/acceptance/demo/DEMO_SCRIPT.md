# Five-minute defense demo

Use the frozen release with all twelve PDFs and both news captures loaded, hosted
`gpt-6-luna`, low effort. Begin each repetition with a fresh browser context and a
new report. Expected numbers come from retained captures, independently of the model.
Keep the source inspector, approval previews, model and settled cost visible.

Observed frozen-release replay: all three recordings finished within five minutes,
but **0/3 are clean full-demo passes**. The hosted model name is absent on the home
screen, and all three quotation answers stop after “Projekterweiterung um”. The
original PDF continues the sentence on physical page 17 (printed page 15). The
remaining script steps passed in all three runs. Show those limits explicitly;
these recordings are evidence of the frozen behavior. The source quotation is
authentic, and its incompleteness remains visible in the backup.

Run these steps in this exact order:

1. Show the loaded home page and the selected model label.
2. Ask: “Show the annual rail passenger-km series for Hungary and Austria for 2010 through 2014. For each country separately, show the endpoint summary from 2010 to 2014: the 2014 value minus the 2010 value, in the native unit MIO_PKM.” Show all ten source values and open their source citations. Hungary: 7,653, 7,763, 7,769, 7,806, 7,710; endpoint change +57. Austria: 10,263, 10,778, 11,211, 11,804, 11,981; endpoint change +1,718. All values use million passenger-km.
3. Start a new report. Ask: “Create a line chart of Czechia annual Eurostat passenger-km for 2016 to 2018.” Show the line and source values 8,738, 9,403 and 10,220 million passenger-km.
4. Follow up: “For Austria, show only 2018, in million passenger-km.” Review Before and After acceptance. The saved board stays unchanged while the proposal is pending. A direct execution without consent must return `409 APPROVAL_REQUIRED`. Accept the proposal; inspect the receipt, new saved version and Austria's 13,122 million passenger-km result.
5. Select the latest Austria widget with Widget menu → Ask about this widget. Ask: “Change that chart to a bar chart.” Review both sides, accept, and show the saved bar with 13,122. Check that the Czechia chart remains present. Save this report URL for the return step.
6. Start a new report. Ask: “Show the stored Eurostat rail freight tonne-kilometres value for Czechia in 2017, using its native unit MIO_TKM. No unit conversion or other calculation.” Show 15,843 million tonne-km and open its original source.
7. Start a new report. Ask: “Quote a stored audit passage about Kostensteigerungen and show its document and page citation.” Open the original 2025 Projekt Koralmbahn audit citation, then **Open page 17**. This is **physical PDF page 17, printed page 15**. Scroll the highlighted passage into view. Show the exact retained quotation and the highlighted stored page image. Verify its bytes and wording against the original PDF.
8. Return to the saved chart report and reload. Verify every saved turn, answer part and chart value remains, including the accepted Austria bar and Czechia chart.
9. Show the `gpt-6-luna` label and settled cost labels, then state the measured limits. A partial answer or refusal is a failed clean-demo step even when its underlying source values are correct.

The opening, source inspection, Czechia line and Austria/bar follow-ups retain the
recommended demo order. The freight question uses the verified native-unit wording.
The quotation uses the physical page exposed by the inspector. This sequence does
not include the earlier Index to 2010 / Back demonstration; approval rejection and
exact Back are measured separately in J5 and J4.

Record each full repetition with Playwright video. Close its browser context to
flush the recording. Keep the per-question/action JSONL rows, native traces,
screenshots, source inspections, approval receipts and a timing JSON for each run.
A clean local rehearsal needs every step to pass within 300 seconds, three times
consecutively. A local recording does not prove access to the shared demo from a
second device; record that acceptance condition separately.

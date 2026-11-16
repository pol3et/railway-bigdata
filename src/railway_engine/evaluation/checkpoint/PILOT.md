# Timed independent-label pilot (procedure, not an executed result)

Keep the twelve-hour planning allowance until observed timings justify a change.
Do not claim that this procedure, an automated browser check, or generated
proposals constitute completed human labels or a quality baseline.

1. The owner issues a new versioned bundle containing two clearly marked
   synthetic practice items and four exposed development/promotion-check cases.
   Never include sealed-final cases. Preserve the issued bundle and hashes.
2. The reviewer opens the self-contained golden.html offline and practices on
   the two synthetic items. Explain source identity, locator, unit, status and
   flags. “Use source identifiers” leaves the independent value and tolerance
   blank. Do not provide expected answers or model suggestions.
3. Plan thirty minutes for the four exposed cases. Finish the current item
   without a forced timeout. Record doubts using Note and Mark unsure; a doubt
   is not a fabricated label. Save progress to an HTML file after each item and before breaks.
4. Return golden-return.json, pilot-timings.json and the saved session. The
   timer accumulates foreground active and open-item wall time. Closed-page
   time is excluded; manually record interruptions not reflected by browser
   focus. Timing alone does not measure reviewer quality.
5. Import the return with the issued database. Record the import receipt and
   whether a save/reopen/export/import cycle succeeded. The owner independently
   labels one overlap item, then records disagreements and corrections.
6. Report observed completed/unsure counts, active-time median and range for
   exposed items separately from practice, wall times, unsure reasons and
   correction counts. Retain the raw timing export. Do not extrapolate a
   promised throughput from four items, and do not silently change prior truth.

If a source is unreadable or its unit/status is unclear, keep that item unsure.
Value corrections require an independently confirmed new case version and
bundle issuance; symbolic widget expectations and seed recipes also require new
versions. Old issued payloads must remain byte-for-byte unchanged.

# b-label-fast: short blind page key

Question: how to turn the ten-page document labelling task (estimated 9 to 13
hours) into a task one person finishes in under an hour, while still giving a
key that can score the text-layer reader and Docling.

Local sources read first:
- `src/railway_engine/evaluation/documents/metrics.py`: `score_page` matches gold
  regions and cells to reader output by IoU >= 0.5, then scores cell exactness
  (value, unit, row and column headers, year), numeric token recall, text and
  order edit distance, block kinds, diacritics and quote location. `recommend`
  uses numbers lost per page, order distance and correct cells.
- `labels.py`, `preparation.py`, `_assignment.py`, `labelling/build_pages.py`:
  blind bundle issuance through Review, PageGold contract, page export envelope
  and intake checks.
- `review/__init__.py` and the restored `review.put_item` / `review.issue_bundle`
  SQL: payloads only need to be valid PageGold and blind (no proposal fields);
  regions in the issued payload are allowed.
- Lane notes in `.ship/orchestration/railway-design/lanes/b-page-qual/`.

External research: none needed. The sampler uses standard grey morphology
(black-hat/top-hat) and recursive XY cuts, implemented with numpy only.

Decision: sample 37 short boxes from the page rasters with a seeded, stratified
rule; the person types each box, plus row and column labels for table numbers.
Scoring moves from page-wide IoU matching to per-box checks against reader text
located over the box. Losses: reading order, segmentation, block kinds,
complete tables and quote locations. See the lane report for numbers.

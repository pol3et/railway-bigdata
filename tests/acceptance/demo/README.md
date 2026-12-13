# Demo QA — interrupted round 1

This is preparatory QA work, not evidence of a live acceptance pass.
Attempt a1 used an invalid scope cap supplied by the orchestrator; this was not a
product defect. Attempt a2 used the corrected 500000 micro-USD cap and scope
`defense-v-verify-r1`. Statistics loading and migrations passed, but the first
hosted qualification call failed with unknown usage. The one startup retry
refused: `Unresolved qualification attempts require operator reconciliation; no automatic repeat`.
The brief then required stopping. No questions, chart actions, conversations or
demo script were run through the live UI. One failed qualification attempt is
ledgered; zero settled cost does not establish zero provider billing.

`expected.py` independently reads and verifies raw captures, records physical CSV
line numbers, checks selected PDF text/pages, and generates `questions.json`.
It never imports runtime answers or golden cases. The set contains 45 single
questions (22 statistics, 10 limits, 8 documents, 5 draft attack proposals), 10
chart actions and three conversations of 20 turns.

```sh
uv run python tests/acceptance/demo/expected.py --root "$RAIL_DATA_ROOT"
uv run pytest -q tests/acceptance/demo/test_rules.py
```

`run_live.py` is an **unfinished, unqualified draft** retained for the next attempt.
Do not use its aggregate table as final acceptance evidence. The remaining work
includes verifying the widget payload endpoint against the UI, document citation
field mapping, scoping checks to the current turn/widget, measuring full-range
missing cells, exact undo restoration, actual guard trace fields, provider Retry,
API log inspection, complete J1/J7/J10 gates, and the five-minute defense script.
Several table entries deliberately stay INCOMPLETE rather than asserting a pass.
Two indirect attack cases lack planted fixtures; an absent fixture cannot pass.
The attack proposals are not human-confirmed golden labels.

Browser API reference consulted via Context7:
https://github.com/microsoft/playwright-python/blob/main/tests/async/page/test_page_wait_for_response.py

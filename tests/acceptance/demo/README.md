# Demo QA — interrupted round 1

This is preparatory QA work, not evidence of a live acceptance pass.
The candidate rejected the round's required scope cap before starting its database:
`ModelUnavailable: Invalid model scope cap`. The brief required stopping after one
retry. No questions, chart actions, conversations or demo script were run live.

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

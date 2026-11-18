# Recorded planning regressions

`recorded.json` extracts the thirteen assigned cases from the 18 November
`b-qa100/run2/results.jsonl` trace and `cases/cases.jsonl` bank. The latter's
expectations are drafts, not human-confirmed labels. Stored input values are
captured public statistics; execution publishes fresh synthetic evidence IDs
in the disposable test database. Nothing here is a live data collection run.

The trace's canonical tool arguments and original terminal status are retained.
`tests/engine/RL/intent_fixtures.py` supplies explicit, independently written
readings of the requests. Production code never imports these annotations or
matches question text. Tests submit the old incorrect plan against that reading,
assert the named rejection, then execute a corrected scripted proposal through
the real compiler, database arithmetic, checked publication and evidence paths.

QA021's old seven-step proposal exceeds the current six-step wire contract. Its
canonical plan is tested directly against the coverage check; its corrected
three-step plan is replayed through the runtime. Other incorrect submissions
are replayed through scripted repair calls. QA024–026 retain their original
arithmetic plans, and QA031–032 retain their first recorded aggregate proposals.

These tests establish structural coverage, arithmetic, provenance, publication
and bounded repair behavior. They do not measure a hosted model's understanding
of natural language or confer confirmed-gold status on the QA bank.

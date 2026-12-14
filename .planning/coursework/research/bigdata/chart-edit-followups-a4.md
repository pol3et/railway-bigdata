# Selected chart follow-ups

The assigned a4 brief takes precedence over the historical coursework workflow.
Local research: a3's final J4 replay scored 6/8. Its chart-3 route selected
statistics and patched the original saved Ask, creating a line chart after the
user had approved a bar chart. Chart-4 inherited that wrong presentation.

`runtime/routing/model.py` validates the selected widget but retains only its
identity. `routing/service.py` projects only identity to the router. The statistics
planner receives the original saved Ask through `loop/chips.py`, without the
current chart's countries, periods or preset. The edit planner already receives
the current preset and countries and uses checked queries and human approval.

Plan: expose allowlisted structural metadata from the current, verified chart to
the route and statistics planning calls. Teach the existing cards/prompts that
changing countries/periods on that chart is an approved edit, including additions.
Keep new analyses available. Add context isolation unit tests, AP follow-up tests,
and W consent/version tests for a bar chart, country addition, then period filter.
Do not add question classifiers or change schemas/tables.

External documentation was checked through Context7 (`/python-jsonschema/jsonschema`):
https://github.com/python-jsonschema/jsonschema/blob/main/docs/validate.rst
Existing validators remain the authority for typed tool arguments.

Validation: targeted regression tests, then all assigned local suites serially
with RL last; one frozen hosted J4 replay; J7 once if J4 reaches 7/8. Evidence and
publication decision belong in the absolute a4 attempt directory named by the brief.

Executed outcome: the full serial gate passed on the implementation commit,
including 597 RL tests. The single hosted J4 cohort scored 4/8. The original
country-addition and period-filter cases passed on the approved edit path. A
later country replacement timed out after its checked query. The next request
had no selected widget and used statistics, and later actions did not meet the
frozen oracle. These failures remain failures; publication is held.

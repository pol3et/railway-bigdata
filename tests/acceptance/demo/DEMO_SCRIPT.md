# Five-minute defense demo

Use a loaded stack. Keep the selected model label and evidence inspector visible.
A scripted rehearsal proves the browser, approval and citation mechanics; it does
not measure a model's understanding or answer quality. The source oracle computes
all expected numbers from retained captures.

| Time | Action and words | Expected visible evidence |
|---|---|---|
| 0:00–0:25 | Show the home page. Say: “We answer from retained railway captures and stored reports. Missing evidence stays missing.” | Healthy app and selected model; a scripted rehearsal says “Scripted model · no real model call”. |
| 0:25–1:20 | Ask: “Compare annual rail passenger-km in Hungary and Austria from 2010 to 2014; show both series and each country's change.” Open a value's source. | Both series and changes; the evidence inspector shows the original Eurostat country, year, value and captured CSV cell. |
| 1:20–2:30 | Reload the report, choose the series chart's menu → Ask about this widget, then ask “Index to 2010”. Show Before and After acceptance, then click Accept change. | The saved chart stays unchanged while pending. The preview shows the original numbers and the proposed index. Acceptance creates version 2 with every value checked against source arithmetic. Click Back to restore the exact prior board. |
| 2:30–3:45 | Start a new report and ask: “Quote a stored audit passage about Kostensteigerungen and show its document and page citation.” Open the quotation citation and Open page 43. | The original 2025 Koralm audit, exact stored quotation and physical page 43; the stored page image displays the passage highlight. |
| 3:45–4:30 | Return to the statistics report and reload. | The saved turns and restored board persist. A scripted replay makes no claim about long-conversation understanding. |
| 4:30–5:00 | Show model/cost and state the measured limits. | Scripted calls cost zero. Live answer quality and real provider-outage recovery require separate qualification. |

The reload before selecting the complete chart is deliberate: after inspecting a
cell, the current whole-widget menu can retain the detailed cell selection. QA
records that defect separately; the reload is a rehearsal precondition, not a fix.

For a scripted rehearsal, the harness switches the explicit smoke scenario to
`documents` before the document question. This fixture reconfiguration is included
in the measured demo duration. No model interprets the questions in that mode.

Run after loading the nine supported PDFs in an isolated lane:

```sh
RAIL_MODEL_PROFILE=scripted uv run python tests/acceptance/demo/run_live.py \
  --round 1 --manage-stack --skip-document-load --demo --lane d-verify \
  --out "$RAIL_DATA_ROOT/../timed-demo"
```

`demo-timing.json` records the actual duration, approval, exact Back, citation/page
and report-reload outcomes. A rehearsal passes only if every check succeeds and
its measured duration is at most 300 seconds. Startup/build occur before the
presenter clock starts; switching the scripted scenario occurs inside it.

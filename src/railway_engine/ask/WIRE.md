# Planning foundation

`plan_tools(skill.operations, phase="plan")` offers the three terminal tools and
catalogue retrieval. Use `phase="lookup", has_selection=True` only for the first
planning phase: it offers `catalogue_search` and `wrong_skill(widget-edit)`.
All calls use required choice, disable parallel calls, and accept exactly one call.
`decode_plan_call(name, arguments)` validates the wire and then the canonical Ask.
Compile, coverage and authorization remain required after decoding.

The canonical schema can represent a forbidden geographic sum for rule diagnostics.
The strict model projection excludes it and every operation outside the skill's
safeguarded allow-list. `contracts/generate.py` produces the model/host contracts
and both language bindings; `--check` detects drift.

`submit_plan` carries exactly one non-null `ask` or `patch`. A patch requires
`base_ref={ask_id, version}`; a full Ask requires `base_ref=null`. The store must
authorize that reference. Submitted patches and question options use
`{changes:[{field,value}]}` with unique fields.

The patch dialect is **ask-field-merge/1**: objects merge, arrays replace, explicit
null is a value. Period and frequency patches can omit fields. A full Ask still
requires their origins. In nested optional fields the generated projection uses
null for omission; when a canonical optional field also admits null, `{value:null}`
means explicitly clear it. This presence wrapper keeps nested assumption patches
lossless and within ten nesting levels. Use `encode_ask` and `encode_patch` for
host-produced examples; do not hand-maintain a second Ask schema.

Normalization remains a nested, optional nullable field in canonical Ask/Patch.
On the model wire its denominator is projected into `denominator_metric` and
`denominator_origin`, both null together when no denominator is supplied. The
encoder and decoder preserve the canonical shape and reject half-null pairs.
This lossless projection keeps normalization inside nested assumption patches
within the provider's ten-level schema limit.

Planning admission requires `PLANNING_CRITICAL`, including `forced_plan`, and a
matching `planning_schema_sha256`. `record_matches(..., planning=True)` performs
that check; ordinary admission retains `CRITICAL`. A lone successful live
`forced_plan` result is one capability measurement, not a complete profile record.

`statistics` is a draft `skill/2` bundle. Its `operations`, `rules` and
`pins_sha256` feed the rules-owned `SkillPolicy` at the ports boundary. Its recipe
files, rule packs, tool contracts and phase-role settings participate in the pin.
Disabled bundles still validate files and pins but do not import their handlers.

`TurnObservation` is host-only and closed. It follows the frozen evaluation fields,
with phase records and the current serialized `Pipeline.to_dict()` shape. Unknown
checks, costs and pins remain null. `heard` contains provenance spans; each lookup
records its tool name, typed arguments and nullable typed catalogue result.
Corrections and assumptions use the compiler's structures, including the frozen
`needs_question` undo offer with 2–4 recovery options. The diagnostic vocabulary
includes the wave-2 operation and endpoint facts. Runtime production and
persistence of this record belong to the ports and planner lanes.

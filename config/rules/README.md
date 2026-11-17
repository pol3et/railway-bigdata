# Plan rules and checked alternatives

`plan.yaml` is version-pinned with the rule schema and reviewed declarations.
Changing an existing published pin is forbidden; advance the pack version and run
`PYTHONPATH=$PWD/src .venv/bin/python scripts/pin-rules.py`.

`denominators.json` lists eligible normalization bindings. The current list is
empty. A declaration alone cannot enable normalization: the selected metric,
frequency and every requested country/period need compatible, finite, nonzero,
nonpartial cells, and the arithmetic must separately exist and be permitted.
`ratio-pairs.json` lists directional, reviewed same-table metric pairs for
P-CMP-1. The publisher and measure definitions must also agree at the frozen cut.
These declarations do not enable ratio execution.

P-FCST-1 derives each source's publication horizon from held-value metadata for
its requested country cohort. Placeholder rows and unrelated countries do not
extend it. A future tail cannot be automatically clamped. Its checked repair
offers the published series and explicitly records the removed span and steps.
P-DEN-1 similarly discloses the normalization removed by absolute-value or
ranking alternatives. Median and fitted-trend options remain hidden until their
operations and safeguards exist.

`railway_engine.rules.options.FixOption` is the single host option type. Every
candidate recompiles against the same snapshot, rules and skill pins. Coverage
accounts for dependent output gaps and reference lines; each displayed output
must contain a usable cell. Search is capped at 32 candidate compilations and
four options per violation, including compatible combinations of repairs.

The runtime reads bounded held history for the requested binding/country scope
before compiling the original Ask. This lets future-only and normalization
requests receive value-checked alternatives. Metadata witnesses outside that
scope stay value-free; incomplete exact-cell reads fail closed. The same
repeatable-read cut and existing country, cell, deadline and persistence bounds
apply, and a blocked Ask registers no manifest.

The frozen violation wire remains `{id,label,patch,safe,generator,pipeline_sha256}`.
Certificates live in `facts.fix_option_coverage` and join exactly by option ID.
`options_from_violation` validates that join; `checked_options` recomputes options
against the supplied current snapshot. Neither accepts model assertions as proof.
`to_store_offer` assigns a UUID and emits the store's `VerifiedOffer`, including
its proof list. Clients receive only stored references. Applying a stored option
still requires owner admission and fresh compilation; an old certificate is not
authority to execute against a changed snapshot.

The patch dialect stays `ask-field-merge/1`: objects merge, arrays replace, and
explicit null clears normalization. Canonical Ask and Patch keep their nested
normalization shape; the model projection is documented in `ask/WIRE.md`.

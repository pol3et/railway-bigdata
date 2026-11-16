# Legacy full-capture oracles (PR 1)

Frozen from unchanged parser at `7212b0a182bda13cabafb37781ea975491e40585`.
The test never generates its expected result. Each gzip contains canonical UTF-8
JSON (`sort_keys=True`, separators `,`/`:`, `ensure_ascii=False`), including the
ordered complete Cell list, every dataclass field, computed series key and valid
period, counters, diagnostics, artifact identity and configuration digest.
The manifest hashes the uncompressed canonical bytes. Gzip mtime is zero.

| Dataset | Cells | Series | Diagnostics |
| --- | ---: | ---: | ---: |
| rail_pa_total | 1606 | 73 | 0 |
| rail_pa_quartal | 6750 | 75 | 0 |
| sza0016 | 50 | 2 | 8 |

Inputs remain the exact gzip captures in `tests/fixtures/TF/statistics`. All six
original bootstrap SHA-256 hashes and lengths were verified against the T9 raw
store before freezing. Both DSD bundles are byte-exact originals compressed to
about 169 KB each. The 691-byte TOC gzip is an XML projection retaining the two
required dataset leaves; its own hash is distinct from its original capture hash.
No test downloads or requires T9. The manifest records both identities, and the
metadata test checks the current bootstrap manifest against the original six.

`tests/engine/A/oracle.py` reads this manifest. To onboard a fourth fixture, add
one dataset entry with its capture, frozen oracle/hash, counts and unit scales;
the equality, locator and publication harnesses require no new dataset branches.
Expected files must be independently frozen and reviewed, never regenerated to
make a candidate pass. Original TF captures must also remain available.

The database harness reconstructs the baseline Batch from frozen JSON, publishes
through CanonicalWriter/acq_writer with fixed source, dataset, series and fetch
identities, then compares a separately decoded candidate before replay. It
compares sorted complete SQL JSON rows (including decimals, digests, evidence,
reading IDs and clocks) after serial and concurrent retries, with zero new facts.
Clocks are compared only within the same capture lifecycle.

Drift cases change full retained inputs, including late rows. A fake gateway feeds
the real collection transaction. Tests verify source pause and no reading or
observation for the failed source, including a failure after the first dataset
was published inside that transaction. Unrelated sources may publish normally.
Unit tests block socket construction, connections and DNS.

## Boundaries of this PR

The legacy parser does not validate DSD codelist reference identities or membership
of otherwise syntactically valid geography codes; it checks dimension order,
codelist presence and geography syntax. Changing those semantics would violate
PR 1's no-behavior-change rule. The frozen DSD bundles retain references/codes for
PR 2's stronger drift gates. JSON-stat sparse/member-order and XLSX formula/cache
semantics require PR 4 decoders: current negative tests prove unsupported input
refusal only, not format conformance. No new decoder is claimed here.

Run `./scripts/check A`, `./scripts/check TF`, `./scripts/check K`, and
`./scripts/check-contracts`, with the lane's PostgreSQL URL and Python environment.

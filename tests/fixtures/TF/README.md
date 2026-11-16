# TF evidence fixtures

`tests/engine/TF/fixtures.py` publishes the explicitly synthetic Unicode passage
`🚆 Railway audit: Café costs are preserved exactly. No normalization.` through
the canonical writer. It contains an emoji and a decomposed combining accent.

The system runner loads the retained public statistics from `tests/fixtures/K/`
unchanged. Its B revision deliberately replaces 7653 with 7654; returning A reuses
the original bytes with a fresh fetch. These revisions are synthetic test data.
Grant amounts and membership sets in `system.py` are synthetic, not measured
project findings. No provider or hosted model is contacted by this suite.

`statistics/` contains deterministic gzip copies of all three retained publisher
CSV responses captured in the 2026-11-15 batch (8,406 observations, 150 series).
Its manifest preserves publisher URLs, exact uncompressed SHA256/byte counts and
the original batch/fetch identifiers. Original per-response times are unknown;
the regression records fresh `local_import` captures at database time. It replays
the bytes through storage, the real parser/publisher and catalogue acceptance in
an isolated database. No generated observations or external calls are used.

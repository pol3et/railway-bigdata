# TF evidence fixtures

`tests/engine/TF/fixtures.py` publishes the explicitly synthetic Unicode passage
`🚆 Railway audit: Café costs are preserved exactly. No normalization.` through
the canonical writer. It contains an emoji and a decomposed combining accent.

The system runner loads the retained public statistics from `tests/fixtures/K/`
unchanged. Its B revision deliberately replaces 7653 with 7654; returning A reuses
the original bytes with a fresh fetch. These revisions are synthetic test data.
Grant amounts and membership sets in `system.py` are synthetic, not measured
project findings. No provider or hosted model is contacted by this suite.

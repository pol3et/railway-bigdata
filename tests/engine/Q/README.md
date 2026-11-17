# Q checks and real OCR

`./scripts/check Q` runs the real synthetic Hungarian scan as well as the table
and publication tests. The scan fixture provisions an OCR helper automatically:

- Uses `COMPOSE_PROJECT_NAME` when supplied; otherwise uses a unique test project.
- Reuses the local `railway-test-ocr:tesseract-5.3.0` image, or builds the pinned
  `ocr.Dockerfile` with a 180-second limit. `RAIL_TEST_OCR_IMAGE` can select another
  already provisioned image (for example `eng-int-ocr:latest`).
- Starts only `ocr`, with no network and no host ports. Checks Tesseract 5.3.0
  and the `hun`, `deu`, `eng` language packs before running the scan.
- Removes its service container on teardown, including failed startup and failed
  tests. It refuses to replace an existing helper in the selected project.

If Docker is unavailable, or the image cannot be built within the limit, pytest
prints `OCR NOT RUN: ...` and reports the real scan as **skipped**. That skip is
unexecuted OCR evidence; it must never count as a passed scan in a release
receipt. Keep pytest's skipped count/reason or JUnit results. Recognition,
startup, wrong-version and cleanup failures remain failures.

`RAIL_TEST_OCR_CONTAINER` names an explicitly caller-managed running helper, used
by the release harness. The fixture validates it and never starts or removes it.

The known synthetic transcript checks packaging, language support and extraction.
It does not establish real-corpus OCR accuracy; the emitted JSON preserves actual
diacritic errors and denominators.

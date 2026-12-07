# Legacy Office conversion

DOC, XLS and PPT conversion runs as an explicit operator step. The parser worker consumes a retained packet and does not start a converter. Set `RAIL_LEGACY_FORMATS_ENABLED=1` on an approved intake and worker only after qualifying the converter image and its configuration.

1. Build the operator image and record its immutable image ID.

   ```sh
   docker build -f infra/containers/legacy-converter.Dockerfile --target converter -t rail-legacy-converter:local .
   docker image inspect rail-legacy-converter:local --format '{{.Id}}'
   ```

2. Convert a captured original into a retained packet. This example uses a DOC. Pass the approved image ID as `CONVERTER_IMAGE_ID`.

   ```sh
   railway-engine component documents.legacy convert --input input.doc --media-type application/msword --image "$CONVERTER_IMAGE_ID" --output output/legacy/doc-packet
   railway-engine component documents.legacy inspect --packet output/legacy/doc-packet
   ```

3. Configure `RAIL_LEGACY_PARSE_CONFIG` with the approved converter image IDs, zero vision budget, and the other values validated by `documents.legacy.jobs.read_config`. With an intake role configured in `RAIL_LEGACY_INTAKE_DATABASE_URL`, queue the packet against an existing capture handoff.

   ```sh
   railway-engine component documents.legacy queue --packet output/legacy/doc-packet --handoff output/legacy/handoff.json --raw-root "$RAIL_RAW_ROOT"
   ```

The operator can add `--allow-pdf` on Linux to permit fallback after a recorded native conversion or reader failure. Packets record both artifact hashes. Conversion uses a fresh macro-disabled profile, no network, a non-root user, read-only mounts and bounded CPU, memory, file and runtime use. The published quotation is a weak transcription. Extracted numeric cells stay held for review.

`./scripts/check E` covers packet, parse and publication behavior with synthetic controls. `scripts/check_legacy_formats.py` exercises DOC/XLS/PPT round trips, `scripts/check_legacy_pdf.py` qualifies PDF replay using the existing `rail-parser-tests-parser:latest` test image, and `scripts/check_legacy_security.py` checks isolated conversion behavior. These checks use synthetic inputs.

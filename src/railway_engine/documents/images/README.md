# Page images (lane D)

`PageImages(storage, actor_context=..., run_id=...).render_pages(artifact_sha,
renderer_config)` implements the frozen image port. Its callable form accepts
C's `RenderPagesRequest`. Use the exported `renderer_config()` to bind the
installed pypdfium2/PDFium/Pillow/PNG revision. A mismatched configuration is
rejected. These dependencies already have pins in P's documents extra.

Each PDF page is rendered on white from its effective CropBox, intersected with
MediaBox, with intrinsic rotation applied. `thumb` is 36 dpi and `view` is 150 dpi.
Dimensions must agree with displayed points times dpi / 72 within one pixel.
The initial allocation limit is 40 million pixels per image; exceeding it fails
explicitly. PDFium calls in this component are serialized; J also limits the
heavy local processor to one job.

Every image passes through R's real `Storage.put`, with `artifact_class=page_image`,
regenerable durability/retention, the original source ID, `source_artifact_sha`
and job attribution. The returned canonical `PageImageManifest` supplies page
numbers, geometry, renderer revision and both image hashes. D does not insert
`doc.page`, publish a reading, parse text, or infer claims/tables. E publishes
page rows using these hashes in its own transaction.

`convert_box(box, cropbox=..., rotation=..., origin=...)` is the single conversion:

- `bottom_left`: absolute, unrotated PDF coordinates (default).
- `top_left`: unrotated source-canvas coordinates; `source_height` is required.
- `display_top_left`: already relative to the rotated visible CropBox.

Do not pass already rotated reader coordinates as unrotated PDF boxes. Reader
adapters must identify their coordinate space explicitly. All outputs use the
displayed top-left origin, with both points and normalized boxes. Cross-edge
regions are clipped; entirely invisible, non-finite or empty boxes are refused.

`page_image(manifest, page_no, size, display=..., retention=..., regions=...)`
returns bytes for EV's endpoint. EV must supply a trusted stored manifest, rights
and evidence-resolved regions. Public-body `full` returns either size unchanged.
`excerpt` requires `view` and cited regions; everything beyond their eight-point
margin becomes RGB (224,224,224). Masked responses are transient bytes.
`link_only`, `excerpt_only` and `metadata_only` refuse images with
`DISPLAY_NOT_ALLOWED`. HTML is never rasterized: `html_excerpt` returns the cited
passage and publisher link without images. F19 has no opt-out detector.

`processors.json` conforms to C's frozen processor schema. Call
`register_processor(jobs, contracts_root=...)` to load it into J. The local adapter
resolves C's schemas, translates J's older backoff/test-reference fields and
retains the canonical manifest. Queue `documents` matches P's document worker;
priority is supplied at submission. Idempotency is
`docimg:<sha>:<renderer>@<version>`. Rendering errors and lost leases each obey the same two-attempt cap.
The handler registers images individually, then publishes only the complete
manifest through J's lease/cancellation fence. A killed job can leave registered
regenerable images; retry reuses their hashes. No partial canonical document or
successful manifest is published.

P's current command loader is:

```sh
python -m railway_engine component documents.images \
  --manifest output/checkpoint/documents.json --run-id <existing-ops-run-uuid>
# Also: python -m railway_engine.documents.images with the same arguments.
```

The manifest accepts one C render request, one PDF handoff, an array of those,
or `{ "documents": [<handoff>, ...] }`. Each result is one canonical JSON line.
The administrative command requires existing run/workspace attribution and
registers files; J's handler owns job completion. Set `RAIL_DATABASE_URL`,
`RAIL_RAW_ROOT`, `RAIL_WORKSPACE_ID` and optional `RAIL_USER_ID` in the environment.
No command reads credential files or downloads models.

Integration still owns deployment: package/mount the component registry JSON
and canonical contracts for installed workers, and provide R's runtime storage
grants. S explicitly leaves those grants to R, whose current migration does not
supply them. D acceptance uses a disposable bootstrap database connection; it
does not claim deployment under `doc_writer` or `job_runner` is ready.

Run only this lane with `./scripts/check D`. Tests use P's manifest runner/helper
and real C/DA/DB/DC/T/S/R/J files. Default disposable database port: 55442; override
with `RAIL_TEST_DATABASE_URL`. Synthetic fixture bytes and temporary marker/root
are confined to the pytest scratch directory, with no real-source capture.
Research: [official pypdfium2 API](https://pypdfium2.readthedocs.io/en/stable/python_api.html)
(render scale/CropBox, intrinsic rotation, explicit closing and thread safety).

Runtime connections: `RAIL_DATABASE_URL` must be the `doc_writer` connection;
J separately uses `RAIL_JOB_DATABASE_URL`/its configured `job_runner` DSN.
Never reuse the queue connection for storage. S's 0019b adds the two read-only
job attribution columns for the CLI; `job_runner` retains no raw write grant.
Tests seed/register processors with the deployment connection, then execute
rendering, CLI and crash/retry acceptance under the real document/job logins.

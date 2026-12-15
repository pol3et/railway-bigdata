# Start the railway evidence engine

This starts a local browser, database and evidence services from retained source
captures. The scripted smoke model needs no account or key. Documents use their
existing text layers and keyword search; OCR and dense embeddings are not enabled.

The no-key statistics example and all nine supported PDF imports were verified
from a fresh clone on 14 December 2026, including the document/page citation
example. Two bundled PDFs remain excluded, and unreadable pages remain visible as
gaps. See the measured results below; live model qualification is separate.

## What you need

- Docker Desktop running. The measured host supplied about **19.5 GiB and 8 CPUs**
  to Docker. A minimum allocation for the complete workflow is **not established**.
  The complete nine-document import passed with the shipped database and
  keyword-loader limits of 4 GiB each. Leave room for other stacks. Native Linux
  can use Docker Engine and the Compose plugin instead.
- `git`, `uv`, and a POSIX shell. On Windows, run these commands inside WSL 2 with
  Docker Desktop's WSL integration enabled. Keep the clone and data in the WSL
  filesystem, not a Windows network share: document intake uses hard links.
- An internet connection for dependencies, base images and the source bundle.
  Allow 10 GB of free space for images, the database and rendered document pages.

Python dependencies come from `uv.lock`; web dependencies come from
`web/package-lock.json`. Dockerfiles and Compose pin upstream image digests.
The build command records and verifies the locally built image IDs and input
hashes before startup. Do not substitute an old image tag.

## Clone and install

```sh
git clone https://github.com/pol3et/railway-bigdata.git
cd railway-bigdata
uv sync --frozen
```

## Download and verify the source bundle

Release candidate `data-2026-12-15b` is built and pinned below; publication is pending.
The download command becomes available when that release is uploaded.

```sh
mkdir -p "$HOME/railway-quickstart"
cd "$HOME/railway-quickstart"
curl --fail --location --output railway-data-2026-12-15b.tar.gz \
  https://github.com/pol3et/railway-bigdata/releases/download/data-2026-12-15b/railway-data-2026-12-15b.tar.gz
uv run --no-project python -c 'import hashlib,pathlib; p=pathlib.Path("railway-data-2026-12-15b.tar.gz"); actual=hashlib.sha256(p.read_bytes()).hexdigest(); assert actual == "8be012f11173c41b0d26ccf8620ccebec6e0fa661bde325c5c10b9d55c7701c9", actual; print("Archive SHA-256 verified")'
mkdir data
tar -xzf railway-data-2026-12-15b.tar.gz -C data
export RAIL_DATA_ROOT="$HOME/railway-quickstart/data"
```

Return to your clone. Verify the unpacked files before starting:

```sh
cd -
./scripts/build-data-bundle --verify --root "$RAIL_DATA_ROOT" \
  --manifest "$RAIL_DATA_ROOT/MANIFEST.sha256"
```

There are 11 statistics captures and 14 PDFs, plus `README.md`, the data-root
marker. The statistics include AT/HU railway line length, electrified and
non-electrified line length for 1990–2024, in native kilometres. KSH national
operated standard-gauge length has 2007–2025 observations and six explicit
missing cells for 2001–2006. KSH includes lines reserved for operation from 2016;
its scope is shown separately from Eurostat. The PDFs include
three Statistik Austria rail-freight releases (2023–2025). Keep the marker. There
is no dependency on an external drive or a model cache. The uncompressed inputs total about 80 MB; loading creates additional
page images and database records under this root and in the lane's Docker volume.

## Choose a model

For the first run, use the no-key smoke profile:

```sh
export RAIL_MODEL_PROFILE=scripted
export RAIL_SCRIPTED_SCENARIO=statistics
```

The smoke profile scripts the two examples in this guide. It exercises real
source loading, tools, calculations and citations; it is not a general model.

For the **course model**, first connect the university VPN. Ask the course owner
for your endpoint, model name, input bound and your own access credentials. Create
a private file outside the clone; these are its variable names (fill in values):

```dotenv
RAIL_COURSE_BASE_URL=
RAIL_COURSE_API_KEY=
RAIL_COURSE_MODEL=
RAIL_COURSE_INPUT_TOKEN_UPPER_BOUND=
RAIL_COURSE_MODEL_REVISION=
RAIL_COURSE_SERVER_REVISION=
RAIL_COURSE_TEMPLATE_REVISION=
RAIL_COURSE_ALLOW_HTTP=
```

Set `RAIL_COURSE_ENV_FILE` to that file's absolute path and
`RAIL_MODEL_PROFILE=course`. The endpoint must be reachable from Docker over the
VPN. HTTPS is the default; set `RAIL_COURSE_ALLOW_HTTP=1` only for a course endpoint
that explicitly requires HTTP.

For **your own OpenAI-compatible key**, put `RAIL_HOSTED_API_KEY` in a private file
outside the clone. Set `RAIL_HOSTED_ENV_FILE` to its absolute path and
`RAIL_MODEL_PROFILE=hosted`. The configured default is `gpt-6-luna` at the OpenAI
endpoint. For another endpoint/model, set `RAIL_HOSTED_BASE_URL`,
`RAIL_HOSTED_MODEL` and `RAIL_MODEL_RATE_CARD` explicitly; the rate card must match
the provider/model and contain reviewed prices. See
[model configuration](infra/config/README.md#portable-browser-bootstrap).
Never use or distribute someone else's key.

Both live profiles require explicit spending caps (amounts are micro-USD):

```sh
export RAIL_MODEL_BUDGET_SCOPE=quickstart-personal
export RAIL_MODEL_SCOPE_CAP_MICRO_USD=200000
export RAIL_MODEL_RUN_CAP_MICRO_USD=40000
```

Startup runs bounded model qualification inside the API container. It does not
silently switch to smoke mode if qualification fails. Do not retry an unresolved
provider attempt; inspect the recorded qualification result first.

## Build and start

Run from the clone; keep these exports in the same terminal:

```sh
export RAIL_QUICKSTART=1
export RAIL_WEB_PORT=3201
export RAIL_POSTGRES_PORT=55601
export RAIL_PYPI_INDEX_URL=https://mirrors.cloud.tencent.com/pypi/simple
./scripts/quickstart build --lane d-quick
./scripts/dev --lane d-quick
```

Open <http://localhost:3201>. Only the browser and database ports bind to localhost.
The data import is repeatable; starting again reuses the verified captures.

## First question

In **Ask a railway question**, enter:

> Compare annual rail passenger-km in Hungary and Austria from 2010 to 2014; show both series and each country's change.

Click **Start report**. Open a value citation to inspect its source evidence.
Smoke mode displays “Scripted model · no real model call”.

## Load documents and ask for a passage

```sh
./scripts/quickstart load-documents --lane d-quick
```

This loads the nine supported pinned PDFs one at a time and records publication,
unreadable pages and keyword-index results in
`$RAIL_DATA_ROOT/quickstart/documents.json`. It does not download or use model
weights. The measured import took about nine minutes; the 366-page annual report
took almost four minutes without an intermediate receipt. Each completion prints
a JSON line. Repeating the command reuses completed imports. The document snapshot
ranks the stored reports for each question, includes a named report, and selects a corpus
within the existing 100,000-identity and 8 MiB bounds. Its receipt records the
considered, selected and excluded reports; answers state how many were searched.

Two bundled originals are excluded from this quickstart and demo document set:

- `hungarian-transport-2019-q2`: encrypted PDF; the parser refuses encrypted input.
- `railway-archive-scan`: rendered dimensions exceed the one-pixel geometry tolerance.

For scripted mode, select the explicit document scenario and restart:

```sh
export RAIL_SCRIPTED_SCENARIO=documents
./scripts/dev --lane d-quick
```

For a live model, leave its profile selected. In a new report ask:

> Quote a stored audit passage about Kostensteigerungen and show its document and page citation.

Click the quotation citation, then the **Open page** button, which includes the
page number (**Open page 17** in the scripted example). Scroll within the page
viewer to the highlighted passage.
The quotation must come from stored text, with its source document and page. Unreadable pages remain
reported as gaps. To return to the scripted statistics example, set
`RAIL_SCRIPTED_SCENARIO=statistics` and start again.

## Optionally load the two retained opening articles

News loading is an explicit command in the bootstrap command family. Starting
the stack or running the PDF loader does not import news.

The public `data-2026-12-14` archive described above **does not contain these two
WARC captures**. This optional step requires the separately retained, approved
captures. Obtain them from the course owner; it does not fetch the current pages
or make a new rights decision. Keep the original filenames under
`$RAIL_DATA_ROOT/eng-b/raw/sha256/<first-two>/<next-two>/<sha256>` (or the same
hash-store path under `$RAIL_DATA_ROOT/raw/`). Required originals:

| Capture | SHA-256 | Bytes |
|---|---|---:|
| Operator opening article | `fe28c1bb691c2531ff0b5968fca7f2220f8ed72ce6febeae5cf2a90a27abeb84` | 270,947 |
| Broadcaster opening article | `10157c76017a1365418ff195a50be325fc300960893cfd413ea0e3715d4b183f` | 44,738 |

With the same verified images, data root and running lane used above:

```sh
uv run --frozen python -m railway_engine bootstrap load-news --lane d-quick
```

The loader verifies the exact bytes, reviewed source identities and retained
rights metadata before publication. Missing inputs or older sources registered
as `document` are refused; the owner must review those identities before a new
capture. It preserves the captured timestamps and original fetch/rights receipt
IDs. Repeating the command reuses completed imports. Completion receipts are in
`$RAIL_DATA_ROOT/quickstart/news.json`.

Articles enter keyword search with exact DOM passage citations, excerpt display
and original publisher links. They have no PDF page numbers. This import uses
no OCR, dense embeddings, claim extraction or model calls. For a live model, ask
in a new report:

> What does the stored operator article say about the Koralm opening celebrations?

Open its quotation citation to inspect the stored article passage and publisher
link. Then ask:

> How many passengers used the Koralm line after the opening?

The opening articles do not establish a post-opening passenger total; the answer
must say that the requested figure is not held. The scripted document example
above still uses its fixed audit question; use a qualified live model to interpret
arbitrary news questions.

## Stop and clean

```sh
./scripts/quickstart stop --lane d-quick
```

This preserves the database and saved reports. To remove this lane's database,
containers and build tags after the demo:

```sh
./scripts/lane-clean d-quick --dry-run
./scripts/lane-clean d-quick
```

The unpacked bundle and generated files under `RAIL_DATA_ROOT` are retained.
Cleaning the Docker volume removes saved reports; the next start must import
again. Run the build command again after cleaning images or changing code.

## Measured results and remaining limits

Measured on 14 December 2026 from a fresh clone of `a66cd93a` on macOS arm64,
Docker Desktop (about 19.5 GiB, 8 CPUs), and a newly downloaded public release
bundle. Dependency wheels and image layers were cached; these are not cold-build
estimates. The archive SHA-256 and all 20 unpacked files passed verification.
The test used a unique lane, free localhost ports and Docker database volumes.
The commands above retain the default example lane and ports.

| Step | Observed time | Result |
|---|---:|---|
| Clone / install locked dependencies | 13.53 / 2.67 s | Passed |
| Download public release archive | 19.37 s | Passed |
| Verify archive / unpack / verify files | 0.09 / 0.17 / 0.65 s | Passed |
| Build pinned images with Tencent mirror | 8.76 s | Passed, cached dependency layers |
| Start scripted stack and import statistics | 39.38 s | Six services healthy; 9,968 observations |
| Statistics answer | 8 s server time | Both series and changes; Eurostat value citation opened |
| Load all nine supported PDFs | 520.82 s (8 min 41 s) | Passed; 1,037 pages, 39,575 passages |
| Select document scenario and restart | 26.46 s | Six services healthy |
| Document answer | 15 s server time | Searched 6 of 9 reports; audit citation and page 17 opened |

The document receipts retain **11 failed pages** and **27 pages without text** as
gaps; successful document publication does not mean every page is readable. The
two excluded PDFs listed above were not imported. The run used the shipped 4 GiB
database and 4 GiB loader limits. A minimum Docker allocation is not established.
See the [recorded acceptance evidence](output/evidence/quickstart-2026-12-14.json)
for individual document timings, page gaps, source details and local checks.

The 13 December run failed annual-report publication and document snapshot
registration. Those failures did not recur in this supported nine-document
recheck. Importing all 11 originals, OCR and dense retrieval remain outside this
quickstart's verified path.

No hosted or course model calls were made in this recheck. The earlier hosted
qualification attempt stopped at its first named-tool probe: its ledger recorded
unknown token usage, no settlement and **723 micro-USD still reserved** under a
40,000 micro-USD scope/run cap. That attempt remains unresolved; inspect its
qualification record before any retry. There is no successful hosted answer or
provider usage receipt from these quickstart checks.

## Troubleshooting

- **If package downloads are slow:** choose a public HTTPS package mirror before
  building. Python wheels still have to match the hashes exported from `uv.lock`;
  `npm ci` still checks `package-lock.json` integrity. A mirror does not change the
  image input fingerprint. Never bypass a hash mismatch.

  ```sh
  export RAIL_PYPI_INDEX_URL=https://mirrors.cloud.tencent.com/pypi/simple
  # Optional npm mirror; the default is https://registry.npmjs.org/
  # export RAIL_NPM_REGISTRY=https://registry.npmmirror.com/
  ./scripts/quickstart build --lane d-quick
  ```

  If that Python mirror is unavailable, try
  `RAIL_PYPI_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple`.
  Unset these variables to use the official indexes. Credentials in mirror URLs
  are not supported.

- **External drive marker missing:** `RAIL_DATA_ROOT` must point to the directory
  containing the unpacked `README.md` and `raw/`, not the archive or its parent.
- **Generic platform operation failed:** first run `uv sync --frozen` in the clone.
  The launcher needs its locked Python dependencies even though services use Docker.
- **Image inputs changed:** rerun `./scripts/quickstart build --lane d-quick`.
  The quickstart intentionally refuses an image built from different source inputs.
- **Document manifest missing in the old demo:** use this guide's loader, which
  uses the tracked capture manifest. It does not need `b-docs/documents-final.json`.
- **A port is occupied:** choose unused `RAIL_WEB_PORT` and `RAIL_POSTGRES_PORT`
  values before starting, then open the chosen browser port.
- **An external-drive bind mount says "not a directory" after sleep:** verify
  that Docker can read the clone, not just that the host can. Restore Docker's
  access to the mounted drive before retrying; the files need not be missing.

## Rebuild the bundle (maintainer)

The checksum list is explicit. To add an already approved source capture, append
its checksum and data-root-relative hash-store path as one line in
`src/railway_engine/bootstrap/bundle-files.txt`. Dataset/document registration is
separate; adding bytes does not make them eligible evidence automatically.

```sh
./scripts/build-data-bundle --root "$RAIL_DATA_ROOT" \
  --manifest src/railway_engine/bootstrap/bundle-files.txt \
  --output "$HOME/railway-data-2026-12-15b.tar.gz"
```

The builder refuses changed bytes, symlinks and files outside the source stores.
It emits a reproducible archive and its SHA-256. Update the checksum in this guide
when the input selection changes. Release upload is a separate owner operation.

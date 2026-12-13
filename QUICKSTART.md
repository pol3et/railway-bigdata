# Start the railway evidence engine

This starts a local browser, database and evidence services from retained source
captures. The scripted smoke model needs no account or key. Documents use their
existing text layers and keyword search; OCR and dense embeddings are not enabled.

## What you need

- Docker Desktop running, with at least **10 GB of memory** assigned and 4 CPUs.
  The database alone has a 4 GB limit for document publication. Leave additional
  memory available if other stacks are running. Native Linux can use Docker Engine
  and the Compose plugin instead.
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

```sh
mkdir -p "$HOME/railway-quickstart"
cd "$HOME/railway-quickstart"
curl --fail --location --output railway-data-2026-12-14.tar.gz \
  https://github.com/pol3et/railway-bigdata/releases/download/data-2026-12-14/railway-data-2026-12-14.tar.gz
uv run --no-project python -c 'import hashlib,pathlib; p=pathlib.Path("railway-data-2026-12-14.tar.gz"); actual=hashlib.sha256(p.read_bytes()).hexdigest(); assert actual == "16c89b8be631cfc32e3839cd221ad7fab5319e039686d70763e56c1511a69eb8", actual; print("Archive SHA-256 verified")'
mkdir data
tar -xzf railway-data-2026-12-14.tar.gz -C data
export RAIL_DATA_ROOT="$HOME/railway-quickstart/data"
```

Return to your clone. Verify the unpacked files before starting:

```sh
cd -
./scripts/build-data-bundle --verify --root "$RAIL_DATA_ROOT" \
  --manifest "$RAIL_DATA_ROOT/MANIFEST.sha256"
```

There are 8 statistics captures and 11 PDFs, plus `README.md`, the data-root
marker. Keep the marker. There is no dependency on an external drive or a model
cache. The uncompressed inputs total about 80 MB; loading creates additional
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

This loads the 11 pinned PDFs one at a time and records publication, unreadable
pages and keyword-index results in `$RAIL_DATA_ROOT/quickstart/documents.json`.
It does not download or use model weights. Repeating it reuses completed imports.

For scripted mode, select the explicit document scenario and restart:

```sh
export RAIL_SCRIPTED_SCENARIO=documents
./scripts/dev --lane d-quick
```

For a live model, leave its profile selected. In a new report ask:

> Quote a stored audit passage about Kostensteigerungen and show its document and page citation.

Click the quotation citation, then **Open stored page**. The quotation must come
from stored text, with its source document and page. Unreadable pages remain
reported as gaps. To return to the scripted statistics example, set
`RAIL_SCRIPTED_SCENARIO=statistics` and start again.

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

## Troubleshooting

- **If package downloads are slow:** choose a public HTTPS package mirror before
  building. Python wheels still have to match the hashes exported from `uv.lock`;
  `npm ci` still checks `package-lock.json` integrity. A mirror does not change the
  image input fingerprint. Never bypass a hash mismatch.

  ```sh
  export RAIL_PYPI_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
  # Optional npm mirror; the default is https://registry.npmjs.org/
  # export RAIL_NPM_REGISTRY=https://registry.npmmirror.com/
  ./scripts/quickstart build --lane d-quick
  ```

  If that Python mirror is unavailable, try
  `RAIL_PYPI_INDEX_URL=https://mirrors.cloud.tencent.com/pypi/simple`.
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

## Rebuild the bundle (maintainer)

The checksum list is explicit. To add an already approved source capture, append
its checksum and data-root-relative hash-store path as one line in
`src/railway_engine/bootstrap/bundle-files.txt`. Dataset/document registration is
separate; adding bytes does not make them eligible evidence automatically.

```sh
./scripts/build-data-bundle --root "$RAIL_DATA_ROOT" \
  --manifest src/railway_engine/bootstrap/bundle-files.txt \
  --output "$HOME/railway-data-2026-12-14.tar.gz"
```

The builder refuses changed bytes, symlinks and files outside the source stores.
It emits a reproducible archive and its SHA-256. Update the checksum in this guide
when the input selection changes. Release upload is a separate owner operation.

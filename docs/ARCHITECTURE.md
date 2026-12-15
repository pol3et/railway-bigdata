# Railway evidence engine architecture

The defense system answers railway questions using retained statistics and
published documents. It connects answers to the evidence used to produce them.
The runtime is `src/railway_engine`. A local web app provides the interface.

```mermaid
flowchart LR
    A[Capture and acquisition] --> B[Raw store: publisher bytes and content hash]
    B --> C[Statistics decoders]
    B --> D[Document readers: passages, page and box]
    C --> E[Postgres evidence schemas]
    D --> E
    E --> F[Catalogue and search index]
    F --> G[Agent runtime: skills, phases, typed tools, bounded loop]
    G --> H[Host computation and claim / quote checks]
    H --> I[Web app: chat, answer card, charts, reports, source inspector]
    I --> J[Human approval for saved-work changes]
    J --> I
    G -.-> K[Call ledger and traces]
    L[Evaluation: three arms, golden set, judge] -.-> G
    L -.-> K
```

The arrows show the main evidence and interaction flow. Evaluation exercises the
system separately; it is not a step required for each user question. Raw bytes,
database records and search indexes have distinct roles. A source being present
does not guarantee that it contains the answer.

## Capture and raw storage

`src/railway_engine/acquisition` obtains source captures and records acquisition
context. `src/railway_engine/bootstrap` registers retained inputs for the local
system. `src/railway_engine/storage` stores and registers artifacts by content
hash. The raw store preserves the publisher's bytes; interpretation happens later.
The resulting artifact identity and capture context link downstream records back
to their source. Acquisition configuration includes `config/refresh`.

## Statistics

`src/railway_engine/statistics` and `src/railway_engine/seed_import` decode and
publish supported statistical inputs. Dataset-specific settings live in
`config/statistics`. The output is structured observations with dimensions,
units and provenance, available for catalogue lookup and calculation. Missing
values and scope matter; a published observation is not a license to infer an
unsupported comparison.

`src/railway_engine/ask` resolves and executes statistical requests.
`src/railway_engine/calculations` performs deterministic calculations and checks
operation shapes and units. Numeric results come from host computation over
stored observations, rather than arithmetic invented in answer prose.

## Documents and search

`src/railway_engine/documents` loads and parses documents, publishes their
contents and makes them searchable. It produces passages tied to source identity
and, for PDFs, page and bounding-box information for inspection. The search code
returns evidence for reading; a reader can open the source page and locate a
passage. The quickstart uses existing PDF text layers and keyword search. It
records unreadable pages as gaps; it does not enable OCR or dense embeddings.
Article passages use their document structure and source links instead of PDF
page numbers. `config/documents` contains document settings.

`src/railway_engine/catalogue` exposes descriptions and coverage of available
data. `config/catalogue` supplies reference information. The catalogue helps
select evidence; the search index helps locate passages. Neither is a substitute
for checking the underlying evidence.

## Agent runtime and tools

`src/railway_engine/skills` selects and runs skills defined under
`config/skills`. `src/railway_engine/runtime/routing` routes a request, and
`src/railway_engine/runtime/loop` manages its phases and bounded tool loop.
The model receives phase-specific typed tools, rather than unrestricted access
to the system. Tool contracts live in `contracts/tools`.

For statistics, the runtime validates a plan and delegates execution to the host.
For documents, it searches and reads stored passages. Answer checks validate
claims and quotation references against available evidence before publication.
A refusal or partial answer can be appropriate when evidence is missing or a
check fails. These checks do not guarantee that an answer is correct; observed
limitations and measured failures are in the defense report.

`src/railway_engine/models` provides model access, qualification and a call
ledger. Runtime observations and evaluation traces support inspection of what
happened. Configuration and spending limits bound model use. The scripted model
in the quickstart is a smoke profile, not a general answering model.

## Web app and saved work

`src/railway_engine/api` serves the application and evidence interfaces.
`web/src` contains the browser interface: chat, answer cards, charts, reports
and source inspection. `src/railway_engine/widgets` handles chart versions.
The interface shows citations so a reader can inspect the supporting source.

`src/railway_engine/approvals` implements the saved-work approval boundary.
The agent can propose a change to a saved chart or add a chart to an existing
report. A person sees a preview and accepts or rejects it. Acceptance creates a
new version; rejection leaves the saved work unchanged. A stale or expired
proposal cannot be applied as if it were current. See [Autonomy](AUTONOMY.md)
for the exact boundary and the model-visible tools.

## Evaluation

`src/railway_engine/evaluation` contains the evaluation harness, comparison
arms, golden-set handling and judge. `config/evaluation` defines evaluation
settings. The comparison uses lexical, bounded and engine arms on a frozen
scope. The judge assesses outputs against reference material; the harness
records results and failures. A judge result is evidence about the evaluation,
not proof of correctness in every use. The [golden set protocol](GOLDEN_SET_PROTOCOL.md)
explains label provenance and exposure limits. The [defense report](defense/REPORT.md)
contains the measured results and their limitations.

## One question, end to end

1. The browser in `web/src` sends a question through `src/railway_engine/api`.
2. `src/railway_engine/runtime/routing` and `src/railway_engine/skills` select
   an applicable route and skill. The runtime applies the phase's tool scope.
3. For a statistics question, `src/railway_engine/ask` uses the catalogue and
   stored observations, while `src/railway_engine/calculations` checks and
   computes the requested result. For a document question,
   `src/railway_engine/documents/search` finds passages for the runtime to read.
4. `src/railway_engine/runtime/loop` checks the answer and evidence references,
   then publishes the result or a bounded failure or refusal.
5. The web app renders the answer and any chart. The reader can open a citation
   in the source inspector. A proposed change to saved work waits for a person's
   decision through `src/railway_engine/approvals`.

## Data stores

The migrations in `db/migrations` define these PostgreSQL schemas:

| Schema | Role |
| --- | --- |
| `app` | Application identity and settings. |
| `ops` | Operational jobs, model calls and related control records. |
| `raw` | Raw artifact registration and provenance. |
| `acq` | Acquisition requests and capture records. |
| `core` | Shared source and evidence identities. |
| `stats` | Statistical datasets and observations. |
| `entity` | Entities and their identities. |
| `fact` | Extracted facts and relationships. |
| `doc` | Documents, pages and passages. |
| `catalog` | Catalogue and reference metadata. |
| `review` | Review items and decisions. |
| `eval` | Evaluation cases, runs and results. |
| `conv` | Conversation and turn records. |
| `serve` | Serving state, reports, widgets and approvals. |
| `agent_v` | Views exposed to the agent. |
| `admin` | Administrative views and operations. |

The content-addressed raw store holds the original bytes outside these schemas;
the database holds registrations and links. Search indexes support retrieval
from published evidence. See [Quickstart](../QUICKSTART.md) for setup and the
actual supported import path.

## Legacy

`src/railway_lakehouse` is the earlier lakehouse implementation retained as a
historical reference. The defense system uses `src/railway_engine` instead.

## Further reading

- [Autonomy and approval](AUTONOMY.md)
- [Threat model](THREAT_MODEL.md)
- [Defense results report](defense/REPORT.md)
- [Quickstart](../QUICKSTART.md)
- [Golden set protocol](GOLDEN_SET_PROTOCOL.md)

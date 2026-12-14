# Independent clean-install check (Lev, 14 December 2026)

Fresh clone of public main `121fcf9df760d47c91ce1355c52378039578cf18`, Windows 11 / Ubuntu 24.04 WSL 2 (x86_64), Docker Desktop 29.9.3, uv 0.12.10. The WSL VM reported 7.6 GiB RAM and 12 logical CPUs. No external drive or model cache. This check used the unmodified checkout and the documented scripted profile; it does not qualify a hosted model or prove general answer quality.

| Step | Result |
|---|---|
| `git clone`, `uv sync --frozen` | Passed; 73 packages installed |
| Download released source bundle and check archive SHA-256 | Passed, 41,311,360 bytes; hash `16c89b8be631cfc32e3839cd221ad7fab5319e039686d70763e56c1511a69eb8` |
| `./scripts/build-data-bundle --verify` | 20 files verified |
| `./scripts/quickstart build --lane d-quick` | Tencent mirror stalled on the 162.4 MiB language-detector dependency. Cancelled the stalled build, unset `RAIL_PYPI_INDEX_URL` as documented, rebuilt successfully (1m 51s). |
| `./scripts/dev --lane d-quick` | All six services healthy; 9,968 observations, 221 series, four readings, 13 artifacts, zero network calls during bootstrap. |
| First statistics question | Completed, 14.63 s server latency, no real model call. Austria 10,263 to 11,981 million passenger-km (+1,718); Hungary 7,653 to 7,710 (+57), 2010–2014. Opened the Eurostat 2010 Austria observation through the value chip and evidence drawer. [Publisher source](https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/data/rail_pa_total). |
| `./scripts/quickstart load-documents --lane d-quick` | All nine supported PDFs published, 1,037 pages, 39,575 passages; 13m 22s total, shipped memory limits. Two excluded bundled PDFs remain excluded by the documented encryption/geometry gates. |
| Scripted document scenario and source-specific question | Stack healthy; the question “Quote a stored audit passage about Kostensteigerungen and show its document and page citation.” ended `partial`, `TIMEOUT`, 8,398 ms server latency. No quotation/page citation passed. |

The full unmodified quickstart attempt took approximately 34 minutes, including environment corrections and the first mirror stall. WSL integration was initially disabled (Docker error: `The command 'docker' could not be found in this WSL 2 distro.`); enabling the documented prerequisite resolved it. The normal login shell was needed to access the already installed WSL uv. The first statistics screenshot and detailed install receipt are available to the team separately. The additional local live-model compatibility work is not part of this clean-install result.

Document publication result (counts from the loader's recorded output):

| PDF | Pages | Passages |
|---|---:|---:|
| Koralm audit 2025 | 124 | 3,790 |
| Koralm baseline audit | 102 | 3,534 |
| EU megaprojects 2020 | 94 | 2,905 |
| ÖBB infrastructure annual 2025 | 366 | 16,654 |
| Baltic-Adriatic plan | 59 | 2,182 |
| MEK 08644 | 88 | 2,740 |
| MEK 10927 | 78 | 2,964 |
| Koralm grant fiche | 2 | 46 |
| ERA safety 2022 | 124 | 4,760 |
| **Total** | **1,037** | **39,575** |

The successful import of the annual report is an observed result on this machine, not a universal memory requirement; complete document-question acceptance remains partial.

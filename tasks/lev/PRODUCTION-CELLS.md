# Block 3 · What the production reader extracted

On all 17 human-labelled numbers, **0/17 matched the printed text and 0/17 matched the decimal value**. All four pages had text. The default retained-PDF reader returned each as `needs_review` and produced zero tables. Numeric precision is undefined because there were no predicted cells. This measures a gap in producing structured cells. It cannot measure conversion accuracy on detected cells.

| Slot and PDF page | Labels | Production printed | Production numeric | With boxes printed | With boxes numeric |
|---|---:|---:|---:|---:|---:|
| DE1 · 45 | 2 | 0 | 0 | 0 | 0 |
| HU1 · 8 | 4 | 0 | 0 | 0 | 2 |
| HU2 · 9 | 6 | 0 | 0 | 0 | 2 |
| EN1 · 16 | 5 | 0 | 0 | 0 | 0 |
| All | 17 | 0% | 0% | 0% | 23.5% |

The paired control reproduces [the published result](../../docs/defense/parsing-score.md). The evaluation adapter supplies the numeric boxes and builds candidate cells from words there. All four numeric matches came from Hungarian pages. Those matches demonstrate the contribution of supplied locations on this sample. The control also missed 13 numbers despite the boxes.

## Method and limits

- Code base `7fce4dc1`. Follow [the production loader](../../src/railway_engine/documents/load/service.py) through DocumentParser and retained-family table normalization. Default R1, no model artifacts, no OCR or optional R2 Docling, no publication. Select only by physical page and language from verified original bytes. No typed text or geometry enters production.
- Validate the blind assignment and returned labels. All four pages with numeric cells included, six others have no cell labels. Keep the original annotations and caveats. One-to-one bounding boxes at IoU ≥ 0.5. Count normalized printed equality independently of Decimal equality over all labels. Missing output counts as a miss. Missing bytes or failed parsing aborts the run.
- [Recorded counts and SHA-256 identities](production-result.json). DE1 came from the retained store. Recovered the matching [KSH transport chapter](https://www.ksh.hu/evkonyvek/2022/magyar-statisztikai-evkonyv-2022/pdf/statevk2022_5_6.pdf) and [ECA report](https://www.eca.europa.eu/Lists/ECADocuments/JUS_2021/JUS_2021_EN.pdf) by digest. These are development examples, unsuitable for whole-corpus estimates.

## Repeat

Use the keyword image dependencies with Python 3.12, pdfplumber 0.11.10 and NumPy 2.5.4 from uv.lock. Place the three verified files under `$RAIL_DATA_ROOT/raw/sha256/aa/bb/aabb…`. From the repository root run

```sh
export PYTHONPATH=src:.
python -m unittest discover -s tasks/lev -p 'test_production_cells.py'
python tasks/lev/production_cells.py --data-root "$RAIL_DATA_ROOT"
```

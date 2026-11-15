"""Frozen geometry matching and support-aware exact metrics (no trained judge)."""

from collections import Counter
from decimal import Decimal, InvalidOperation
import re
import unicodedata
from railway_engine.documents.tables.quality import numeric_quality


def count(n, d):
    return dict(numerator=n, denominator=d, value=n / d if d else None)


def edit(a, b):
    previous = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        row = [i]
        for j, y in enumerate(b, 1):
            row.append(min(row[-1] + 1, previous[j] + 1, previous[j - 1] + (x != y)))
        previous = row
    return previous[-1]


def normalized(text):
    return " ".join(unicodedata.normalize("NFC", text).split())


def iou(a, b):
    if not a or not b:
        return 0
    intersection = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(
        0, min(a[3], b[3]) - max(a[1], b[1])
    )
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - intersection
    return intersection / union if union > 0 else 0


def match(gold, predicted):
    pairs = sorted(
        (
            -iou(g.get("bbox_norm"), p.get("bbox_norm")),
            str(g.get("id", i)),
            str(p.get("id", j)),
            i,
            j,
        )
        for i, g in enumerate(gold)
        for j, p in enumerate(predicted)
        if iou(g.get("bbox_norm"), p.get("bbox_norm")) >= 0.5
    )
    used_g, used_p, result = set(), set(), {}
    for _, _, _, i, j in pairs:
        if i not in used_g and j not in used_p:
            used_g.add(i)
            used_p.add(j)
            result[i] = j
    return result


def correct(g, p):
    if g.get("value_num") is None:
        return (
            normalized(g.get("text", "")) == normalized(p.get("text", ""))
            and p.get("value_num") is None
        )
    if not {"row_header", "col_header", "year", "year_required"} <= g.keys():
        return False
    try:
        values = Decimal(g["value_num"]) == Decimal(p.get("value_num") or "NaN")
    except (InvalidOperation, ValueError):
        return False
    return (
        values
        and g["unit"] == p.get("unit")
        and g["row_header"] == p.get("row_header")
        and g["col_header"] == p.get("col_header")
        and (
            not g["year_required"]
            or g["year"] is not None
            and g["year"] == p.get("year")
        )
    )


def score_page(gold, prediction):
    gs, ps = gold.get("cells", []), prediction.get("cells", [])
    pairs = match(gs, ps)
    exact = {i for i, j in pairs.items() if correct(gs[i], ps[j])}
    eligible = {
        j
        for j, p in enumerate(ps)
        if numeric_quality(
            p,
            prediction.get("status", "failed"),
            prediction.get("retention", "original_bytes"),
        )["verdict_eligible"]
    }
    numeric = {i for i, g in enumerate(gs) if g.get("value_num") is not None}
    usable = {i for i in exact & numeric if pairs[i] in eligible}
    usable_tables = []
    for table in sorted({g["table_id"] for g in gs}):
        required = {i for i in numeric if gs[i]["table_id"] == table}
        if (
            required
            and required <= usable
            and not any(
                j in eligible and j not in pairs.values() for j in range(len(ps))
            )
        ):
            usable_tables.append(table)
    unflagged = sum(j in eligible and (i not in exact) for i, j in pairs.items()) + len(
        eligible - set(pairs.values())
    )
    gr, pr = gold.get("regions", []), prediction.get("regions", [])
    regions = match(gr, pr)
    inverse = {v: k for k, v in regions.items()}
    text = "\n".join(r["text"] for r in gr)
    observed = "\n".join(r["text"] for r in pr)
    a, b = normalized(text), normalized(observed)
    # Token edit distance is bounded by the page/input limits, without quadratic character matrices.
    tokens = lambda s: Counter(re.findall(r"[-−+]?\d+(?:[.,]\d+)*", s))
    gt, pt = tokens(a), tokens(b)
    overlap = sum((gt & pt).values())
    order = gold.get("reading_order", [])
    predicted_order = [
        gr[inverse[j]]["id"] if j in inverse else "unmatched:" + str(j)
        for j in range(len(pr))
    ]
    distances = edit(a.split(), b.split())
    order_distance = edit(order, predicted_order)
    accents = "őűáéöüäß"
    ga = Counter(c for c in a if c in accents)
    pa = Counter(c for c in b if c in accents)
    quote_regions = gold.get("quotes", [])
    quote_hits = sum(
        q["text"] in observed
        and any(
            q["text"] in p["text"] and iou(q["bbox_norm"], p.get("bbox_norm")) >= 0.5
            for p in pr
        )
        for q in quote_regions
    )
    return dict(
        cell_exact=count(len(exact), len(gs) + len(ps) - len(pairs)),
        usable_cells=count(len(usable), len(numeric)),
        usable_tables=usable_tables,
        unflagged_errors=unflagged,
        numeric_recall=count(overlap, sum(gt.values())),
        numeric_precision=count(overlap, sum(pt.values())),
        text_edit=count(distances, max(len(a.split()), len(b.split()))),
        order_edit=count(order_distance, max(len(order), len(predicted_order))),
        block_kinds=count(
            sum(
                gr[i].get("block_kind", gr[i]["kind"])
                == pr[j].get("block_kind", pr[j]["kind"])
                for i, j in regions.items()
            ),
            len(gr) + len(pr) - len(regions),
        ),
        diacritic_errors=count(
            sum((ga - pa).values()) + sum((pa - ga).values()), sum(ga.values())
        ),
        quote_location=count(quote_hits, len(quote_regions)),
        elapsed_s=prediction.get("elapsed_s"),
        numeric_missing=sum(gt.values()) - overlap,
        order_distance=order_distance,
        cell_correct=len(exact),
        usable_gold_indices=sorted(usable),
    )


def recommend(pairs):
    if not pairs:
        return "insufficient_support"
    if (
        all(
            x["structural"]["numeric_missing"] <= x["text_layer"]["numeric_missing"] + 1
            for x in pairs
        )
        and sum(x["structural"]["order_distance"] for x in pairs)
        < sum(x["text_layer"]["order_distance"] for x in pairs)
        and sum(x["structural"]["cell_correct"] for x in pairs)
        > sum(x["text_layer"]["cell_correct"] for x in pairs)
    ):
        return "structural"
    return "hybrid"

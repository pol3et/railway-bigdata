"""Short blind page key: seeded snippets typed by a person, and their scoring.

The full page copy (every box, word, cell and the reading order) was estimated
at 9-13 hours. This key samples a fixed set of small snippets from each page
raster instead. Ink is found by grey morphology (dark or light marks on a flat
ground), split into line pieces by recursive whitespace cuts, and a seeded,
vertically stratified draw picks the pieces. Reader output is never an input,
so the key stays independent of both readers.

Each snippet is an ordinary PageGold region with empty ``text`` in the issued
payload. The person types what is inside each box (or marks it unreadable);
on table pages a typed number also gets the first words of its row label and
its column label. The return is ordinary PageGold: typed regions, and one cell
per typed number. It carries no reading order and no region segmentation.
"""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
import random
import re
import unicodedata
from uuid import UUID, uuid4

import numpy as np

SAMPLER = "railway-snippets/1"
EXPORT = "railway-snippet-export/1"
EXPORT_2 = "railway-snippet-export/2"  # /1 plus ``metrics`` (what each typed number measures)
MAX_METRIC = 200
TILE = 24
STROKE = 15  # morphology window, wider than any printed stroke at 150 dpi
CONTRAST = 60
RULE = 48  # unbroken ink runs this long are table or chart rules, not words
MIN_H, MAX_H = 7, 90
MAX_WORDS = 3
MAX_WIDTH = 0.5
PAD = 3

# Snippets per slot. Table pages draw 60% of their snippets from number-sized
# pieces and ask for row/column labels; the chart page draws half from them.
# Web bands are layout notes taken from the source screenshot alone (article
# body between the headline and the end of the story), never from a reader.
PLAN = {
    "DE1": dict(count=5, short_share=0.6, labels=True),
    "DE2": dict(count=3),
    "HU1": dict(count=6, short_share=0.6, labels=True),
    "HU2": dict(count=6, short_share=0.6, labels=True),
    "EN1": dict(count=5, short_share=0.6, labels=True),
    "EN2": dict(count=3),
    "SC1": dict(count=1),
    "CH1": dict(count=4, short_share=0.5),
    "WEB1": dict(count=2, band=(0.42, 0.50)),
    "WEB2": dict(count=2, band=(0.10, 0.875)),
}
SEP = "[   ]"
NUMBER = re.compile(r"^[-−+]?\d+(?:(?:" + SEP + r"|[.,])\d+)*" + SEP + r"?%?$")


# ---------------------------------------------------------------- geometry


def _filter(gray: np.ndarray, size: int, op) -> np.ndarray:
    """Separable grey min/max filter with edge padding (numpy only)."""
    from numpy.lib.stride_tricks import sliding_window_view as windows

    r = size // 2
    g = op(windows(np.pad(gray, ((0, 0), (r, r)), mode="edge"), size, axis=1), axis=-1)
    return op(windows(np.pad(g, ((r, r), (0, 0)), mode="edge"), size, axis=0), axis=-1)


def _lines(mask: np.ndarray, length: int) -> np.ndarray:
    """Pixels on an unbroken horizontal ink run of at least ``length``."""
    m = mask.astype(np.int32)
    zero = np.zeros((m.shape[0], 1), np.int32)
    c = np.concatenate([zero, np.cumsum(m, axis=1)], axis=1)
    full = (c[:, length:] - c[:, :-length]) == length  # the window starting at j is all ink
    if not full.any():
        return np.zeros_like(mask)
    starts = np.concatenate([zero, np.cumsum(full, axis=1)], axis=1)
    idx = np.arange(m.shape[1])
    hi = np.minimum(idx + 1, full.shape[1])
    lo = np.clip(idx - length + 1, 0, full.shape[1])
    return (starts[:, hi] - starts[:, lo]) > 0


def ink_mask(gray: np.ndarray) -> np.ndarray:
    """Thin dark or light marks on a flat ground (black-hat / top-hat).

    Flat areas and edges between flat areas (chart bars, pie slices, shaded
    table headers) give no response. Light marks count only on tiles darker
    than the paper (white words on a coloured bar); otherwise the gaps between
    dark letters would read as light ink. Long rules are removed.
    """
    g = gray.astype(np.float32)
    closing = _filter(_filter(g, STROKE, np.max), STROKE, np.min)
    opening = _filter(_filter(g, STROKE, np.min), STROKE, np.max)
    h, w = g.shape
    th, tw = -(-h // TILE), -(-w // TILE)
    tiles = np.pad(g, ((0, th * TILE - h), (0, tw * TILE - w)), mode="edge")
    tiles = tiles.reshape(th, TILE, tw, TILE).transpose(0, 2, 1, 3).reshape(th, tw, -1)
    background = np.repeat(np.repeat(np.median(tiles, axis=2), TILE, 0), TILE, 1)[:h, :w]
    mask = ((closing - g) > CONTRAST) | (((g - opening) > CONTRAST) & (background < np.median(g) - 40))
    return mask & ~_lines(mask, RULE) & ~_lines(mask.T, RULE).T


def _runs(flags: np.ndarray, gap: int) -> list[tuple[int, int]]:
    """Inked runs; runs closer than ``gap`` empty positions are merged."""
    idx = np.flatnonzero(flags)
    if not idx.size:
        return []
    breaks = np.flatnonzero(np.diff(idx) > gap)
    starts = np.concatenate(([idx[0]], idx[breaks + 1]))
    ends = np.concatenate((idx[breaks] + 1, [idx[-1] + 1]))
    return list(zip(starts.tolist(), ends.tolist()))


def pieces(mask: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Recursive XY cut into leaf boxes (x0, y0, x1, y1) in pixels."""
    out, stack = [], [(0, 0, mask.shape[1], mask.shape[0])]
    while stack:
        x0, y0, x1, y1 = stack.pop()
        sub = mask[y0:y1, x0:x1]
        # A row touched only by a stray ascender or descender still separates lines.
        rows = _runs(sub.sum(1) > max(2, 0.01 * (x1 - x0)), 1)
        if not rows:
            continue
        if len(rows) > 1:
            stack.extend((x0, y0 + a, x1, y0 + b) for a, b in rows)
            continue
        y0, y1 = y0 + rows[0][0], y0 + rows[0][1]
        # Word gaps grow with the type size; column and cell gaps are wider.
        cols = _runs(mask[y0:y1, x0:x1].any(0), max(12, min(y1 - y0, 28)))
        if len(cols) > 1:
            stack.extend((x0 + a, y0, x0 + b, y1) for a, b in cols)
            continue
        out.append((x0 + cols[0][0], y0, x0 + cols[0][1], y1))
    return sorted(out, key=lambda b: (b[1], b[0]))


def text_like(mask: np.ndarray, box, gray: np.ndarray | None = None) -> bool:
    """Line-sized, thin-stroked marks on a flat ground."""
    x0, y0, x1, y1 = box
    if not MIN_H <= y1 - y0 <= MAX_H or x1 - x0 < 6:
        return False
    sub = mask[y0:y1, x0:x1]
    if sub.sum() < 30 or not 0.06 <= sub.mean() <= 0.6:
        return False
    if gray is not None:  # photographs and textures have no flat ground
        ground = gray[y0:y1, x0:x1][~sub]
        if ground.size and np.mean(np.abs(ground - np.median(ground)) < 40) < 0.7:
            return False
    core = sub.copy()  # filled shapes survive a 7x7 erosion; print strokes do not
    for dy in range(-3, 4):
        for dx in range(-3, 4):
            core &= np.roll(np.roll(sub, dy, 0), dx, 1)
    return core.sum() <= 0.2 * sub.sum()


def short(box) -> bool:
    """Number-sized pieces (single cells, labels); geometry only."""
    return box[2] - box[0] <= 4 * (box[3] - box[1])


def words(mask: np.ndarray, box) -> list[tuple[int, int]]:
    x0, y0, x1, y1 = box
    gap = max(3, round(0.3 * (y1 - y0)))
    return [(x0 + a, x0 + b) for a, b in _runs(mask[y0:y1, x0:x1].any(0), gap)]


def seed_for(image_sha: str, slot: str) -> int:
    return int(hashlib.sha256(f"{SAMPLER}|{slot}|{image_sha}".encode()).hexdigest()[:16], 16)


def _stratified(leaves, count, rng):
    """One seeded pick per equal vertical stratum; empty strata borrow from the rest."""
    if not leaves or count <= 0:
        return []
    lo, hi = min(b[1] for b in leaves), max(b[3] for b in leaves)
    step = (hi - lo) / count
    chosen, used = [], set()
    for stratum in range(count):
        a, b = lo + stratum * step, lo + (stratum + 1) * step
        pool = [i for i, x in enumerate(leaves) if i not in used and a <= (x[1] + x[3]) / 2 < b]
        pool = pool or [i for i in range(len(leaves)) if i not in used]
        if not pool:
            break
        pick = rng.choice(pool)
        used.add(pick)
        chosen.append(leaves[pick])
    return chosen


def sample(gray: np.ndarray, *, count: int, seed: int, band=(0.0, 1.0), short_share: float = 0.0):
    """Up to ``count`` snippet boxes (x0, y0, x1, y1) in pixels, top to bottom.

    ``short_share`` of the picks come from number-sized pieces. Long pieces are
    cut to a seeded run of at most ``MAX_WORDS`` words within ``MAX_WIDTH`` of
    the page width, so each snippet is quick to type.
    """
    mask = ink_mask(gray)
    h, w = mask.shape
    top, bottom = band[0] * h, band[1] * h
    leaves = [b for b in pieces(mask) if text_like(mask, b, gray) and top <= (b[1] + b[3]) / 2 < bottom]
    rng = random.Random(seed)
    small = [b for b in leaves if short(b)]
    chosen = _stratified(small, min(round(count * short_share), len(small)), rng)
    chosen += _stratified([b for b in leaves if b not in chosen], count - len(chosen), rng)
    result = []
    for box in chosen:
        ws = words(mask, box)
        if len(ws) > MAX_WORDS or box[2] - box[0] > MAX_WIDTH * w:
            start = end = rng.randrange(max(1, len(ws) - MAX_WORDS + 1))
            while (end + 1 < len(ws) and end + 1 - start < MAX_WORDS
                   and ws[end + 1][1] - ws[start][0] <= MAX_WIDTH * w):
                end += 1
            box = (ws[start][0], box[1], ws[end][1], box[3])
        result.append(box)
    return sorted(result, key=lambda b: (b[1], b[0]))


def normalize_box(box, size, pad=PAD):
    w, h = size
    x0, y0, x1, y1 = box
    return [round(max(0, x0 - pad) / w, 5), round(max(0, y0 - pad) / h, 5),
            round(min(w, x1 + pad) / w, 5), round(min(h, y1 + pad) / h, 5)]


def load_gray(path) -> np.ndarray:
    from PIL import Image

    with Image.open(path) as image:
        return np.asarray(image.convert("L"), dtype=np.float32)


def snippet_regions(gray: np.ndarray, *, slot: str, image_sha: str, count: int,
                    band=(0.0, 1.0), short_share: float = 0.0, **_) -> list[dict]:
    boxes = sample(gray, count=count, seed=seed_for(image_sha, slot), band=band, short_share=short_share)
    size = (gray.shape[1], gray.shape[0])
    return [dict(id=f"{slot}-s{i:02d}", kind="text", bbox_norm=normalize_box(b, size), text="")
            for i, b in enumerate(boxes, 1)]


# ---------------------------------------------------------------- issuance


def asks_labels(slot: str, plan=PLAN) -> bool:
    return bool(plan.get(slot, {}).get("labels"))


def issue(selection: dict, assignee: str, out, *, review=None, plan=PLAN) -> dict:
    """Issue one blind snippet item per page through Review (or as a local draft).

    The payload is the page's PageGold identity with the snippet boxes as
    regions whose text is empty. Nothing else is filled in.
    """
    from labelling.build_pages import canonical_hash, validate

    UUID(assignee)
    items, assets = [], {}
    for entry in selection["pages"]:
        slot = entry.get("slot") or entry["gold"]["page_id"]
        if slot not in plan:
            raise ValueError(f"no snippet plan for {slot}")
        page = deepcopy(entry["gold"])
        data = Path(entry["image_path"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != page["image_sha_view"]:
            raise ValueError("image hash mismatch")
        assets[page["image_sha_view"]] = data
        regions = snippet_regions(load_gray(entry["image_path"]), slot=slot,
                                  image_sha=page["image_sha_view"], **plan[slot])
        if not regions:
            raise ValueError(f"no snippet found on {slot}")
        page.update(regions=regions, cells=[], reading_order=[], human_confirmed=False,
                    confirmed_by=None, confirmed_at=None, pool="dev")
        validate("page-gold", page)
        items.append(page)
    payloads = [{"kind": "pages", "data": page} for page in items]
    if review is not None:
        ids = [review.create_item("parse.page_gold", payload,
                                  subject_refs={"artifact_sha256": payload["data"]["artifact_sha256"]})
               for payload in payloads]
        issued = review.bundle(ids, assignee=assignee, mode="blind", pool="dev")
    else:
        issued = dict(schema_version="railway-review-bundle-v1", bundle_id=str(uuid4()),
                      assignee=assignee, assignee_role="reviewer", mode="blind",
                      created_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"), pool="dev",
                      audit_fraction="0.05", minimum_audit_items=1, items=[])
        for payload in payloads:
            issued["items"].append(dict(item_id=str(uuid4()), revision=payload["data"]["revision"],
                                        item_kind="parse.page_gold", payload=payload,
                                        payload_sha256=canonical_hash(payload),
                                        label_space=["confirmed", "unsure"]))
        issued["bundle_sha256"] = canonical_hash(issued)
    check_issued(issued)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "assignment.json").write_text(json.dumps(issued, indent=2, ensure_ascii=False) + "\n")
    (out / "selection.json").write_text(json.dumps(selection, indent=2, ensure_ascii=False) + "\n")
    (out / "exposures.json").write_text(json.dumps([dict(
        kind="blind_assignment", at=datetime.now(UTC).isoformat(),
        bundle_sha256=issued["bundle_sha256"], sampler=SAMPLER)], indent=2) + "\n")
    return issued


def check_issued(issued: dict) -> None:
    """A snippet bundle is blind: boxes only, no words, cells, order or confirmation."""
    from labelling.build_pages import _verify

    _verify(issued, "pages")
    if issued["mode"] != "blind" or any("prelabel" in item for item in issued["items"]):
        raise ValueError("blind assignment required")
    for item in issued["items"]:
        page = item["payload"]["data"]
        if (not page["regions"] or any(r["text"] for r in page["regions"]) or page["cells"]
                or page["reading_order"] or page["human_confirmed"]):
            raise ValueError("snippet payload must carry empty boxes only")


# ---------------------------------------------------------------- returns


def number_value(text: str, language: str = "en") -> str | None:
    """A number as printed -> canonical decimal string; None if not a number.

    German and Hungarian print a decimal comma, English a decimal point. Spaces
    and the other mark group thousands when every group after them has three
    digits.
    """
    t = unicodedata.normalize("NFC", text).strip()
    if not NUMBER.match(t):
        return None
    t = re.sub(SEP, "", t.rstrip("%")).replace("−", "-").lstrip("+")
    sign = "-" if t.startswith("-") else ""
    t = t.lstrip("-")
    decimal = "," if language in ("de", "hu") else "."
    other = "." if decimal == "," else ","
    if "," in t and "." in t:
        decimal = t[max(t.rfind(","), t.rfind("."))]
        other = "." if decimal == "," else ","
    elif other in t and decimal not in t:
        groups = t.split(other)
        if not all(len(g) == 3 for g in groups[1:]) or len(groups[0]) > 3:
            decimal, other = other, decimal
    t = t.replace(other, "")
    if t.count(decimal) > 1:
        return None
    head, _, tail = t.partition(decimal)
    head = head.lstrip("0") or "0"
    value = head + ("." + tail if tail else "")
    if not re.fullmatch(r"(0|[1-9][0-9]*)(\.[0-9]+)?", value):
        return None
    return sign + value if value.strip("0.") else value


def check_annotation(issued_page: dict, page: dict, unreadable: list[str]) -> None:
    """A return keeps the issued boxes; it only adds typed words and numbers."""
    issued = {r["id"]: r for r in issued_page["regions"]}
    seen = set()
    for region in page["regions"]:
        rid = region["id"]
        if rid not in issued or rid in seen:
            raise ValueError("unknown or duplicate snippet")
        seen.add(rid)
        if region["bbox_norm"] != issued[rid]["bbox_norm"] or region["kind"] != issued[rid]["kind"]:
            raise ValueError("snippet box changed")
        if not region["text"].strip():
            raise ValueError("empty snippet text; mark it unreadable instead")
    if len(set(unreadable)) != len(unreadable) or set(unreadable) & seen or set(unreadable) - set(issued):
        raise ValueError("unreadable list does not match snippets")
    if seen | set(unreadable) != set(issued):
        raise ValueError("every snippet needs words or an unreadable mark")
    boxes = {r["id"]: r for r in page["regions"]}
    for cell in page["cells"]:
        region = boxes.get(cell["table_id"])
        if region is None or cell["bbox_norm"] != region["bbox_norm"] or cell["text"] != region["text"]:
            raise ValueError("number cell must sit on its snippet")
        if cell["value_num"] != number_value(region["text"], page["language"]):
            raise ValueError("number cell value differs from the typed snippet")
    if page["reading_order"]:
        raise ValueError("snippet keys carry no reading order")


def check_metrics(metrics, pages: dict, items: dict) -> None:
    """``/2`` metrics: {item_id: {box_id: {metric, unit}}} for typed number boxes only."""
    if not isinstance(metrics, dict):
        raise ValueError("metrics must be an object")
    for item_id, boxes in metrics.items():
        if item_id not in items or item_id not in pages or not isinstance(boxes, dict):
            raise ValueError("metrics for an unknown item")
        numbers = {c["table_id"] for c in pages[item_id]["cells"]}
        for box_id, entry in boxes.items():
            if box_id not in numbers:
                raise ValueError("metric on a box that is not a typed number")
            if not isinstance(entry, dict) or set(entry) != {"metric", "unit"}:
                raise ValueError("metric entry needs metric and unit")
            metric, unit = entry["metric"], entry["unit"]
            if not isinstance(metric, str) or not metric.strip() or len(metric) >= MAX_METRIC:
                raise ValueError("metric must be a short non-empty string")
            if not isinstance(unit, str) or len(unit) >= MAX_METRIC:
                raise ValueError("unit must be a short string")


def unpack_snippet_export(issued: dict, exported: dict, *, existing=None) -> dict:
    """One download carries the label return, the PageGold pages and skipped boxes."""
    from .labels import intake

    check_issued(issued)
    keys = {"schema_version", "labels", "pages", "unreadable", "times_ms"}
    version = exported.get("schema_version")
    if version == EXPORT_2:
        keys = keys | {"metrics"}
    if set(exported) != keys or version not in (EXPORT, EXPORT_2):
        raise ValueError("snippet export envelope")
    items = {i["item_id"]: i for i in issued["items"]}
    if version == EXPORT_2:
        check_metrics(exported["metrics"], exported["pages"], items)
    for item_id, page in exported["pages"].items():
        if item_id not in items:
            raise ValueError("unknown item")
        check_annotation(items[item_id]["payload"]["data"], page, exported["unreadable"].get(item_id, []))
    if set(exported["unreadable"]) - set(exported["pages"]):
        raise ValueError("unreadable list for an unsaved page")
    result = intake(issued, exported["labels"], exported["pages"], existing=existing)
    result["sampler"] = SAMPLER
    if version == EXPORT_2:
        result["metrics"] = exported["metrics"]
    result["unreadable"] = (existing or {}).get("unreadable", {}) | exported["unreadable"]
    result["times_ms"] = (existing or {}).get("times_ms", {}) | exported["times_ms"]
    return result


# ---------------------------------------------------------------- scoring


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").split())


def _overlap(crop, box) -> float:
    if not box:
        return 0.0
    ix = max(0.0, min(crop[2], box[2]) - max(crop[0], box[0]))
    iy = max(0.0, min(crop[3], box[3]) - max(crop[1], box[1]))
    area = (crop[2] - crop[0]) * (crop[3] - crop[1])
    return ix * iy / area if area > 0 else 0.0


def _located(prediction: dict, crop, native: bool) -> list[dict]:
    blocks = [*prediction.get("regions", []), *prediction.get("cells", [])]
    return blocks if native else [b for b in blocks if _overlap(crop, b.get("bbox_norm")) >= 0.5]


def _count(n, d):
    return dict(numerator=n, denominator=d, value=n / d if d else None)


def score_snippets(gold: dict, prediction: dict, *, native: bool = False) -> dict:
    """Counts for one page; callers sum numerators and denominators.

    found: the typed snippet occurs exactly in reader text located over it
    (a reader block or cell covering at least half the snippet box).
    tokens: typed words recovered there. numbers: typed numbers recovered
    there. associations: a reader cell over a labelled number with the same
    value whose headers contain the typed row and column labels. Native
    controls have no geometry and use the whole page text.
    """
    language = gold.get("language", "en")
    found = tokens = token_total = numbers = number_total = 0
    accents_missing = accents_total = associated = association_total = 0
    for region in gold.get("regions", []):
        text = _norm(region["text"])
        near = _located(prediction, region["bbox_norm"], native)
        observed = _norm("\n".join(b.get("text", "") for b in near))
        found += text in observed
        g, p = Counter(text.split()), Counter(observed.split())
        tokens += sum((g & p).values())
        token_total += sum(g.values())
        accents = Counter(c for c in text if c in "őűáéíóöüúäß")
        accents_total += sum(accents.values())
        accents_missing += sum((accents - Counter(c for c in observed if c in accents)).values())
        value = number_value(text, language)
        if value is not None:
            number_total += 1
            seen = {number_value(m, language) for m in re.findall(r"[-−]?\d(?:[\d.,]|" + SEP + r"(?=\d{3}))*", observed)}
            numbers += value in seen
    for cell in gold.get("cells", []):
        if not (cell.get("row_header") or cell.get("col_header")):
            continue
        association_total += 1
        for p in _located(prediction, cell["bbox_norm"], native):
            if p.get("value_num") is None or p.get("value_num") != cell["value_num"]:
                continue
            rows = _norm(" | ".join(p.get("row_header") or [])).casefold()
            cols = _norm(" | ".join(p.get("col_header") or [])).casefold()
            if all(_norm(h).casefold() in rows for h in cell["row_header"]) and \
                    all(_norm(h).casefold() in cols for h in cell["col_header"]):
                associated += 1
                break
    return dict(
        snippets_found=_count(found, len(gold.get("regions", []))),
        snippet_tokens=_count(tokens, token_total),
        snippet_numbers=_count(numbers, number_total),
        numbers_missing=number_total - numbers,
        associations=_count(associated, association_total),
        diacritic_misses=_count(accents_missing, accents_total),
    )


def recommend(pairs: list[dict]) -> str:
    """Structural only if it loses at most one number per page against the text
    layer, finds more snippets in total and no fewer associations."""
    if not pairs:
        return "insufficient_support"
    total = lambda reader, key: sum(x[reader][key]["numerator"] for x in pairs)
    if (all(x["structural"]["numbers_missing"] <= x["text_layer"]["numbers_missing"] + 1 for x in pairs)
            and total("structural", "snippets_found") > total("text_layer", "snippets_found")
            and total("structural", "associations") >= total("text_layer", "associations")):
        return "structural"
    return "hybrid"

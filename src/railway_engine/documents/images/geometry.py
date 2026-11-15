"""Convert reader boxes once into the rotated, visible page's top-left space."""

import math


def _box(value):
    if len(value) != 4 or any(
        isinstance(v, bool) or not math.isfinite(v) for v in value
    ):
        raise ValueError("A box must contain four finite coordinates")
    x0, y0, x1, y1 = map(float, value)
    if x0 >= x1 or y0 >= y1:
        raise ValueError("A box must have positive area in ascending coordinates")
    return x0, y0, x1, y1


def page_size(cropbox, rotation=0):
    x0, y0, x1, y1 = _box(cropbox)
    if isinstance(rotation, bool) or rotation not in (0, 90, 180, 270):
        raise ValueError("Unsupported page rotation")
    width, height = x1 - x0, y1 - y0
    return (height, width) if rotation in (90, 270) else (width, height)


def convert_box(
    box, *, cropbox, rotation=0, page_no=1, origin="bottom_left", source_height=None
):
    """Return the canonical PDF Region (points and normalised coordinates).

    bottom_left: absolute, unrotated PDF coordinates. top_left: unrotated
    reader coordinates measured from a source canvas of source_height points.
    display_top_left: already relative to the rotated visible CropBox (no second
    rotation). Use the effective CropBox intersected with MediaBox, as PDFium
    get_bbox() reports. Boxes crossing its edge are clipped; invisible boxes fail.
    """
    width, height = page_size(cropbox, rotation)
    if isinstance(page_no, bool) or not isinstance(page_no, int) or page_no < 1:
        raise ValueError("page_no must be a positive physical page number")
    x0, y0, x1, y1 = _box(box)
    if origin == "display_top_left":
        result = [x0, y0, x1, y1]
    else:
        if origin == "top_left":
            if (
                source_height is None
                or not math.isfinite(source_height)
                or source_height <= 0
            ):
                raise ValueError("top_left requires a finite positive source_height")
            y0, y1 = source_height - y1, source_height - y0
        elif origin != "bottom_left":
            raise ValueError("Unknown coordinate origin")
        cx0, cy0, cx1, cy1 = _box(cropbox)
        w, h = cx1 - cx0, cy1 - cy0

        def transform(x, y):
            u, v = x - cx0, y - cy0
            if rotation == 0:
                return u, h - v
            if rotation == 90:
                return v, u
            if rotation == 180:
                return w - u, v
            return h - v, w - u

        points = [transform(x, y) for x in (x0, x1) for y in (y0, y1)]
        result = [
            min(p[0] for p in points),
            min(p[1] for p in points),
            max(p[0] for p in points),
            max(p[1] for p in points),
        ]
    result = [
        max(0.0, result[0]),
        max(0.0, result[1]),
        min(width, result[2]),
        min(height, result[3]),
    ]
    _box(result)
    return {
        "page_no": page_no,
        "bbox": result,
        "bbox_norm": [
            result[0] / width,
            result[1] / height,
            result[2] / width,
            result[3] / height,
        ],
        "coord": "top_left",
    }

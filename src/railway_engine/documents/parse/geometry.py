"""Reader-frame adapters; D performs all rotation, clipping and normalization."""

from railway_engine.documents.images.geometry import convert_box, page_size


class PageGeometry:
    def __init__(self, page):
        self.rotation = int(page.rotation)
        self.media = list(map(float, page.mediabox))
        crop = list(map(float, page.cropbox))
        self.crop = [
            max(self.media[0], crop[0]),
            max(self.media[1], crop[1]),
            min(self.media[2], crop[2]),
            min(self.media[3], crop[3]),
        ]
        self.width, self.height = page_size(self.crop, self.rotation)
        self.media_width, self.media_height = page_size(self.media, self.rotation)
        visible = convert_box(self.crop, cropbox=self.media, rotation=self.rotation)[
            "bbox"
        ]
        # A rotated MediaBox is pdfplumber's coordinate canvas. D takes its
        # visible sub-box in bottom-left form and does the top-left translation.
        self.plumber_crop = [
            visible[0],
            self.media_height - visible[3],
            visible[2],
            self.media_height - visible[1],
        ]

    def box(self, coords, origin):
        if origin == "PDFPLUMBER":
            value = convert_box(
                coords,
                cropbox=self.plumber_crop,
                origin="top_left",
                source_height=self.media_height,
            )
        elif origin == "TOPLEFT":
            value = convert_box(
                coords,
                cropbox=[0, 0, self.width, self.height],
                origin="display_top_left",
            )
        elif origin == "BOTTOMLEFT":
            l, t, r, b = coords
            value = convert_box(
                [l, b, r, t],
                cropbox=[0, 0, self.width, self.height],
                origin="bottom_left",
            )
        else:
            raise ValueError("unknown reader coordinate frame")
        return value["bbox"], value["bbox_norm"]


def page_geometry(page):
    return PageGeometry(page)

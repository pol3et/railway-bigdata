"""Deterministic PDFium page images, registered only through R's hash store."""

import io
import math
import re
import threading
from contextlib import closing
from importlib.metadata import version

import pypdfium2 as pdfium
from PIL import Image

from .geometry import page_size

# PDFium is not thread-safe, including calls on different documents. Jobs use
# processes; this lock also protects direct calls in a threaded application.
_PDFIUM_LOCK = threading.RLock()


class DisplayNotAllowed(PermissionError):
    code = "DISPLAY_NOT_ALLOWED"


def installed_renderer_config():
    return {
        "renderer": "pypdfium2",
        "version": f"{version('pypdfium2')}/pdfium-{pdfium.PDFIUM_INFO}/pillow-{version('Pillow')}/png-1",
        "thumb_dpi": 36,
        "view_dpi": 150,
        "background": "white",
    }


def _png(image):
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=False, compress_level=6)
    return out.getvalue()


def html_excerpt(quote_exact, publisher_url):
    """F19: HTML has no page screenshot, and always retains the original link."""
    if not isinstance(quote_exact, str) or not quote_exact.strip():
        raise ValueError("A cited passage is required")
    from urllib.parse import urlsplit

    url = urlsplit(publisher_url)
    if (
        url.scheme not in ("http", "https")
        or not url.hostname
        or url.username
        or url.password
    ):
        raise ValueError("A publisher HTTP(S) link is required")
    return {"quote_exact": quote_exact, "publisher_url": publisher_url, "images": []}


class PageImages:
    """Bound render_pages port; E alone copies the manifest into doc.page rows.

    Each image is an independent, immutable regenerable artifact. Interrupted
    rendering can leave registered reusable images but never a partial returned
    manifest. The job handler publishes the complete manifest under J's fence.
    """

    def __init__(self, storage, *, actor_context, run_id, max_pixels=40_000_000):
        self.storage = storage
        self.actor_context = actor_context
        self.run_id = run_id
        self.max_pixels = max_pixels

    def __call__(self, request):
        return self.render_pages(**request)

    def render_pages(self, artifact_sha, renderer_config):
        if renderer_config != installed_renderer_config():
            raise ValueError(
                "Renderer configuration differs from the installed reproducible renderer"
            )
        if not isinstance(artifact_sha, str) or not re.fullmatch(
            "[0-9a-f]{64}", artifact_sha
        ):
            raise ValueError("Invalid artifact hash")
        with self.storage.db.cursor() as cur:
            row = cur.execute(
                "SELECT source_id,media_type FROM raw.artifact WHERE sha256=%s",
                (artifact_sha,),
            ).fetchone()
            if row is None:
                from railway_engine.storage import ArtifactUnavailable

                raise ArtifactUnavailable("Unregistered source document")
            # Storage callers may use either psycopg tuple or dictionary rows.
            source_id, media_type = (
                (row["source_id"], row["media_type"]) if isinstance(row, dict) else row
            )
        if media_type != "application/pdf":
            raise ValueError(
                "Only PDF pages are rendered; HTML uses cited passages and links"
            )
        options = {
            "purpose": "parse",
            "evidence_id": None,
            "actor_context": self.actor_context,
        }
        manifest = {
            "artifact_sha": artifact_sha,
            "renderer_version": f"pypdfium2@{renderer_config['version']}",
            "pages": [],
        }
        with (
            closing(self.storage.open(artifact_sha, options)) as stream,
            _PDFIUM_LOCK,
            pdfium.PdfDocument(stream) as pdf,
        ):
            if not 1 <= len(pdf) <= 10000:
                raise ValueError("Unsupported PDF page count")
            pdf.init_forms()
            for n in range(len(pdf)):
                with closing(pdf[n]) as page:
                    rotation = page.get_rotation()
                    width, height = page_size(page.get_bbox(), rotation)
                    if any(
                        abs(x - y) > 0.01
                        for x, y in zip((width, height), page.get_size())
                    ):
                        raise ValueError(
                            "PDFium page geometry differs from effective CropBox"
                        )
                    item = {
                        "page_no": n + 1,
                        "width_pt": width,
                        "height_pt": height,
                        "rotation": rotation,
                    }
                    for size, dpi in [("thumb", 36), ("view", 150)]:
                        if (
                            math.ceil(width * dpi / 72) * math.ceil(height * dpi / 72)
                            > self.max_pixels
                        ):
                            raise ValueError(
                                "Page exceeds the configured rendering pixel budget"
                            )
                        with closing(
                            page.render(
                                scale=dpi / 72,
                                fill_color=(255, 255, 255, 255),
                                draw_annots=True,
                            )
                        ) as bitmap:
                            image = bitmap.to_pil().convert("RGB")
                            try:
                                if any(
                                    abs(px - pt * dpi / 72) > 1
                                    for px, pt in zip(image.size, (width, height))
                                ):
                                    raise ValueError(
                                        "Rendered dimensions exceed one-pixel tolerance"
                                    )
                                stored = self.storage.put(
                                    io.BytesIO(_png(image)),
                                    {
                                        "source_id": str(source_id),
                                        "artifact_class": "page_image",
                                        "durability": "regenerable",
                                        "retention_class": "regenerable",
                                        "source_artifact_sha": artifact_sha,
                                        "run_id": str(self.run_id),
                                        "media_type": "image/png",
                                    },
                                )
                                item["image_sha_" + size] = stored["sha256"]
                            finally:
                                image.close()
                    manifest["pages"].append(item)
        return manifest

    def page_image(
        self,
        manifest,
        page_no,
        size,
        *,
        display,
        retention,
        regions=(),
        evidence_id=None,
    ):
        """Return allowed PNG bytes. EV supplies trusted policy and resolved regions.

        This is a service primitive, not an HTTP authorization boundary. Never
        accept display/regions or an unverified manifest directly from a client.
        Masked responses are transient bytes, never unregistered stored files.
        """
        if display not in ("full", "excerpt", "link_only") or retention not in (
            "original_bytes",
            "transcription",
            "excerpt_only",
            "metadata_only",
        ):
            raise DisplayNotAllowed("Unknown display or retention policy")
        if display == "link_only" or retention in ("excerpt_only", "metadata_only"):
            raise DisplayNotAllowed("Page display is not allowed")
        if size not in ("thumb", "view"):
            raise ValueError("Image size must be thumb or view")
        if isinstance(page_no, bool) or not isinstance(page_no, int) or page_no < 1:
            raise ValueError("Invalid page number")
        page = next((p for p in manifest["pages"] if p["page_no"] == page_no), None)
        if page is None:
            raise ValueError("Page is absent from the image manifest")
        if display == "excerpt" and (size != "view" or not regions):
            raise DisplayNotAllowed(
                "Excerpt display requires cited regions and view size"
            )
        with closing(
            self.storage.open(
                page["image_sha_" + size],
                {
                    "purpose": "view",
                    "evidence_id": evidence_id,
                    "actor_context": self.actor_context,
                },
            )
        ) as stream:
            if display == "full":
                return stream.read()
            with Image.open(stream) as original:
                original.load()
                image = original.convert("RGB")
        masked = Image.new("RGB", image.size, (224, 224, 224))
        try:
            for region in regions:
                if (
                    region.get("page_no") != page_no
                    or region.get("coord") != "top_left"
                ):
                    raise DisplayNotAllowed(
                        "Cited regions must belong to the displayed page"
                    )
                from .geometry import convert_box

                try:
                    validated = convert_box(
                        region["bbox"],
                        cropbox=[0, 0, page["width_pt"], page["height_pt"]],
                        page_no=page_no,
                        origin="display_top_left",
                    )
                    if len(region["bbox_norm"]) != 4 or any(
                        not math.isfinite(a) or abs(a - b) > 1e-6
                        for a, b in zip(region["bbox_norm"], validated["bbox_norm"])
                    ):
                        raise ValueError("Inconsistent normalized box")
                except (KeyError, TypeError, ValueError) as exc:
                    raise DisplayNotAllowed("Invalid cited region") from exc
                x0, y0, x1, y1 = validated["bbox"]
                w, h = page["width_pt"], page["height_pt"]
                rect = (
                    max(0, math.floor((x0 - 8) / w * image.width)),
                    max(0, math.floor((y0 - 8) / h * image.height)),
                    min(image.width, math.ceil((x1 + 8) / w * image.width)),
                    min(image.height, math.ceil((y1 + 8) / h * image.height)),
                )
                masked.paste(image.crop(rect), rect)
            return _png(masked)
        finally:
            masked.close()
            image.close()

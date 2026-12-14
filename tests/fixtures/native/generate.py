"""Explicit fixture authoring only; tests never regenerate these originals."""

import csv
from datetime import datetime, timezone
import hashlib
from html import escape
from io import BytesIO, StringIO
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED, ZIP_STORED

ROOT = Path(__file__).resolve().parent
QUOTE = "Die Bahn soll 2028 öffnen; a vasút fejlődik."
NS = (
    'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
    'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
    'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
    'xmlns:presentation="urn:oasis:names:tc:opendocument:xmlns:presentation:1.0" '
    'xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0"'
)


def package(members):
    out = BytesIO()
    with ZipFile(out, "w") as archive:
        for name, data in members:
            info = ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_STORED if name == "mimetype" else ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            archive.writestr(info, data.encode() if isinstance(data, str) else data)
    return out.getvalue()


def stable_zip(data):
    with ZipFile(BytesIO(data)) as archive:
        return package([(name, archive.read(name)) for name in sorted(archive.namelist())])


def odf(kind, body):
    media = "application/vnd.oasis.opendocument." + kind
    content = f'<?xml version="1.0" encoding="UTF-8"?><office:document-content {NS} office:version="1.3"><office:automatic-styles/><office:body>{body}</office:body></office:document-content>'
    manifest = f'<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.3"><manifest:file-entry manifest:full-path="/" manifest:media-type="{media}"/><manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/><manifest:file-entry manifest:full-path="styles.xml" manifest:media-type="text/xml"/></manifest:manifest>'
    styles = f'<office:document-styles {NS} office:version="1.3"><office:styles/><office:automatic-styles/><office:master-styles/></office:document-styles>'
    return package([("mimetype", media), ("META-INF/manifest.xml", manifest),
                    ("content.xml", content), ("styles.xml", styles)])


def main():
    from docx import Document
    from openpyxl import Workbook
    from pptx import Presentation
    from pptx.util import Inches

    samples = {}
    document = Document()
    document.core_properties.created = document.core_properties.modified = datetime(2026, 1, 1, tzinfo=timezone.utc)
    document.add_heading("Rail plan", 1)
    paragraph = document.add_paragraph("Die Bahn soll ")
    paragraph.add_run("2028").bold = True
    paragraph.add_run(" öffnen; a vasút fejlődik.")
    document.add_paragraph(QUOTE)  # Same text, different original paragraph.
    table = document.add_table(rows=2, cols=2)
    for row, values in zip(table.rows, [("Év", "Összeg EUR"), ("2025", "1 234,50")]):
        for cell, value in zip(row.cells, values):
            cell.text = value
    stream = BytesIO()
    document.save(stream)
    samples["docx"] = ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", stable_zip(stream.getvalue()))

    workbook = Workbook()
    workbook.properties.created = workbook.properties.modified = datetime(2026, 1, 1)
    sheet = workbook.active
    sheet.title = "Vasút"
    for row in [("Év", "Összeg EUR"), (2025, "1 234,50"), ("Formula", "=1+2"), (QUOTE, "")]:
        sheet.append(row)
    stream = BytesIO()
    workbook.save(stream)
    samples["xlsx"] = ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", stable_zip(stream.getvalue()))

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    slide.shapes.title.text = "Rail plan"
    slide.placeholders[1].text = QUOTE
    table = slide.shapes.add_table(2, 2, Inches(1), Inches(3), Inches(6), Inches(1)).table
    for r, values in enumerate([("Év", "Összeg EUR"), ("2025", "1 234,50")]):
        for c, value in enumerate(values):
            table.cell(r, c).text = value
    stream = BytesIO()
    presentation.save(stream)
    samples["pptx"] = ("application/vnd.openxmlformats-officedocument.presentationml.presentation", stable_zip(stream.getvalue()))

    q = escape(QUOTE)
    samples["odt"] = ("application/vnd.oasis.opendocument.text", odf("text", f'<office:text><text:h text:outline-level="1">Rail plan</text:h><text:p>{q}</text:p></office:text>'))
    samples["ods"] = ("application/vnd.oasis.opendocument.spreadsheet", odf("spreadsheet", f'<office:spreadsheet><table:table table:name="Vasút"><table:table-row><table:table-cell office:value-type="string"><text:p>Év</text:p></table:table-cell><table:table-cell office:value-type="string"><text:p>Összeg EUR</text:p></table:table-cell></table:table-row><table:table-row><table:table-cell office:value-type="float" office:value="2025"><text:p>2025</text:p></table:table-cell><table:table-cell office:value-type="float" office:value="1234.50"><text:p>1 234,50</text:p></table:table-cell></table:table-row><table:table-row><table:table-cell office:value-type="string"><text:p>{q}</text:p></table:table-cell></table:table-row></table:table></office:spreadsheet>'))
    samples["odp"] = ("application/vnd.oasis.opendocument.presentation", odf("presentation", f'<office:presentation><draw:page draw:name="Slide 1"><draw:frame svg:x="1cm" svg:y="1cm" svg:width="20cm" svg:height="5cm"><draw:text-box><text:p>{q}</text:p></draw:text-box></draw:frame></draw:page></office:presentation>'))
    samples["html"] = ("text/html", f'<!doctype html><html lang="de"><head><meta charset="utf-8"><title>Rail plan</title></head><body><nav>Hidden navigation 999</nav><article><h1>Rail plan</h1><p>{q}</p><script>throw "SOURCE DATA ONLY";</script></article></body></html>'.encode())
    samples["xhtml"] = ("application/xhtml+xml", f'<?xml version="1.0" encoding="UTF-8"?><html xmlns="http://www.w3.org/1999/xhtml" lang="de"><head><title>Rail plan</title></head><body><h1>Rail plan</h1><p>{q}</p></body></html>'.encode())
    samples["md"] = ("text/markdown", ("# Rail plan\n\n" + QUOTE + "\n\n| Év | Összeg EUR |\n| --- | --- |\n| 2025 | 1 234,50 |\n").encode())
    stream = StringIO(newline="")
    writer = csv.writer(stream, delimiter=";")
    writer.writerows([("Text", "Év"), (QUOTE, "2025")])
    samples["csv"] = ("text/csv", stream.getvalue().encode("utf-8-sig"))
    chapter = lambda title, text: f'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>{title}</title></head><body><h1>{title}</h1><p>{escape(text)}</p></body></html>'
    opf = '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book-id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="book-id">synthetic-native-1</dc:identifier><dc:title>Rail plan</dc:title><dc:language>de</dc:language><meta property="dcterms:modified">2026-01-01T00:00:00Z</meta></metadata><manifest><item id="first" href="chapter1.xhtml" media-type="application/xhtml+xml"/><item id="second" href="chapter2.xhtml" media-type="application/xhtml+xml"/><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/></manifest><spine><itemref idref="second"/><itemref idref="first"/></spine></package>'
    samples["epub"] = ("application/epub+zip", package([
        ("mimetype", "application/epub+zip"),
        ("META-INF/container.xml", '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0"><rootfiles><rootfile full-path="OEBPS/book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'),
        ("OEBPS/book.opf", opf), ("OEBPS/chapter1.xhtml", chapter("Chapter one", "Second in spine.")),
        ("OEBPS/chapter2.xhtml", chapter("Chapter two", QUOTE)),
        ("OEBPS/nav.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>Contents</title></head><body><nav epub:type="toc"><ol><li><a href="chapter2.xhtml">Chapter two</a></li><li><a href="chapter1.xhtml">Chapter one</a></li></ol></nav></body></html>'),
    ]))
    records = []
    for extension, (media, data) in samples.items():
        path = ROOT / ("synthetic." + extension)
        path.write_bytes(data)
        records.append({"path": path.name, "format": extension, "media_type": media,
                        "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data),
                        "expected_quote": QUOTE, "expected_pages": []})
    (ROOT / "manifest.json").write_text(json.dumps({"purpose": "Independently authored synthetic native-format conformance; not human golden labels", "fixtures": records}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Authored {len(records)} retained fixtures ({sum(r['bytes'] for r in records)} bytes)")


if __name__ == "__main__":
    main()

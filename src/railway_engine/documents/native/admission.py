"""Bounded, source-neutral MIME/signature/package admission. No fetch or conversion."""

import csv
from dataclasses import dataclass
from io import BytesIO, StringIO
import posixpath
import re
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile, ZipFile, ZIP_STORED

from lxml import etree

MAX_BYTES = 32 * 1024 * 1024
MAX_UNPACKED = 64 * 1024 * 1024
MAX_MEMBER = 16 * 1024 * 1024
MAX_ENTRIES = 2048
MAX_XML_NODES = 200_000
OPC = "http://schemas.openxmlformats.org/package/2006/content-types"
OFFICE = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
ODF_MANIFEST = "urn:oasis:names:tc:opendocument:xmlns:manifest:1.0"
OPF = "http://www.idpf.org/2007/opf"


class NativeInputError(ValueError):
    """Sanitized reason only; never interpolate source text or an XML exception."""


@dataclass(frozen=True)
class Format:
    name: str
    media_type: str
    docling_format: str
    option_class: str
    packaging: str
    main_part: str | None = None
    main_content_type: str | None = None
    paginated: bool = False


FORMATS = (
    Format("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "DOCX", "WordFormatOption", "opc", "word/document.xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"),
    Format("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "XLSX", "ExcelFormatOption", "opc", "xl/workbook.xml", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"),
    Format("pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation", "PPTX", "PowerpointFormatOption", "opc", "ppt/presentation.xml", "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"),
    Format("odt", "application/vnd.oasis.opendocument.text", "ODT", "OdtFormatOption", "odf"),
    Format("ods", "application/vnd.oasis.opendocument.spreadsheet", "ODS", "OdsFormatOption", "odf"),
    Format("odp", "application/vnd.oasis.opendocument.presentation", "ODP", "OdpFormatOption", "odf"),
    Format("html", "text/html", "HTML", "HTMLFormatOption", "html"),
    Format("xhtml", "application/xhtml+xml", "HTML", "HTMLFormatOption", "xml"),
    Format("md", "text/markdown", "MD", "MarkdownFormatOption", "text"),
    Format("csv", "text/csv", "CSV", "CsvFormatOption", "csv"),
    Format("epub", "application/epub+zip", "EPUB", "EpubFormatOption", "epub"),
)
BY_MIME = {spec.media_type: spec for spec in FORMATS}
BY_MIME.update({"text/x-markdown": BY_MIME["text/markdown"], "application/csv": BY_MIME["text/csv"]})


def safe_xml(data):
    try:
        tree = etree.fromstring(data, parser=etree.XMLParser(
            resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False,
        ))
        if tree.getroottree().docinfo.doctype:
            raise NativeInputError("native_xml_dtd_forbidden")
        if sum(1 for _ in tree.iter()) > MAX_XML_NODES:
            raise NativeInputError("native_xml_node_limit")
        return tree
    except etree.XMLSyntaxError:
        raise NativeInputError("native_xml_invalid") from None


def safe_member(name):
    if (not name or "\\" in name or ":" in name or name.startswith("/")
            or "\x00" in name or any(part in ("", ".", "..") for part in name.rstrip("/").split("/"))):
        raise NativeInputError("native_package_path")
    return name


def package_members(data):
    """Bound decompression before handing bytes to a third-party native backend."""
    if not data.startswith(b"PK\x03\x04"):
        raise NativeInputError("native_package_signature")
    try:
        with ZipFile(BytesIO(data)) as archive:
            infos = archive.infolist()
            if not infos or len(infos) > MAX_ENTRIES:
                raise NativeInputError("native_package_entry_limit")
            if len({info.filename for info in infos}) != len(infos):
                raise NativeInputError("native_package_duplicate_member")
            if sum(info.file_size for info in infos) > MAX_UNPACKED:
                raise NativeInputError("native_package_expansion_limit")
            result, total, nodes = {}, 0, 0
            for info in infos:
                safe_member(info.filename)
                if info.orig_filename != info.filename:
                    raise NativeInputError("native_package_path")
                if info.filename.lower().endswith("vbaproject.bin"):
                    raise NativeInputError("native_package_macros")
                if info.flag_bits & 1:
                    raise NativeInputError("native_package_encrypted")
                if info.file_size > MAX_MEMBER or info.file_size > max(1, info.compress_size) * 200:
                    raise NativeInputError("native_package_expansion_limit")
                with archive.open(info) as stream:
                    value = stream.read(MAX_MEMBER + 1)
                total += len(value)
                if len(value) > MAX_MEMBER or total > MAX_UNPACKED:
                    raise NativeInputError("native_package_expansion_limit")
                result[info.filename] = value
                if info.filename.lower().endswith((".xml", ".rels", ".opf", ".xhtml", ".svg")):
                    tree = safe_xml(value)
                    nodes += sum(1 for _ in tree.iter())
                    if nodes > MAX_XML_NODES:
                        raise NativeInputError("native_xml_node_limit")
            return result
    except (BadZipFile, OSError, RuntimeError, NotImplementedError):
        raise NativeInputError("native_package_invalid") from None


def relative_member(part, href):
    uri = urlsplit(href)
    if uri.scheme or uri.netloc or uri.query:
        raise NativeInputError("native_package_external_reference")
    try:
        path = unquote(uri.path, errors="strict")
    except UnicodeError:
        raise NativeInputError("native_package_path") from None
    if path.startswith("/") or "\\" in path or ":" in path:
        raise NativeInputError("native_package_path")
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(part), path))
    return safe_member(resolved)


def _stored_mimetype(data, expected):
    with ZipFile(BytesIO(data)) as archive:
        first = archive.infolist()[0]
        if (first.filename != "mimetype" or first.compress_type != ZIP_STORED
                or archive.read(first) != expected.encode("ascii")):
            raise NativeInputError("native_package_mimetype")


def _opc(spec, members):
    if not {"[Content_Types].xml", "_rels/.rels", spec.main_part} <= set(members):
        raise NativeInputError("native_package_main_part")
    types = safe_xml(members["[Content_Types].xml"])
    if types.tag != f"{{{OPC}}}Types":
        raise NativeInputError("native_package_content_types")
    overrides = types.findall(f"{{{OPC}}}Override")
    matches = [entry for entry in overrides if entry.get("PartName") == "/" + spec.main_part]
    if len(matches) != 1 or matches[0].get("ContentType") != spec.main_content_type:
        raise NativeInputError("native_package_format_mismatch")
    root_tags = {
        "docx": "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}document",
        "xlsx": "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}workbook",
        "pptx": "{http://schemas.openxmlformats.org/presentationml/2006/main}presentation",
    }
    if safe_xml(members[spec.main_part]).tag != root_tags[spec.name]:
        raise NativeInputError("native_package_main_type")
    if any("macroenabled" in value.lower() or "vbaproject" in value.lower()
           for entry in types for value in entry.attrib.values()):
        raise NativeInputError("native_package_macros")
    relationships = safe_xml(members["_rels/.rels"])
    if relationships.tag != "{http://schemas.openxmlformats.org/package/2006/relationships}Relationships":
        raise NativeInputError("native_package_relationships")
    roots = [entry for entry in relationships
             if entry.get("Type", "").endswith("/officeDocument")]
    if (len(roots) != 1 or roots[0].get("TargetMode") == "External"
            or roots[0].get("Target", "").lstrip("/") != spec.main_part):
        raise NativeInputError("native_package_main_relationship")


def _odf(spec, data, members):
    _stored_mimetype(data, spec.media_type)
    if not {"META-INF/manifest.xml", "content.xml"} <= set(members):
        raise NativeInputError("native_package_odf_manifest")
    manifest = safe_xml(members["META-INF/manifest.xml"])
    if manifest.tag != f"{{{ODF_MANIFEST}}}manifest":
        raise NativeInputError("native_package_odf_manifest")
    root_entries = [entry for entry in manifest
                    if entry.get(f"{{{ODF_MANIFEST}}}full-path") == "/"]
    if (len(root_entries) != 1
            or root_entries[0].get(f"{{{ODF_MANIFEST}}}media-type") != spec.media_type):
        raise NativeInputError("native_package_format_mismatch")
    if list(manifest.iter(f"{{{ODF_MANIFEST}}}encryption-data")):
        raise NativeInputError("native_package_encrypted")
    kind = {"odt": "text", "ods": "spreadsheet", "odp": "presentation"}[spec.name]
    content = safe_xml(members["content.xml"])
    if content.tag != f"{{{OFFICE}}}document-content" or len(content.findall(f"{{{OFFICE}}}body/{{{OFFICE}}}{kind}")) != 1:
        raise NativeInputError("native_package_odf_body")
    if any(name.startswith(("Basic/", "Scripts/")) for name in members):
        raise NativeInputError("native_package_macros")


def epub_spine(members):
    try:
        container = safe_xml(members["META-INF/container.xml"])
        if container.tag != "{urn:oasis:names:tc:opendocument:xmlns:container}container":
            raise NativeInputError("native_epub_container")
        roots = container.findall(".//{urn:oasis:names:tc:opendocument:xmlns:container}rootfile")
        if len(roots) != 1:
            raise NativeInputError("native_epub_rootfile")
        part = safe_member(roots[0].get("full-path", ""))
        opf = safe_xml(members[part])
        if opf.tag != f"{{{OPF}}}package":
            raise NativeInputError("native_epub_package")
        entries = opf.findall(f"{{{OPF}}}manifest/{{{OPF}}}item")
        items = {entry.get("id"): entry for entry in entries}
        if None in items or len(items) != len(entries):
            raise NativeInputError("native_epub_manifest")
        spine = []
        for itemref in opf.findall(f"{{{OPF}}}spine/{{{OPF}}}itemref"):
            item = items[itemref.get("idref")]
            if item.get("media-type") != "application/xhtml+xml":
                raise NativeInputError("native_epub_spine_type")
            member = relative_member(part, item.get("href", ""))
            if member not in members or safe_xml(members[member]).tag != "{http://www.w3.org/1999/xhtml}html":
                raise NativeInputError("native_epub_spine_member")
            spine.append(member)
        if not spine:
            raise NativeInputError("native_epub_empty_spine")
        return spine
    except KeyError:
        raise NativeInputError("native_epub_missing_part") from None


def text_bytes(data):
    if data.startswith((b"%PDF", b"PK\x03\x04", b"\xd0\xcf\x11\xe0")) or b"\x00" in data:
        raise NativeInputError("native_text_signature")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeError:
        raise NativeInputError("native_text_encoding") from None
    if not text.strip():
        raise NativeInputError("native_text_empty")
    return text


def csv_rows(text):
    try:
        try:
            dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
            delimiter = dialect.delimiter
        except csv.Error:
            delimiter = ","
        rows, cells, width = [], 0, None
        for row in csv.reader(StringIO(text, newline=""), delimiter=delimiter, strict=True):
            if not row:
                continue
            width = len(row) if width is None else width
            cells += len(row)
            if len(row) != width or cells > 50_000:
                raise NativeInputError("native_csv_grid")
            rows.append(row)
        if not rows:
            raise NativeInputError("native_csv_empty")
        return rows, delimiter
    except csv.Error:
        raise NativeInputError("native_csv_invalid") from None


def admit(data, media_type):
    if not isinstance(data, bytes) or not data or len(data) > MAX_BYTES:
        raise NativeInputError("native_input_size")
    spec = BY_MIME.get(media_type.split(";", 1)[0].strip().lower())
    if spec is None:
        raise NativeInputError("native_media_unsupported")
    if spec.packaging in {"opc", "odf", "epub"}:
        members = package_members(data)
        if spec.packaging == "opc":
            _opc(spec, members)
        elif spec.packaging == "odf":
            _odf(spec, data, members)
        else:
            _stored_mimetype(data, spec.media_type)
            epub_spine(members)
    elif spec.packaging == "xml":
        if safe_xml(data).tag != "{http://www.w3.org/1999/xhtml}html":
            raise NativeInputError("native_xhtml_root")
    else:
        text = text_bytes(data)
        if spec.packaging == "html" and not re.match(r"\s*(?:<!doctype\s+html\b|<html\b)", text, re.I):
            raise NativeInputError("native_html_signature")
        if spec.packaging == "csv":
            csv_rows(text)
    return spec

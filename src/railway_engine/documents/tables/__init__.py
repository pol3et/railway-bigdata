"""Q's frozen normalization and scan ports, with explicit dependency binding."""

from .normalize import TableNormalizer, normalize_tables, verdict_eligible
from .scan import ScanReader, bind_scan_reader, read_scan_page

__all__ = [
    "ScanReader",
    "TableNormalizer",
    "bind_scan_reader",
    "normalize_tables",
    "read_scan_page",
    "verdict_eligible",
]

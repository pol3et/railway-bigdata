"""Rebuild table-labelling.html from the issued snippet bundle (no new issuance, no database).

Run from the repository root with a Python that has numpy, Pillow and jsonschema:
    python tasks/andrey/A1-table-labelling/build_page.py
The page images stay on the T9 drive; the built page carries them as data URIs.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from railway_engine.evaluation.documents._snippet_page import build_snippet_page  # noqa: E402

ASSIGNMENT_DIR = Path.home() / "t9/<user>/data/RAILWAY/b-label-fast/assignment"
BUNDLE_SHA256 = "e82cdb0b2fd101fc8e44d9c69be1dc4a7f7323a7ffdb21c39abdb4dea6997155"
MAX_BYTES = 5 * 1024 * 1024
OUT = HERE / "table-labelling.html"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    if not (Path.home() / "t9/README.md").is_file():
        raise SystemExit("T9 drive is not mounted")
    assignment, selection = ASSIGNMENT_DIR / "assignment.json", ASSIGNMENT_DIR / "selection.json"
    briefings = HERE / "page-briefings.json"
    issued = json.loads(assignment.read_text())
    if issued["bundle_sha256"] != BUNDLE_SHA256:
        raise SystemExit("issued bundle changed")
    build_snippet_page(issued, json.loads(selection.read_text()), OUT,
                       briefings=json.loads(briefings.read_text()), max_bytes=MAX_BYTES)
    lines = [
        f"assignment.json  sha256 {sha(assignment)}",
        f"selection.json   sha256 {sha(selection)}",
        f"page-briefings.json sha256 {sha(briefings)}",
        f"bundle_sha256    {BUNDLE_SHA256}",
        "command          python tasks/andrey/A1-table-labelling/build_page.py   (needs numpy, Pillow, jsonschema; T9 mounted)",
        f"output           table-labelling.html  sha256 {sha(OUT)}  size {OUT.stat().st_size} bytes",
        "images           JPEG display copies (quality 80) only when the page would exceed 5 MB",
    ]
    (HERE / "BUILD.txt").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()

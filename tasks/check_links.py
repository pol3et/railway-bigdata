#!/usr/bin/env python3
"""Check that every relative link in tasks/**/*.md points to a file or folder.

Missing targets inside the material folders (built by other steps) are reported
as "material not built yet" and do not fail the check. Any other missing target
is "broken" and makes the script exit with code 1.
"""
import os
import re
import sys
from urllib.parse import unquote

TASKS_DIR = os.path.dirname(os.path.abspath(__file__))

MATERIAL_FOLDERS = [
    "andrey/A1-table-labelling",
    "andrey/A2-golden-round-2",
    "andrey/A3-koralm-passage",
    "andrey/A5-judge-check",
    "team/testing-kit",
    "team/defense-kit",
]

LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
FENCE_RE = re.compile(r"^\s*```")


LATER_FILES = ["../QUICKSTART.md"]  # written later by Nikita (item I2)


def is_material(path):
    rel = os.path.relpath(path, TASKS_DIR).replace(os.sep, "/")
    if rel in LATER_FILES:
        return True
    for folder in MATERIAL_FOLDERS:
        if rel == folder or rel.startswith(folder + "/"):
            return True
    return False


def iter_links(md_path):
    in_fence = False
    with open(md_path, encoding="utf-8") as handle:
        for number, line in enumerate(handle, 1):
            if FENCE_RE.match(line):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            for match in LINK_RE.finditer(line):
                yield number, match.group(1)


def main():
    pending = []
    broken = []
    checked = 0
    for root, _dirs, files in os.walk(TASKS_DIR):
        for name in sorted(files):
            if not name.endswith(".md"):
                continue
            md_path = os.path.join(root, name)
            for number, target in iter_links(md_path):
                if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target) or target.startswith("#"):
                    continue
                checked += 1
                clean = unquote(target.split("#", 1)[0].split("?", 1)[0])
                if not clean:
                    continue
                resolved = os.path.normpath(os.path.join(root, clean))
                if os.path.exists(resolved):
                    continue
                where = "%s:%d" % (os.path.relpath(md_path, TASKS_DIR), number)
                entry = (where, target)
                if is_material(resolved):
                    pending.append(entry)
                else:
                    broken.append(entry)

    print("Links checked: %d" % checked)
    print("\nMaterial not built yet (%d):" % len(pending))
    for where, target in sorted(pending):
        print("  %s -> %s" % (where, target))
    print("\nBroken (%d):" % len(broken))
    for where, target in sorted(broken):
        print("  %s -> %s" % (where, target))
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())

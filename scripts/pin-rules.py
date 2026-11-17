"""Pin new rule versions without replacing a published version's digest."""
import json
from pathlib import Path

from railway_engine.rules.registry import ROOT, load_registry


def main(root=ROOT):
    root = Path(root)
    path = root / 'config/rules/versions.json'
    pins = json.loads(path.read_text()) if path.exists() else {}
    for ident, pack in load_registry(root, check_versions=False).packs.items():
        versions = pins.setdefault(ident, {})
        if pack.version in versions and versions[pack.version] != pack.digest:
            raise ValueError('Bump the changed rule version before pinning: ' + ident)
        versions[pack.version] = pack.digest
    path.write_text(json.dumps(pins, indent=2, sort_keys=True) + '\n')


if __name__ == '__main__':
    main()

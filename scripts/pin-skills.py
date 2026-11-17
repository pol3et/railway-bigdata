"""Pin new skill versions; refuse to replace the digest of a published version."""
import json
from railway_engine.skills.registry import ROOT, load_registry


def main():
    path = ROOT / 'config/skills/versions.json'
    pins = json.loads(path.read_text()) if path.exists() else {}
    for ident, skill in load_registry(check_versions=False).skills.items():
        versions = pins.setdefault(ident, {})
        if skill.version in versions and versions[skill.version] != skill.digest:
            raise ValueError('Bump the changed skill version before pinning: ' + ident)
        versions[skill.version] = skill.digest
    path.write_text(json.dumps(pins, indent=2, sort_keys=True) + '\n')


if __name__ == '__main__': main()

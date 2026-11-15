"""Export canonical named SQL blocks for pgweb's native Local Queries menu."""
import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def export(check=False):
    queries = {}
    name = None
    lines = []
    for line in (ROOT / 'saved-queries.sql').read_text().splitlines():
        if line.startswith('-- name: '):
            if name is not None:
                queries[name] = '\n'.join(lines).strip() + '\n'
            name = line.removeprefix('-- name: ')
            if not re.fullmatch(r'[0-9]{2}-[a-z][a-z-]*', name) or name in queries:
                raise ValueError(f'Invalid or duplicate query name: {name!r}')
            lines = []
        elif name is not None:
            lines.append(line)
    if name is not None:
        queries[name] = '\n'.join(lines).strip() + '\n'
    if not queries or any(not text.strip() for text in queries.values()):
        raise ValueError('Expected nonempty named queries')
    target = ROOT / 'queries'
    expected = {target / (name + '.sql'): text for name, text in queries.items()}
    stale = set(target.glob('*.sql')) - expected.keys()
    changed = [path for path, text in expected.items() if not path.is_file() or path.read_text() != text]
    if check:
        if stale or changed:
            raise ValueError('Query exports differ; run infra/admin/export_queries.py')
    else:
        target.mkdir(exist_ok=True)
        for path in stale:
            path.unlink()
        for path in changed:
            path.write_text(expected[path])
    print(f'{len(queries)} pgweb query exports {"checked" if check else "written"}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    export(check=args.check)

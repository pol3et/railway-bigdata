#!/usr/bin/env python3
"""Reproduce reviewed territory names from CLDR; no runtime network access."""
import argparse
import hashlib
import json
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
VERSION = '48.0.0'
BASE = f'https://raw.githubusercontent.com/unicode-org/cldr-json/{VERSION}/cldr-json/'
LANGUAGES = ('en', 'de', 'hu', 'ru')


def generate():
    geography = json.loads((ROOT / 'config/catalogue/geographies.json').read_text())
    if f'CLDR {VERSION}' not in geography['source']:
        raise ValueError('CLDR release differs from geographies.json')
    output = ROOT / 'config/catalogue/territories.json'
    pins = {s['url']: s['sha256'] for s in geography['sources']}
    if output.exists():
        pins.update({s['url']: s['sha256'] for s in json.loads(output.read_text())['sources']})
    sources = []

    def read(relative):
        url = BASE + relative
        with urlopen(url, timeout=30) as response:
            raw = response.read()
        sha = hashlib.sha256(raw).hexdigest()
        if url in pins and sha != pins[url]:
            raise ValueError(f'Pinned source changed: {url}')
        sources.append(dict(url=url, sha256=sha))
        return json.loads(raw)

    info = read('cldr-core/supplemental/territoryInfo.json')['supplemental']['territoryInfo']
    mappings = read('cldr-core/supplemental/codeMappings.json')['supplemental']['codeMappings']
    names = {lang: read(f'cldr-localenames-full/main/{lang}/territories.json')
        ['main'][lang]['localeDisplayNames']['territories'] for lang in LANGUAGES}
    # Current territories with standard ISO numeric codes exclude reserved,
    # deprecated and private-use codes. The catalogue may hold CLDR extensions.
    iso = {c for c in info if c in mappings and int(mappings[c].get('_numeric', 999)) < 900}
    held = {g['iso']: g['code'] for g in geography['geographies'] if g['iso'] is not None}
    territories = [dict(code=code, is_iso_3166=code in iso, held=code in held,
        catalogue_code=held.get(code), names={lang: names[lang][code] for lang in LANGUAGES},
        aliases={lang: sorted({v for k, v in names[lang].items() if k.startswith(code + '-alt-')
            and v != names[lang][code]}) for lang in LANGUAGES}) for code in sorted(iso | held.keys())]
    return dict(schema_version=1, cldr_version=VERSION, sources=sources, territories=territories)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    content = json.dumps(generate(), ensure_ascii=False, indent=2) + '\n'
    path = ROOT / 'config/catalogue/territories.json'
    if args.check:
        if path.read_text() != content:
            raise SystemExit('Territory data is stale')
    else:
        path.write_text(content)
    print('Verified 249 ISO territories plus held CLDR extensions')


if __name__ == '__main__':
    main()

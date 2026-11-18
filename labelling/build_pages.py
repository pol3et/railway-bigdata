"""Compile lane C review bundles into portable, offline HTML pages."""
from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path
from uuid import UUID
from .portable import script_json as _script_json

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parent
CONTRACTS = ROOT.parent / 'contracts'
MODES = ('cases', 'answers', 'pairs', 'pages')
SCHEMA_NAMES = ('review-bundle', 'prelabel', 'label-return', 'golden-case', 'page-gold', 'answer',
                'golden-case-v2', 'golden-draft', 'golden-bundle', 'golden-return')


def canonical_hash(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def build_golden_page(output: str | Path, *, bundle: dict, context: dict | None = None,
                      additional_bundles: list[dict] | None = None, item_ids: list[str] | None = None) -> Path:
    """Embed an existing issuance unchanged; never create a new assignment.

    ``context`` is optional display-only provenance from ``labelling.source_context``.
    It must be bound to this bundle and to the same capture hashes; it never enters
    the returned labels.
    """
    from railway_engine.evaluation.checkpoint.contracts import verify_bundle, validate_attack
    # Archived, superseded drafts stay hash-verifiable; only shown drafts must
    # satisfy the current attack-material requirement.
    verify_bundle(bundle, check_attacks=False)
    bundles = [bundle, *(additional_bundles or [])]
    for extra in bundles[1:]:
        verify_bundle(extra, check_attacks=False)
        if any(extra[k] != bundle[k] for k in ('corpus', 'start_state')) or extra['review_bundle']['assignee'] != bundle['review_bundle']['assignee']:
            raise ValueError('Combined page requires the same frozen sources, state and assignee')
    all_items = [i for b in bundles for i in b['review_bundle']['items']]
    known = {i['item_id'] for i in all_items}
    if len(known) != len(all_items):
        raise ValueError('Duplicate item across page issuances')
    selected = item_ids if item_ids is not None else [i['item_id'] for i in all_items]
    if not selected or len(set(selected)) != len(selected) or set(selected) - known:
        raise ValueError('Page selection must contain distinct issued items')
    versions = [i['payload']['data']['case_id'] for i in all_items if i['item_id'] in selected]
    if len(set(versions)) != len(versions):
        raise ValueError('Select only one version of each case for a page')
    for item in all_items:
        if item['item_id'] in selected:
            validate_attack(item['payload']['data'], bundle['evidence'])
    if context is not None:
        from .source_context import SCHEMA_VERSION
        if context.get('schema_version') != SCHEMA_VERSION or context.get('bundle_sha256') != bundle['bundle_sha256']:
            raise ValueError('Source context belongs to a different bundle')
        captures = {e['evidence_id']: e['artifact_sha256'] for e in bundle['evidence']}
        for evidence_id, entry in context.get('entries', {}).items():
            if captures.get(evidence_id) != entry.get('artifact_sha256'):
                raise ValueError(f'Source context does not match evidence {evidence_id}')
        from railway_engine.evaluation.checkpoint.project_names import project_name
        context = copy.deepcopy(context)
        for entry in context.get('entries', {}).values():
            entry['project_aliases'] = [project_name(value) for name, value, _ in
                (entry.get('excerpt') or {}).get('fields', []) if name == 'PROJECT_TITLE' and value]
    schemas = {s['$id']: s for s in _schemas().values()}
    templates = ROOT / 'templates'
    script = '\n'.join((templates / name).read_text() for name in ('portable.js', 'validate.js', 'golden_model.js', 'golden.js'))
    html = (templates / 'golden.html').read_text().replace('/* GOLDEN_STYLE */', (templates / 'golden.css').read_text())
    # One substitution pass: inserted JSON is never rescanned for another placeholder.
    head, _, tail = html.partition('SCRIPT</script>')
    values = {'SCHEMAS': _script_json(schemas), 'SOURCE_CONTEXT': _script_json(context), 'ISSUED_BUNDLE': _script_json(bundle),
              'PAGE_SELECTION': _script_json(dict(bundles=bundles[1:], item_ids=selected))}
    html = re.sub('SCHEMAS|SOURCE_CONTEXT|ISSUED_BUNDLE|PAGE_SELECTION', lambda m: values[m.group()], head) + script + '</script>' + tail
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html, encoding='utf-8')
    return target


def _without_hash(value: dict) -> dict:
    return {key: content for key, content in value.items() if key != 'bundle_sha256'}


@lru_cache(maxsize=1)
def _schemas():
    return {name: json.loads((CONTRACTS / f'schema/{name}.schema.json').read_text()) for name in SCHEMA_NAMES}


@lru_cache(maxsize=1)
def _registry_schemas():
    return {path.name.removesuffix('.schema.json'): json.loads(path.read_text())
            for path in (CONTRACTS / 'schema').glob('*.schema.json')}


def validate(name: str, value: object) -> None:
    schemas = _registry_schemas()
    registry = Registry().with_resources((schema['$id'], Resource.from_contents(schema)) for schema in schemas.values())
    root, _, fragment = name.partition('#')
    schema = schemas[root]
    for segment in fragment.strip('/').split('/') if fragment else []:
        schema = schema[segment]
    errors = list(Draft202012Validator(schema, registry=registry, format_checker=FormatChecker()).iter_errors(value))
    if errors:
        location = '/'.join(map(str, errors[0].absolute_path)) or 'root'
        raise ValueError(f'{name} schema rejected {location}: {errors[0].message[:240]}')


def _verify(bundle: dict, mode: str) -> None:
    if bundle.get('bundle_sha256') != canonical_hash(_without_hash(bundle)):
        raise ValueError('Bundle hash mismatch')
    validate('review-bundle', bundle)
    ids = set()
    for item in bundle['items']:
        if item['item_id'] in ids:
            raise ValueError('Duplicate item ID')
        ids.add(item['item_id'])
        if item['payload']['kind'] != mode:
            raise ValueError('Bundle contains a different page mode')
        if item['payload_sha256'] != canonical_hash(item['payload']):
            raise ValueError('Item payload hash mismatch')
        prelabel = item.get('prelabel')
        if prelabel and (prelabel['item_id'] != item['item_id'] or prelabel['input_sha256'] != item['payload_sha256']):
            raise ValueError('Stale prelabel item or input hash')


def _raster(data: bytes) -> str:
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        mime = 'image/png'
    elif data.startswith(b'\xff\xd8\xff'):
        mime = 'image/jpeg'
    elif data.startswith(b'RIFF') and data[8:12] == b'WEBP':
        mime = 'image/webp'
    else:
        raise ValueError('Page assets must be PNG, JPEG or WebP rasters')
    return f'data:{mime};base64,' + base64.b64encode(data).decode('ascii')


def build_page(bundle: dict, output: str | Path, *, mode: str, blind: bool = False,
               assets: dict[str, bytes] | None = None, reviewer_id: str | None = None,
               evidence: dict[str, dict] | None = None) -> Path:
    """Compile an issued bundle and hash-verified raster bytes, without IO fetches.

    The issued identity is retained for LabelReturn. The display projection has
    its own canonical hash and conforms to C's blind/assisted bundle union.
    """
    if mode not in MODES:
        raise ValueError('Unsupported labelling mode')
    _verify(bundle, mode)
    if reviewer_id is not None:
        UUID(reviewer_id)
    display = copy.deepcopy(bundle)
    if blind:
        display['mode'] = 'blind'
        for item in display['items']:
            item.pop('prelabel', None)
            data = item['payload']['data']
            if mode == 'pages':
                data.update(regions=[], cells=[], reading_order=[], pool='dev',
                            human_confirmed=False, confirmed_by=None, confirmed_at=None)
            elif mode == 'cases':
                # The task is visible; a proposed reference answer is not.
                answer = data['expected_answer']
                answer.update(claims=[], verdicts=[], coverage=[], widget_refs=[],
                              limitations=[], next_actions=[], question=None, reason=None)
                data.update(required_passages=[], pool='dev', human_confirmed=False,
                            confirmed_by=None, confirmed_at=None)
            item['payload_sha256'] = canonical_hash(item['payload'])
    display['bundle_sha256'] = canonical_hash(_without_hash(display))
    validate('review-bundle', display)
    evidence = copy.deepcopy(evidence or {})
    for evidence_id, resolution in evidence.items():
        UUID(evidence_id)
        validate('internal-ports#/$defs/EvidenceResolution', resolution)
    images = {}
    required_images = set()
    for item in display['items']:
        if mode == 'pages':
            required_images.add(item['payload']['data']['image_sha_view'])
    for resolution in evidence.values():
        viewer = resolution['viewer_payload']
        if viewer['kind'] == 'document' and viewer['image_sha_view'] in (assets or {}):
            required_images.add(viewer['image_sha_view'])
    for sha in required_images:
        if sha not in (assets or {}):
            raise ValueError(f'Missing embedded page raster {sha}; supply --asset SHA=PATH')
        content = assets[sha]
        if len(content) > 100_000_000:
            raise ValueError('Page raster exceeds 100 MB; use a bounded view image')
        if hashlib.sha256(content).hexdigest() != sha:
            raise ValueError('Page asset hash mismatch')
        images[sha] = _raster(content)
    data = {'bundle': display, 'issued_sha256': bundle['bundle_sha256'], 'mode': mode,
            'images': images, 'reviewer_id': reviewer_id,
            'evidence': evidence, 'evidence_sha256': canonical_hash(evidence),
            'schemas': {schema['$id']: schema for schema in _schemas().values()}}
    from .review_context import reviewer_card, reviewer_document_title
    data['reviewer_cards'] = {item['item_id']: reviewer_card(item['payload']['review_context'])
                              for item in display['items'] if item['payload'].get('review_context')}
    data['reviewer_source_titles'] = {eid: reviewer_document_title(entry['source']['title'])
                                      for eid, entry in evidence.items()}
    shell = (ROOT / 'templates/shell.html').read_text()
    shell = shell.replace('/* INLINE_STYLE */', (ROOT / 'templates/style.css').read_text())
    shell = shell.replace('/* INLINE_APP */', (ROOT / 'templates/portable.js').read_text() + '\n' + (ROOT / 'templates/validate.js').read_text() + '\n' + (ROOT / 'templates/app.js').read_text())
    shell = shell.replace('BUNDLE_JSON', _script_json(data))
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(shell, encoding='utf-8')
    return target


def _demo_bundle(mode: str) -> tuple[dict, dict[str, bytes]]:
    """Use C's development examples as explicitly synthetic practice inputs."""
    examples = json.loads((CONTRACTS / 'examples/manifest.json').read_text())['examples']
    def example(name):
        return copy.deepcopy(next(row['instance'] for row in examples if row['name'] == name and row['valid']))
    bundle = example('review_bundle')
    bundle.update(mode='assisted', pool='dev', assignee='practice-labeller', assignee_role='reviewer')
    item = bundle['items'][0]
    images = {}
    if mode == 'pairs':
        payload = item['payload']['data']
        payload.update(subject_label='Synthetic pairs example — practice only', object_label='Synthetic unrelated record')
        labels = ['yes', 'no', 'unsure']
    elif mode == 'answers':
        payload = example('golden_case')['expected_answer']
        labels = ['supports', 'not_supported', 'cannot_tell', 'partial']
    else:
        payload = example('golden_case' if mode == 'cases' else 'page_gold')
        payload.update(pool='dev', human_confirmed=False, confirmed_by=None, confirmed_at=None)
        labels = ['confirmed', 'unsure']
        if mode == 'cases':
            payload['question'] = 'Synthetic cases example — practice only'
        else:
            image = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC')
            sha = hashlib.sha256(image).hexdigest()
            payload['image_sha_view'] = sha
            images[sha] = image
    item.update(item_kind={'pairs': 'match.contract_implements_project', 'pages': 'parse.page_gold', 'cases': 'eval.golden_case', 'answers': 'judge.answer'}[mode], label_space=labels, payload={'kind': mode, 'data': payload})
    item['payload_sha256'] = canonical_hash(item['payload'])
    prelabel = example('prelabel')
    prelabel.update(item_id=item['item_id'], input_sha256=item['payload_sha256'], model_family='synthetic-practice-proposer', proposed_labels=[{'field': 'label', 'label': labels[0]}])
    item['prelabel'] = prelabel
    bundle['bundle_sha256'] = canonical_hash(_without_hash(bundle))
    return bundle, images


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['build-pages', 'build-golden'])
    parser.add_argument('--bundle', type=Path, help='Issued JSON bundle; omitted builds synthetic practice pages')
    parser.add_argument('--mode', choices=MODES)
    parser.add_argument('--blind', action='store_true')
    parser.add_argument('--asset', action='append', default=[], metavar='SHA=PATH', help='Existing registered page raster; verified and inlined')
    parser.add_argument('--evidence', action='append', default=[], metavar='UUID=PATH', help='Existing resolve_evidence result JSON; validated and inlined')
    parser.add_argument('--reviewer-id', help='Real reviewer UUID for confirmed golden payload exports')
    parser.add_argument('--context', type=Path, help='build-golden: source context JSON from labelling.source_context')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == 'build-golden':
        if not args.bundle:
            parser.error('build-golden requires --bundle (an existing issuance)')
        try:
            context = json.loads(args.context.read_text()) if args.context else None
            print(build_golden_page(args.out, bundle=json.loads(args.bundle.read_text()), context=context))
        except (ValueError, KeyError, TypeError, OSError) as error:
            parser.exit(1, f'Cannot build golden page: {error}\n')
        return 0
    try:
        images = {}
        evidence = {}
        for entry in args.evidence:
            evidence_id, path = entry.split('=', 1)
            UUID(evidence_id)
            evidence_path = Path(path)
            if evidence_path.stat().st_size > 100_000_000:
                raise ValueError('Evidence attachment exceeds 100 MB')
            evidence[evidence_id] = json.loads(evidence_path.read_text())
        for entry in args.asset:
            sha, path = entry.split('=', 1)
            if not re.fullmatch('[a-f0-9]{64}', sha):
                raise ValueError('Invalid asset hash')
            asset_path = Path(path)
            if asset_path.stat().st_size > 100_000_000:
                raise ValueError('Page raster exceeds 100 MB; use a bounded view image')
            images[sha] = asset_path.read_bytes()
        if args.bundle:
            if not args.mode:
                parser.error('--mode is required with --bundle')
            bundle = json.loads(args.bundle.read_text())
            targets = [(bundle, args.mode, args.out / f"{bundle['bundle_id']}-{args.mode}.html", images)]
        else:
            targets = []
            for mode in ([args.mode] if args.mode else MODES):
                bundle, demo_images = _demo_bundle(mode)
                targets.append((bundle, mode, args.out / f'synthetic-{mode}.html', demo_images))
        for bundle, mode, target, assets in targets:
            print(build_page(bundle, target, mode=mode, blind=args.blind, assets=assets, reviewer_id=args.reviewer_id, evidence=evidence))
    except (ValueError, KeyError, TypeError, OSError) as error:
        parser.exit(1, f'Cannot build pages: {error}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

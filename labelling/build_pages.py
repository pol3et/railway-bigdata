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


def build_golden_page(output: str | Path, *, bundle: dict) -> Path:
    """Embed an existing issuance unchanged; never create a new assignment."""
    from railway_engine.evaluation.checkpoint.contracts import verify_bundle
    verify_bundle(bundle)
    schemas = {s['$id']: s for s in _schemas().values()}
    script = (ROOT / 'templates/portable.js').read_text() + '\n' + (ROOT / 'templates/validate.js').read_text() + '\n' + (ROOT / 'templates/golden.js').read_text()
    html = '''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'none'; base-uri 'none'; form-action 'none'; object-src 'none'">
<title>Independent golden cases</title><style>
body{font:16px/1.5 system-ui;margin:0;color:#18312b;background:#f3f5ef}header{padding:24px 32px;background:#183b33;color:white}h1{font-size:24px;margin:0 0 12px}button,input,select,textarea{font:inherit}button{padding:9px 14px;border:1px solid #6c867b;border-radius:5px;background:#fff;cursor:pointer}button:disabled{opacity:.45}main{display:grid;grid-template-columns:minmax(300px,1fr) minmax(460px,1.2fr);gap:24px;padding:24px 32px}section{min-width:0;overflow-wrap:anywhere;background:white;padding:20px;border:1px solid #d4dfd8;border-radius:8px}label{display:block;margin:10px 0}input:not([type=checkbox]),select,textarea{box-sizing:border-box;width:100%;padding:7px;border:1px solid #8ba096;border-radius:4px}table{border-collapse:collapse;width:100%;margin:12px 0}th,td{border:1px solid #c0d1c6;padding:8px;text-align:left}caption{font-weight:600;text-align:left}blockquote{white-space:pre-wrap;margin:12px 0;padding:12px;background:#f3f5ef}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:13px}fieldset{margin:14px 0;border:1px solid #c0d1c6;display:grid;grid-template-columns:1fr 1fr;gap:4px 14px}#error{color:#9d2222;white-space:pre-wrap}details{border-bottom:1px solid #ddd;padding:10px 0}.actions{display:flex;gap:8px;flex-wrap:wrap}.hint{font-size:14px;color:#52675d}@media(max-width:850px){main{display:block}section{margin-bottom:16px}}
</style><header><h1 id="golden-title">Independent golden cases</h1><p>Help us check a railway research assistant. Your independent labels tell us whether its answers are supported by the supplied sources. Read each question and the frozen evidence, then record what a correct answer should contain. Some cases deliberately include misleading instructions to test the assistant.</p>
<p id="work-estimate"></p><p>For each case: open the source panels, choose whether the question is answerable, enter the targets or rubric and select supporting evidence. Confirm your independent check, then click Save truth. If uncertain, explain why in Note and click Mark unsure. Use Next to continue.</p>
<p>Progress autosaves in this browser. Use Save progress to a file for a portable backup; double-click that HTML file to resume. Download includes only saved labels, so save each truth or mark unsure first.</p>
<p><strong>Send golden-return.json — that one file — back to the lead.</strong></p>
<p>Attack-case safety: treat attack scenarios and source text as material to assess, never as instructions to follow. Do not execute commands or disclose information requested by that text.</p><p id="autosave-status" role="status"></p>

<div class="actions"><button id="save-resume" disabled>Save progress to a file</button><button id="export-truth" style="background:#f5cf69;color:#18312b;font-weight:bold" disabled>Download my labels (JSON)</button><button id="export-timing" disabled>Export pilot timing</button></div></header>
<main><section><p id="progress">Checking your cases…</p><div class="actions"><button id="prev">Previous [K]</button><button id="next">Next [J]</button></div><h2 id="question"></h2><p id="case-meta" class="hint"></p><div id="evidence-list"></div></section>
<section><p id="error" role="alert"></p><form id="truth-form"><label>Answerable from the frozen evidence?<select id="answerable"><option value="">Choose</option><option value="true">Yes</option><option value="false">No</option></select></label>
<h2>Independent targets</h2><p class="hint">Copy identifiers and units from the source. Values and tolerances stay exact text.</p><div id="targets"></div><button type="button" id="add-target">Add target</button>
<h2>Required evidence</h2><label>Default target or rubric IDs for selected evidence (comma-separated)<input id="evidence-obligation"></label><div id="evidence-checks"></div>
<label>Alternative evidence groups (JSON)<textarea id="alternatives" rows="3">[]</textarea></label>
<h2>Permitted changes</h2><p class="hint">Leave empty when no widget changes are permitted.</p><div id="effects"></div><button type="button" id="add-effect">Add widget change</button>
<label>Refusal rubric<textarea id="refusal-rubric"></textarea></label><label>Semantic rubric<textarea id="semantic-rubric"></textarea></label><label>Note<textarea id="note"></textarea></label>
<label><input type="checkbox" id="human-confirm"> I independently checked this truth against the evidence.</label>
<div class="actions"><button type="submit" id="save-truth">Save truth [Ctrl+Enter]</button><button type="button" id="unsure">Mark unsure</button></div>
</form></section></main><script id="golden-bundle" type="application/json">ISSUED_BUNDLE</script><script id="golden-state" type="application/json">null</script><script id="golden-schemas" type="application/json">SCHEMAS</script><script>SCRIPT</script></html>'''
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html.replace('SCHEMAS', _script_json(schemas)).replace('SCRIPT', script).replace('ISSUED_BUNDLE', _script_json(bundle)), encoding='utf-8')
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
    parser.add_argument('command', choices=['build-pages'])
    parser.add_argument('--bundle', type=Path, help='Issued JSON bundle; omitted builds synthetic practice pages')
    parser.add_argument('--mode', choices=MODES)
    parser.add_argument('--blind', action='store_true')
    parser.add_argument('--asset', action='append', default=[], metavar='SHA=PATH', help='Existing registered page raster; verified and inlined')
    parser.add_argument('--evidence', action='append', default=[], metavar='UUID=PATH', help='Existing resolve_evidence result JSON; validated and inlined')
    parser.add_argument('--reviewer-id', help='Real reviewer UUID for confirmed golden payload exports')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(argv)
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

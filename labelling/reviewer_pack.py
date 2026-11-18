"""Build an offline reviewer pack: python -m labelling.reviewer_pack --config tasks.json --out pack.html."""
import argparse
import base64
import hashlib
import html
import json
import re
from pathlib import Path

from .review_context import check_judgements
from .portable import script_json


def page_data(text, element):
    match = re.search(r'<script\b[^>]*\bid=["\']'+re.escape(element)+r'["\'][^>]*>(.*?)</script>', text, re.S)
    if not match:
        raise ValueError(f'Missing embedded {element}')
    return json.loads(match[1])


def build_pack(config, out):
    tasks = config['tasks']
    if not tasks or len({t['id'] for t in tasks}) != len(tasks):
        raise ValueError('Distinct task ids required')
    blobs, embedded, buttons, panels = [], {}, [], []
    for index, task in enumerate(tasks):
        name = task['id']
        if not re.fullmatch('[a-z][a-z0-9-]*', name):
            raise ValueError('Task id must be a simple HTML identifier')
        path = Path(task['path'])
        data = path.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if sha != task['sha256']:
            raise ValueError(f'{path}: page hash mismatch')
        text = data.decode('utf-8')
        if task['kind'] == 'transcription':
            wire = page_data(text, 'snippet-data')
            from railway_engine.evaluation.documents.snippets import check_issued
            check_issued(wire['bundle'])
        elif task['kind'] == 'judgement':
            wire = page_data(text, 'bundle-data')
            from .build_pages import _verify
            _verify(wire['bundle'], wire['mode'])
            check_judgements(wire['bundle'], wire['evidence'])
        else:
            raise ValueError('Task kind must be judgement or transcription')
        if wire['bundle']['assignee'] != config['reviewer']:
            raise ValueError(f'{path}: reviewer assignment mismatch')
        embedded[name] = dict(path=str(path), sha256=sha, bytes=len(data))
        blobs.append(f'<script type="application/octet-stream" id="src-{name}">{base64.b64encode(data).decode()}</script>')
        buttons.append(f'<button class="tab" data-tab="{name}">{html.escape(task["title"])}</button>')
        panels.append(f'<section class="panel" id="{name}"></section>')
    title = html.escape(config['title'])
    intro = config.get('instructions_html', '<p>Open each task, save your answers and export its JSON return.</p>')
    script = """
const TABS = Object.fromEntries(TASK_IDS.map(id => [id, null]));
function show(name) {
 if (!(name in TABS) && name !== 'intro') name = 'intro';
 document.querySelectorAll('[data-tab]').forEach(b => b.setAttribute('aria-selected', String(b.dataset.tab === name)));
 document.querySelectorAll('.panel').forEach(p => p.hidden = p.id !== name);
 if (name !== 'intro' && !TABS[name]) {
  const bytes = Uint8Array.from(atob(document.getElementById('src-'+name).textContent), c => c.charCodeAt(0));
  const f = document.createElement('iframe'); f.title = name; f.srcdoc = new TextDecoder().decode(bytes);
  document.getElementById(name).append(f); TABS[name] = f;
 }
}
document.addEventListener('click', e => {const b=e.target.closest('[data-tab]'); if(b) show(b.dataset.tab)});
show('intro');
""".replace('TASK_IDS', script_json(list(embedded)))
    doc = f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>body{{margin:0;font:16px/1.5 system-ui;background:#f7f6f3;color:#20232a}}header{{padding:12px;background:white}}button{{padding:10px;margin:4px}}button[aria-selected=true]{{background:#dbeaf7}}.panel{{height:calc(100vh - 78px)}}.panel[hidden]{{display:none}}iframe{{border:0;width:100%;height:100%}}#intro{{max-width:960px;margin:auto;padding:20px;overflow:auto}}.cards{{display:flex;gap:24px}}.card{{flex:1}}</style>
<header><strong>{title}</strong><button data-tab="intro">Start here</button>{''.join(buttons)}</header>
<section class="panel" id="intro">{intro}</section>{''.join(panels)}{''.join(blobs)}
<script type="application/json" id="pack-manifest">{script_json(embedded)}</script><script>{script}</script></html>'''
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(doc, encoding='utf-8')
    meta = dict(output=str(out), sha256=hashlib.sha256(doc.encode()).hexdigest(), bytes=len(doc.encode()), embedded=embedded)
    out.with_suffix('.manifest.json').write_text(json.dumps(meta, indent=2)+'\n')
    return meta


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    args = p.parse_args()
    try:
        print(json.dumps(build_pack(json.loads(args.config.read_text()), args.out), indent=2))
    except (ValueError, KeyError, OSError) as exc:
        p.exit(1, f'Cannot build reviewer pack: {exc}\n')


if __name__ == '__main__':
    main()

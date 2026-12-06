"""Offline page for the snippet key: one box at a time, keyboard first.

Reuses LA's portable download, canonical JSON hash and inert JSON embedding.
The page shows only the source raster and the empty snippet boxes; it never
contains reader output or a proposed answer.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from ._assignment import PUBLISHERS
from .snippets import EXPORT_2, PLAN, asks_labels, check_issued

LANGUAGES = {"de": "German", "hu": "Hungarian", "en": "English"}

STYLE = r"""
:root{--bg:#f6f5f2;--fg:#1c1c1e;--muted:#5c5c63;--card:#fff;--line:#d9d7d0;--accent:#1f5f8b;--accent-fg:#fff;--soft:#e8f0f6;--mark:#d0021b;--ok:#2e7d32}
@media (prefers-color-scheme:dark){:root{--bg:#16171a;--fg:#ececee;--muted:#a3a3aa;--card:#202226;--line:#3a3c42;--accent:#6aa9d8;--accent-fg:#0d1117;--soft:#1d2a35;--mark:#ff4d5e;--ok:#7bc67e}}
*{box-sizing:border-box}html,body{margin:0}
body{background:var(--bg);color:var(--fg);font:16px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
header{position:sticky;top:0;z-index:3;background:var(--card);border-bottom:1px solid var(--line);padding:10px 16px}
.row{display:flex;flex-wrap:wrap;gap:10px;align-items:center}
h1{font-size:20px;margin:0 12px 0 0}
.lede{margin:4px 0 0;color:var(--muted);font-size:15px;max-width:900px}
.bar{flex:1;min-width:160px;height:8px;background:var(--soft);border-radius:4px;overflow:hidden}
.bar span{display:block;height:100%;background:var(--ok);width:0}
main{max-width:1100px;margin:0 auto;padding:14px 16px 60px}
.meta{color:var(--muted);font-size:14px;margin:0 0 6px}
.viewer{position:relative;height:300px;overflow:auto;border:1px solid var(--line);border-radius:8px;background:#fff}
.viewer img{display:block;max-width:none}
.box{position:absolute;border:3px solid var(--mark);border-radius:2px;pointer-events:none;box-shadow:0 0 0 2000px rgba(0,0,0,.08)}
.tools{display:flex;gap:6px;align-items:center;margin:6px 0 12px;font-size:14px;color:var(--muted)}
label{display:block;font-weight:600;margin:10px 0 4px}
input[type=text]{width:100%;font:22px/1.3 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;padding:8px 10px;border:2px solid var(--line);border-radius:8px;background:var(--card);color:var(--fg)}
input[type=text]:focus{outline:none;border-color:var(--accent)}
.small input[type=text]{font-size:18px}
.hint{color:var(--muted);font-size:14px;margin:4px 0 0}
.accents{display:flex;flex-wrap:wrap;gap:4px;margin-top:6px}
button{font:inherit;border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:8px;padding:7px 12px;cursor:pointer}
button.primary{background:var(--accent);color:var(--accent-fg);border-color:var(--accent)}
button:disabled{opacity:.5;cursor:default}
.accents button{font-family:ui-monospace,Menlo,monospace;padding:3px 9px}
.actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:16px}
.labels{border-left:4px solid var(--accent);padding:2px 0 8px 12px;margin-top:14px}
.labels[hidden]{display:none}
.msg{color:var(--mark);min-height:1.4em;margin:8px 0 0}
.done{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px}
.done table{border-collapse:collapse;width:100%;font-size:14px;margin-top:10px}
.done td,.done th{border-bottom:1px solid var(--line);padding:4px 6px;text-align:left;vertical-align:top}
.done tr.go{cursor:pointer}.done tr.go:hover{background:var(--soft)}
.status{font-size:14px;color:var(--muted)}
details.brief{background:var(--soft);border:1px solid var(--line);border-radius:8px;padding:6px 12px;margin:0 0 10px;font-size:15px}
details.brief summary{cursor:pointer;font-weight:600}
details.brief dl{margin:6px 0 0;display:grid;grid-template-columns:max-content 1fr;gap:2px 12px}
details.brief dt{color:var(--muted)}details.brief dd{margin:0}
details.brief table{border-collapse:collapse;margin-top:6px;font-size:14px}
details.brief td,details.brief th{border-bottom:1px solid var(--line);padding:2px 10px 2px 0;text-align:left;vertical-align:top}
.notes{color:var(--muted);font-size:13px;margin:8px 0 0}
.foot{color:var(--muted);font-size:13px;margin:16px 0 0}
"""

BODY = """
<header>
 <div class="row"><h1>Type what you see</h1>
  <span id="progress" role="status" class="status">Loading…</span>
  <div class="bar" aria-hidden="true"><span id="bar"></span></div>
  <button id="download" class="primary">Download my answers</button></div>
 <p class="lede">Each red box marks a few words or one number on a real document page. Type exactly what is inside the box, as printed. Your answers show us how well two programs read these pages. The whole task takes about 35 minutes.</p>
 <p class="lede">For a number in a table, you also say what the number measures, in plain English. The page has an English briefing to help.</p>
</header>
<main>
 <section id="work">
  <p class="meta" id="meta"></p>
  <details class="brief" id="briefing" hidden><summary>English briefing for this page</summary><div id="briefing-body"></div>
   <p class="notes">English notes written by our assistant from the page image. Type the boxes exactly as printed.</p></details>
  <div class="viewer" id="viewer" aria-label="Source page, red box marks what to type"><img id="page" alt="Source page"><div class="box" id="box"></div></div>
  <div class="tools"><button id="zoom-out" aria-label="Zoom out">−</button><button id="zoom-in" aria-label="Zoom in">+</button><span>Scroll the page view to see more of the page.</span></div>
  <label for="answer">What is inside the red box</label>
  <input type="text" id="answer" autocomplete="off" spellcheck="false">
  <p class="hint">Type it as printed: same letters, accents, capitals, spaces, commas and dots.</p>
  <div class="accents" id="accents" aria-label="Insert a letter"></div>
  <div class="labels small" id="labels" hidden>
   <label for="row-label">Row label: the first three words of the row this number is in</label>
   <input type="text" id="row-label" autocomplete="off" spellcheck="false">
   <label for="col-label">Column label: the header line right above this number, for example 2015</label>
   <input type="text" id="col-label" autocomplete="off" spellcheck="false">
   <label for="metric">Metric: what this number measures, in plain English (required)</label>
   <input type="text" id="metric" list="metric-list" maxlength="150" autocomplete="off" spellcheck="false" placeholder="for example: passenger-kilometres">
   <datalist id="metric-list"></datalist>
   <label for="unit">Unit, as printed or in words (optional)</label>
   <input type="text" id="unit" list="unit-list" maxlength="150" autocomplete="off" spellcheck="false" placeholder="for example: million EUR, km, %">
   <datalist id="unit-list"></datalist>
   <p class="hint">Scroll the page view up or left to find the row and column labels. Leave a label empty if there is none. Use the English briefing above to work out the metric and unit.</p>
  </div>
  <label for="problem">Problem with this task</label><input type="text" id="problem" maxlength="10000" autocomplete="off">
  <p class="msg" id="msg" role="alert"></p>
  <div class="actions"><button id="back">Back</button><button id="unreadable">Can't read it</button><button id="next" class="primary">Save and next (Enter)</button></div>
  <p class="hint">Each answer is saved in this browser. You can close the file and carry on later in the same browser.</p>
 </section>
 <section id="finish" class="done" hidden>
  <h2 id="finish-title">All done</h2>
  <p>Press <b>Download my answers</b> and send the file <code>snippet-labels.json</code> to Nikita. Click a row below to change an answer first.</p>
  <button id="download-2" class="primary">Download my answers</button>
  <table><thead><tr><th>#</th><th>Page</th><th>Your answer</th></tr></thead><tbody id="review"></tbody></table>
 </section>
 <p class="foot">Page images are display copies; hashes refer to the retained originals.</p>
</main>
"""

SCRIPT = r"""
"use strict";
const DATA = JSON.parse(document.getElementById('snippet-data').textContent);
const B = DATA.bundle, KEY = 'railway-snippets:' + B.bundle_sha256;
const SEP = '[   ]';
const NUMBER = new RegExp('^[-−+]?\\d+(?:(?:' + SEP + '|[.,])\\d+)*' + SEP + '?%?$');
const ACCENTS = ['á','é','í','ó','ö','ő','ú','ü','ű','ä','ß','Ä','Ö','Ü','É','Á','Ő','Ű','–','„','“'];
const $ = id => document.getElementById(id);
const steps = [];
B.items.forEach(item => item.payload.data.regions.forEach(region => steps.push({item, region, ctx: DATA.pages[item.item_id]})));
let state = {answers: {}, pos: 0};
try { const saved = JSON.parse(localStorage.getItem(KEY)); if (saved && saved.answers) state = saved; } catch (e) {}
state.problems ??= {};
let shownAt = performance.now(), zoom = 1;

// Same rule as snippets.number_value in Python; the export carries its result.
function numberValue(text, language) {
  let t = text.normalize('NFC').trim();
  if (!NUMBER.test(t)) return null;
  t = t.replace(/%$/, '').replace(new RegExp(SEP, 'g'), '').replace('−', '-').replace(/^\+/, '');
  const sign = t.startsWith('-') ? '-' : ''; t = t.replace(/^-+/, '');
  let decimal = (language === 'de' || language === 'hu') ? ',' : '.', other = decimal === ',' ? '.' : ',';
  if (t.includes(',') && t.includes('.')) { decimal = t[Math.max(t.lastIndexOf(','), t.lastIndexOf('.'))]; other = decimal === ',' ? '.' : ','; }
  else if (t.includes(other) && !t.includes(decimal)) {
    const groups = t.split(other);
    if (!groups.slice(1).every(g => g.length === 3) || groups[0].length > 3) [decimal, other] = [other, decimal];
  }
  t = t.split(other).join('');
  if (t.split(decimal).length > 2) return null;
  let [head, tail] = t.split(decimal); head = head.replace(/^0+/, '') || '0';
  const value = head + (tail ? '.' + tail : '');
  if (!/^(0|[1-9][0-9]*)(\.[0-9]+)?$/.test(value)) return null;
  return /^[0.]+$/.test(value) ? value : sign + value;
}

function persist() { try { localStorage.setItem(KEY, JSON.stringify(state)); } catch (e) {} }
// A number on a table page is only done once it has its metric (older saves may lack it).
function needsMetric(step, a) { return step.ctx.labels && !a.unreadable && numberValue(a.text, step.item.payload.data.language) !== null; }
function isDone(step) { const a = state.answers[step.region.id]; return !!a && !(needsMetric(step, a) && !(a.metric || '').trim()); }
const stepOf = {}; steps.forEach(s => { stepOf[s.region.id] = s; });
function done() { return steps.filter(isDone).length; }
function asksLabels(step) { return step.ctx.labels && numberValue($('answer').value, step.item.payload.data.language) !== null; }

function fillList(id, values) {
  const list = $(id); list.textContent = '';
  for (const v of values || []) { const o = document.createElement('option'); o.value = v; list.append(o); }
}
function showBriefing(step, first) {
  const b = DATA.briefings[step.ctx.slot], box = $('briefing'), body = $('briefing-body');
  fillList('metric-list', b && b.metric_suggestions); fillList('unit-list', b && b.unit_suggestions);
  box.hidden = !b; if (!b) return;
  body.textContent = '';
  const dl = document.createElement('dl');
  for (const [k, v] of [['Publisher', b.publisher_en], ['Document', b.title_en], ['This page', b.what_this_page_shows], ['Table title', b.table_title_en]]) {
    if (!v) continue;
    const dt = document.createElement('dt'), dd = document.createElement('dd'); dt.textContent = k; dd.textContent = v; dl.append(dt, dd);
  }
  body.append(dl);
  if (b.glossary && b.glossary.length) {
    const table = document.createElement('table'), head = document.createElement('tr');
    for (const h of ['Printed on the page', 'In English']) { const th = document.createElement('th'); th.textContent = h; head.append(th); }
    table.append(head);
    for (const g of b.glossary) {
      const tr = document.createElement('tr');
      for (const v of [g.printed, g.english]) { const td = document.createElement('td'); td.textContent = v; tr.append(td); }
      table.append(tr);
    }
    body.append(table);
  }
  if (first) box.open = true;
}

function place(step) {
  const img = $('page'), [x0, y0, x1, y1] = step.region.bbox_norm, w = step.ctx.width * zoom, h = step.ctx.height * zoom;
  img.style.width = w + 'px';
  Object.assign($('box').style, {left: (x0 * w - 4) + 'px', top: (y0 * h - 4) + 'px', width: ((x1 - x0) * w + 8) + 'px', height: ((y1 - y0) * h + 8) + 'px'});
  const v = $('viewer');
  v.scrollLeft = Math.max(0, (x0 + x1) / 2 * w - v.clientWidth / 2);
  v.scrollTop = Math.max(0, (y0 + y1) / 2 * h - v.clientHeight / 2);
}

function render() {
  const n = done();
  $('progress').textContent = `${n} of ${steps.length} done`;
  $('bar').style.width = (100 * n / steps.length) + '%';
  if (state.pos >= steps.length) return finish();
  $('work').hidden = false; $('finish').hidden = true;
  const step = steps[state.pos], ctx = step.ctx, saved = state.answers[step.region.id] || {};
  $('problem').value = state.problems[step.item.item_id] || '';
  $('meta').textContent = `Box ${state.pos + 1} of ${steps.length} · page ${ctx.slot} · ${ctx.language} · ${ctx.source}`;
  const img = $('page');
  if (img.dataset.sha !== ctx.image) { img.onload = () => { if (steps[state.pos]) place(steps[state.pos]); }; img.src = DATA.images[ctx.image]; img.dataset.sha = ctx.image; }
  const px = (step.region.bbox_norm[3] - step.region.bbox_norm[1]) * ctx.height;
  zoom = Math.min(3, Math.max(1, 34 / Math.max(px, 1)));
  place(step);
  $('answer').value = saved.unreadable ? '' : (saved.text || '');
  $('row-label').value = saved.row || ''; $('col-label').value = saved.col || '';
  $('metric').value = saved.metric || ''; $('unit').value = saved.unit || '';
  $('labels').hidden = !asksLabels(step);
  showBriefing(step, step.item.payload.data.regions[0].id === step.region.id);
  $('msg').textContent = saved.unreadable ? 'You marked this box as unreadable. Type the text to change that.' : '';
  $('back').disabled = state.pos === 0;
  shownAt = performance.now();
  $('answer').focus();
}

function record(answer) {
  const step = steps[state.pos], prior = state.answers[step.region.id];
  answer.ms = Math.round(performance.now() - shownAt) + (prior ? prior.ms : 0);
  answer.at = new Date().toISOString();
  state.answers[step.region.id] = answer;
  state.pos = nextOpen(state.pos + 1);
  persist(); render();
}
function nextOpen(from) {
  for (let i = from; i < steps.length; i++) if (!isDone(steps[i])) return i;
  for (let i = 0; i < from && i < steps.length; i++) if (!isDone(steps[i])) return i;
  return steps.length;
}
function save() {
  const text = $('answer').value.trim();
  if (!text) { $('msg').textContent = "Type what is in the box, or press Can't read it."; return; }
  const step = steps[state.pos], labels = asksLabels(step);
  const metric = labels ? $('metric').value.trim() : '';
  if (labels && !metric) { $('msg').textContent = 'Say what this number measures, in plain English (for example: passenger-kilometres).'; $('metric').focus(); return; }
  record({text, row: labels ? $('row-label').value.trim() : '', col: labels ? $('col-label').value.trim() : '',
    metric, unit: labels ? $('unit').value.trim() : '', unreadable: false});
}

function finish() {
  $('work').hidden = true; $('finish').hidden = false;
  $('finish-title').textContent = done() === steps.length ? `All ${steps.length} boxes done` : `${done()} of ${steps.length} boxes done`;
  const body = $('review'); body.textContent = '';
  steps.forEach((s, i) => {
    const a = state.answers[s.region.id], tr = document.createElement('tr');
    tr.className = 'go'; tr.onclick = () => { state.pos = i; persist(); render(); };
    const text = !a ? '(not done yet)' : a.unreadable ? "(can't read it)" : !isDone(s) ? a.text + '  (metric missing, click to add)'
      : a.text + (a.row || a.col || a.metric ? `  · row: ${a.row || '-'} · column: ${a.col || '-'} · metric: ${a.metric || '-'} · unit: ${a.unit || '-'}` : '');
    for (const v of [String(i + 1), s.ctx.slot, text]) { const td = document.createElement('td'); td.textContent = v; tr.append(td); }
    body.append(tr);
  });
}

async function exportAnswers() {
  const labels = [], pages = {}, unreadable = {}, times = {}, metrics = {};
  for (const item of B.items) {
    const data = item.payload.data, regions = data.regions;
    if (!regions.every(r => isDone(stepOf[r.id]))) continue;
    const page = JSON.parse(JSON.stringify(data)), typed = [], cells = [], skipped = [], ms = {};
    let latest = '';
    for (const r of regions) {
      const a = state.answers[r.id]; ms[r.id] = a.ms; if (a.at > latest) latest = a.at;
      if (a.unreadable) { skipped.push(r.id); continue; }
      typed.push(Object.assign({}, r, {text: a.text}));
      const value = numberValue(a.text, data.language);
      if (DATA.pages[item.item_id].labels && value !== null) {
        const row = a.row ? [a.row] : [], col = a.col ? [a.col] : [];
        const year = col.length && /^(19|20)\d\d$/.test(col[0]) ? Number(col[0]) : null;
        cells.push({table_id: r.id, r: 0, c: 0, bbox_norm: r.bbox_norm, text: a.text, value_num: value, unit: a.unit || null,
                    row_header: row, col_header: col, year, year_required: false});
        (metrics[item.item_id] ??= {})[r.id] = {metric: a.metric, unit: a.unit || ''};
      }
    }
    const sure = typed.length > 0;
    Object.assign(page, {regions: typed, cells, reading_order: [], human_confirmed: sure,
      confirmed_by: sure ? B.assignee : null, confirmed_at: sure ? latest.replace(/\.\d+Z$/, 'Z') : null});
    const total = Object.values(ms).reduce((x, y) => x + y, 0);
    pages[item.item_id] = page; unreadable[item.item_id] = skipped; times[item.item_id] = ms;
    labels.push({item_id: item.item_id, revision: item.revision, label: sure ? 'confirmed' : 'unsure',
      unsure_reason: sure ? null : 'Every box on this page was unreadable.', related_kind: null, note: null, problem: state.problems[item.item_id] || null,
      evidence_opened: [], time_spent_ms: total, blind: true, confirmation: sure ? 'correct' : 'unsure',
      human_confirmed: sure, annotation_sha256: await goldenDigest(page)});
  }
  if (!labels.length) { alert('Finish all boxes of at least one page first.'); return; }
  const ret = {schema_version: 'railway-label-return-v1', bundle_sha256: B.bundle_sha256, labeller: B.assignee,
    exported_utc: new Date().toISOString().replace(/\.\d+Z$/, 'Z'),
    sessions: [{kind: 'pages', input_sha256: B.bundle_sha256, labels}], conflicts: []};
  const out = {schema_version: DATA.export, labels: ret, pages, unreadable, times_ms: times, metrics};
  downloadPortable(JSON.stringify(out, null, 1), 'application/json', 'snippet-labels.json');
}

const accents = $('accents');
for (const ch of ACCENTS) {
  const b = document.createElement('button'); b.type = 'button'; b.textContent = ch; b.tabIndex = -1;
  b.onmousedown = e => e.preventDefault();
  b.onclick = () => {
    const f = [$('answer'), $('row-label'), $('col-label')].includes(document.activeElement) ? document.activeElement : $('answer');
    const s = f.selectionStart ?? f.value.length, e = f.selectionEnd ?? s;
    f.value = f.value.slice(0, s) + ch + f.value.slice(e); f.focus(); f.setSelectionRange(s + 1, s + 1);
    f.dispatchEvent(new Event('input'));
  };
  accents.append(b);
}
$('answer').addEventListener('input', () => { $('labels').hidden = !asksLabels(steps[state.pos]); $('msg').textContent = ''; });
$('answer').addEventListener('keydown', e => {
  if (e.key !== 'Enter') return; e.preventDefault();
  if (!$('labels').hidden && !$('row-label').value.trim() && $('answer').value.trim()) $('row-label').focus(); else save();
});
$('row-label').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); $('col-label').focus(); } });
$('col-label').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); $('metric').focus(); } });
$('metric').addEventListener('keydown', e => {
  if (e.key !== 'Enter') return; e.preventDefault();
  if ($('metric').value.trim()) $('unit').focus(); else save();
});
$('metric').addEventListener('input', () => { $('msg').textContent = ''; });
$('unit').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); save(); } });
$('next').onclick = save;
$('unreadable').onclick = () => record({text: '', row: '', col: '', metric: '', unit: '', unreadable: true});
$('back').onclick = () => { if (state.pos > 0) { state.pos = (state.pos >= steps.length ? steps.length : state.pos) - 1; persist(); render(); } };
$('zoom-in').onclick = () => { zoom = Math.min(4, zoom * 1.25); place(steps[state.pos]); };
$('zoom-out').onclick = () => { zoom = Math.max(0.5, zoom / 1.25); place(steps[state.pos]); };
$('problem').oninput = () => { state.problems[steps[state.pos].item.item_id] = $('problem').value; persist(); };
$('download').onclick = exportAnswers; $('download-2').onclick = exportAnswers;
if (state.pos > steps.length) state.pos = steps.length;
render();
"""


def _display_copy(data: bytes) -> str:
    """JPEG copy at the same pixel size, so normalised box coordinates still fit."""
    import base64
    import io

    from PIL import Image

    with Image.open(io.BytesIO(data)) as image:
        buffer = io.BytesIO()
        image.convert("RGB").save(buffer, "JPEG", quality=80, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def build_snippet_page(issued: dict, selection: dict, out, *, briefings: dict | None = None,
                       max_bytes: int | None = None) -> Path:
    """Build the page. With ``max_bytes``, page images become JPEG display copies when needed.

    The original bytes are always hash-checked here; ``image_sha_view`` keeps
    naming the original. ``briefings`` is a railway-page-briefings/1 object.
    """
    from PIL import Image

    from labelling import build_pages
    from labelling.portable import script_json

    check_issued(issued)
    if briefings is not None and briefings.get("schema_version") != "railway-page-briefings/1":
        raise ValueError("page briefings schema")
    by_id = {e["gold"]["page_id"]: e for e in selection["pages"]}
    pages, images, originals = {}, {}, {}
    for item in issued["items"]:
        page = item["payload"]["data"]
        entry = by_id[page["page_id"]]
        if any(page[k] != entry["gold"][k] for k in ("artifact_sha256", "image_sha_view", "page_no")):
            raise ValueError("assignment source changed")
        data = Path(entry["image_path"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != page["image_sha_view"]:
            raise ValueError("assignment image changed")
        images[page["image_sha_view"]] = build_pages._raster(data)
        originals[page["image_sha_view"]] = data
        with Image.open(entry["image_path"]) as image:
            width, height = image.size
        slot = entry.get("slot", page["page_id"])
        named = PUBLISHERS.get(entry.get("publisher_family")) or PUBLISHERS.get(entry.get("publisher"))
        pages[item["item_id"]] = dict(
            slot=slot, language=LANGUAGES[page["language"]], image=page["image_sha_view"],
            width=width, height=height, labels=asks_labels(slot) if slot in PLAN else False,
            source=named[1] if named else entry.get("dataset_title", ""))
    helpers = (build_pages.ROOT / "templates/golden.js").read_text().split("(() => {", 1)[0]
    portable = (build_pages.ROOT / "templates/portable.js").read_text()
    briefs = dict((briefings or {}).get("pages", {}))

    def render(images):
        data = dict(bundle=issued, pages=pages, images=images, export=EXPORT_2, briefings=briefs)
        return _html(data, script_json, portable, helpers)

    html = render(images)
    if max_bytes is not None and len(html.encode("utf-8")) > max_bytes:
        html = render({sha: _display_copy(raw) for sha, raw in originals.items()})
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out


def _html(data, script_json, portable, helpers) -> str:
    return (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src data:; '
        "script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'none'; base-uri 'none'; "
        "form-action 'none'; object-src 'none'\">"
        f"<title>Type what you see</title><style>{STYLE}</style><body>{BODY}"
        f'<script type="application/json" id="snippet-data">{script_json(data)}</script>'
        f"<script>{portable}\n{helpers}\n{SCRIPT}</script></body></html>"
    )

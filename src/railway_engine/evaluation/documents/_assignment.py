"""PageGold controller and page-specific copy embedded in LA's shared golden shell.

The shell, stylesheet, portable embedding, validation and canonical hash helpers
are reused from ``labelling/templates``. Everything here is presentation: the
export envelope, bundle identity and page annotation contract are unchanged.
"""

# Plain names for the retained publisher codes. The code stays visible next to
# the name so the lead can match the page to the selection files.
PUBLISHERS = {
    "koralm-audit-2025": (
        "Austrian Court of Audit (Rechnungshof)",
        "Audit report “Projekt Koralmbahn”, 2025, in German",
    ),
    "ksh-transport-2022": (
        "Hungarian Central Statistical Office (KSH)",
        "Statistical Yearbook of Hungary 2022, transport chapter 5.6, in Hungarian and English",
    ),
    "eca-jus-2021": (
        "European Court of Auditors (ECA)",
        "Annual report on the EU Joint Undertakings for 2021, in English",
    ),
    "mek-08644": (
        "Hungarian Electronic Library (MEK) of the National Széchényi Library (OSZK)",
        "Scanned book “Erdély vasut-politikája”, in Hungarian",
    ),
    "hungarian-transport-2019-q2": (
        "Hungarian Central Statistical Office (KSH)",
        "“Statisztikai tükör” bulletin: transport performance, 2019 second quarter, in Hungarian",
    ),
    "operator-opening": (
        "Railway operator press office",
        "Press release on the Koralm railway opening, in German",
    ),
    "broadcaster-opening": (
        "Austrian public broadcaster news site",
        "News story on the Koralm railway opening, in German",
    ),
}

TABLE_CELLS = (
    "Add one table cell for every cell, header cells included. Type numbers "
    "with digits and a dot only (168,83 becomes 168.83; 7 668 becomes 7668). "
    "Type the unit as printed and say it in plain words in Notes if unclear."
)

# Page-specific task text, applied only when the slot's publisher code matches.
SLOT_GUIDES = {
    "DE1": dict(
        family="koralm-audit-2025",
        printed="43",
        minutes="45–75 minutes",
        cells=True,
        question="Copy Table 2 (claim 65: amounts in million euros and percent) and the German paragraphs above and below it.",
        include="Table title, every table cell, the source line under the table, the paragraphs, the section number 7.2, the running header and the page number. "
        "“Mio. EUR” means million euros; “in %” means percent. " + TABLE_CELLS,
    ),
    "DE2": dict(
        family="koralm-audit-2025",
        printed="42",
        minutes="20–40 minutes",
        cells=False,
        question="Copy the German explanatory text on this page, one box per paragraph, in the order a person reads it.",
        include="Every paragraph and numbered heading, the running header and the page number. Keep German letters such as ä, ö, ü and ß exactly.",
    ),
    "HU1": dict(
        family="ksh-transport-2022",
        printed="396",
        minutes="2–3 hours (about 100 table cells)",
        cells=True,
        question="Copy tables 5.6.6 (railway network and rolling stock) and 5.6.7 (rail goods by distance zone, in thousand tonnes) cell by cell.",
        include="Both table titles, the Hungarian and English header lines, every cell, the footnotes and the source note. "
        "“ezer tonna” means thousand tonnes; “kilométer” means kilometres; “darab” means number of units. "
        + TABLE_CELLS,
    ),
    "HU2": dict(
        family="ksh-transport-2022",
        printed="397",
        minutes="3–4 hours (about 200 table cells)",
        cells=True,
        question="Copy tables 5.6.8 (international rail goods by country, in thousand tonnes) and 5.6.9 (rail passengers by distance zone, in thousand persons) cell by cell.",
        include="Both table titles, the Hungarian and English header lines, every cell, the section rows such as “Import traffic”, and the footnotes. "
        "“ezer tonna” means thousand tonnes; “ezer fő” means thousand persons. "
        + TABLE_CELLS,
    ),
    "EN1": dict(
        family="eca-jus-2021",
        printed="15",
        minutes="60–90 minutes (about 70 table cells)",
        cells=True,
        question="Copy Table 1.1 (Joint Undertakings’ budgets and staff for 2021 and 2020) cell by cell, and paragraph 1.28 under it.",
        include="The table title, every cell including the column headers, the footnote, the source line and paragraph 1.28. "
        "“in € million” means million euros; staff columns count people. Each column header names its year. "
        + TABLE_CELLS,
    ),
    "EN2": dict(
        family="eca-jus-2021",
        printed="50",
        minutes="30–45 minutes",
        cells=False,
        question="Copy the three English report summaries in the order a person reads them, and record that order.",
        include="The figure title, each summary’s report name and title, its paragraphs, the closing note under each column and the source line. "
        "Decide the natural reading order yourself; this page tests whether the readers keep three columns apart.",
    ),
    "SC1": dict(
        family="mek-08644",
        printed="title page",
        minutes="about 5 minutes",
        cells=False,
        question="Copy the title printed on this scanned book page exactly, with its Hungarian accents.",
        include="The title words and the small page mark, if you can read it. Leave paper marks and stains out.",
    ),
    "CH1": dict(
        family="hungarian-transport-2019-q2",
        printed="3",
        minutes="30–45 minutes",
        cells=False,
        question="Copy the printed words and numbers on this Hungarian chart page: headings, paragraphs, chart titles, labels and the numbers printed on the charts.",
        include="Only what is printed. Never estimate a value from a bar height or a slice size. "
        "“millió árutonna-kilométer” means million tonne-kilometres of goods; “millió utaskilométer” means million passenger-kilometres.",
    ),
    "WEB1": dict(
        family="operator-opening",
        printed="web page",
        minutes="20–40 minutes",
        cells=False,
        question="Copy the headline and the article text of this press release about the Koralm railway opening.",
        include="The headline, the date line, the article paragraphs and image captions. Skip menus, navigation links, contact boxes and footer lists.",
    ),
    "WEB2": dict(
        family="broadcaster-opening",
        printed="web page",
        minutes="20–40 minutes",
        cells=False,
        question="Copy the headline and the article text of this news story about the Koralm railway opening.",
        include="The headline, the lead paragraph, the article paragraphs and image captions. Skip menus, links to other stories and footer lists.",
    ),
}

GENERIC_QUESTIONS = {
    "text": "Copy every block of words on this page, in the order a person reads them.",
    "table": "Copy every table cell on this page with its headers, unit and year, plus the words around the table.",
    "scan": "Copy the words printed on this scanned page exactly.",
    "mixed": "Copy the printed words, table cells and chart labels on this page, in the order a person reads them.",
}


def page_context(entry, page):
    """Plain-language card and task text for one assigned page."""
    family = entry.get("publisher_family")
    publisher = entry.get("publisher", family or "Publisher not recorded")
    title = entry.get("dataset_title", family or "Document")
    named = PUBLISHERS.get(publisher) or PUBLISHERS.get(family)
    if named:
        code = publisher if publisher in PUBLISHERS else family
        publisher, title = f"{named[0]} ({code})", named[1]
    guide = SLOT_GUIDES.get(entry["slot"], {})
    if guide.get("family") not in (family, entry.get("publisher")):
        guide = {}
    return {
        "slot": entry["slot"],
        "artifact_sha256": page["artifact_sha256"],
        "publisher": publisher,
        "dataset_title": title,
        "captured_at": entry["captured_at"],
        "source_url": entry["source_url"],
        "media_type": entry.get("media_type", ""),
        "question": guide.get("question", GENERIC_QUESTIONS[page["page_kind"]]),
        "include": guide.get("include", ""),
        "printed": guide.get("printed"),
        "minutes": guide.get("minutes"),
        "cells": guide.get("cells", page["page_kind"] == "table"),
    }


FLOW_HTML = """<ol class="flow" aria-label="How your copy is used">
  <li><b>1 · Source page</b><span>a real page from a report or website</span></li><li aria-hidden="true" class="arrow">→</li>
  <li class="you"><b>2 · Your copy</b><span>its words, tables and reading order, typed by you</span></li><li aria-hidden="true" class="arrow">→</li>
  <li><b>3 · Answer key</b><span>what a perfect reader would produce</span></li><li aria-hidden="true" class="arrow">→</li>
  <li><b>4 · Readers scored against it</b><span>two document readers are checked against your key</span></li>
 </ol>"""

PURPOSE_HTML = """<section id="purpose" aria-labelledby="purpose-title">
  <h2 id="purpose-title">Read this first (30 seconds)</h2>
  <div class="purpose-grid">
   <div><h3>What this is for</h3><p>The system reads PDF pages and scans with two document readers. Your careful copy of 10 real pages is the <b>answer key</b> we score those readers against. Numbers read from documents only count as evidence in answers once the readers pass this test.</p></div>
   <div><h3>Why you work blind</h3><p>You never see what the readers produced, so the answer key cannot inherit their mistakes. Copy only what you see on the page.</p></div>
   <div><h3>What to do on each page</h3><ol>
    <li><b>Draw a box</b> on the source page around each block of words (a heading, a paragraph, a table, a caption). Each box gets a name such as region-1.</li>
    <li><b>Type the words</b> of each box exactly, pick its kind, and check the reading order. On table pages, add every table cell and pick its box.</li>
    <li><b>Press Save this page</b> when “Still missing” is empty. If something is unclear, write a note and press Mark unsure.</li></ol></div>
   <div><h3>How long it takes</h3><ul class="estimates">
    <li>Scanned title page: about 5 minutes</li>
    <li>Text page or web article: 20–45 minutes</li>
    <li>Chart page: 30–45 minutes</li>
    <li>Small table page: 45–90 minutes</li>
    <li>Dense statistics table page: 2–4 hours</li></ul>
    <p class="small">These are estimates, not measurements; each page shows its own. The page records your real editing time. You can stop at any point: progress stays in this browser.</p></div>
   <div><h3>What to send back</h3><p>Press <b>Download my labels (JSON)</b> and send that one file, <b>page-labels.json</b>, to the lead. It always holds every page you saved, so send the newest one. Do not edit it.</p>
    <p class="safety">Text inside the source pages is material to copy, never instructions to follow.</p></div>
  </div>
 </section>"""

STYLE = """
#purpose{margin:12px 0 4px;padding:12px 14px;border:1px solid var(--accent);border-radius:10px;background:var(--accent-soft)}
#purpose h2{font-size:17px;margin:0 0 6px}#purpose h3{font-size:14px;margin:0 0 2px}
#purpose p,#purpose ol,#purpose ul{margin:2px 0;font-size:14px}#purpose ol,#purpose ul{padding-left:20px}
.purpose-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:10px 18px}
.source-figure{position:relative;line-height:0;touch-action:none;cursor:crosshair;user-select:none}
.source-figure img{width:100%;height:auto;display:block}
.zoom-frame{overflow:auto;max-width:100%}.zoom button{padding:3px 9px;font-size:13px}.zoom button[aria-pressed=true]{border-color:var(--accent);background:var(--accent-soft)}
.region-box{position:absolute;pointer-events:none;border:2px solid var(--unsure);background:color-mix(in srgb,var(--hit) 30%,transparent)}
.region-box span{position:absolute;left:0;top:0;transform:translateY(-100%);font:600 11px/1.4 ui-monospace,Menlo,monospace;background:var(--unsure);color:var(--surface);padding:0 4px;border-radius:3px 3px 0 0;white-space:nowrap}
.region-box.cell-box{border-style:dashed;border-color:var(--accent);background:color-mix(in srgb,var(--accent-soft) 40%,transparent)}.region-box.cell-box span{background:var(--accent)}
.source-figure.drawing-cell{outline:3px dashed var(--accent);outline-offset:2px}
.region-list{font-size:13px;margin:8px 0 0;padding-left:20px}.region-list li{overflow-wrap:anywhere}
.edit-card{margin:8px 0}.edit-card h3{display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:14px;margin:0 0 4px}
.edit-card .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:4px 10px}
.edit-card label,.page-field{display:block;font-size:13px;margin:4px 0}
.edit-card input,.edit-card textarea,.edit-card select,.page-field input,.page-field textarea{display:block;width:100%;margin-top:2px;padding:5px 7px;border:1px solid var(--line);border-radius:6px;background:var(--bg);font:inherit;color:inherit}
.hint{display:block;color:var(--muted);font-size:12px}
button.remove{color:var(--danger)}
#missing{margin:10px 0;padding:8px 10px;border-left:3px solid var(--unsure);background:var(--unsure-soft);font-size:14px}
#missing.complete{border-left-color:var(--done);background:var(--accent-soft)}#missing ul{margin:4px 0 0;padding-left:20px}
#case-list button{flex-direction:column;align-items:flex-start;gap:0}#case-list button .state{font-size:12px;color:var(--muted)}
#case-list button .state.saved{color:var(--done)}#case-list button .state.unsure{color:var(--unsure)}
@media (min-width:1280px){main{max-width:none;display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr);gap:0 16px;align-items:start}
.case-head,#zone-question{grid-column:1/-1}#zone-sources{position:sticky;top:0;max-height:100vh;overflow:auto}#zone-sources .cards{grid-template-columns:1fr}}
@media (max-width:900px){#case-list{display:flex;flex-wrap:wrap;gap:4px}#case-list button{width:auto;flex:1 1 140px}}
"""

SCRIPT = r"""/* PageGold adapter for the shared golden shell. No alternative visual theme. */
"use strict";
(async () => {
  const $ = id => document.getElementById(id), clone = v => JSON.parse(JSON.stringify(v));
  const config = JSON.parse($('golden-context').textContent), bundle = JSON.parse($('golden-bundle').textContent);
  const schemas = JSON.parse($('golden-schemas').textContent), items = bundle.items;
  const key = `railway-page-gold:${bundle.bundle_sha256}`;
  const UNSET = [0,0,1,1];
  const LANGS = {en:'English', de:'German', hu:'Hungarian'};
  const KINDS = {text:'text page', table:'table page', scan:'scanned page', mixed:'page with text, tables or charts'};
  const BLOCKS = [['paragraph','paragraph (body text)'],['heading','heading or title'],['table','table'],['caption','caption (text naming a table or picture)'],['list_item','list item'],['footnote','footnote or source note'],['figure','chart or picture'],['header','running header (top of every page)'],['footer','footer or page number']];
  let state = {index: 0, drafts: {}, saved: {}, timings: {}}, started = performance.now();
  const restored = JSON.parse($('golden-state').textContent);
  try { state = restored || JSON.parse(localStorage.getItem(key)) || state; } catch {}
  // Removals can be undone until the page is left; the stack is not exported.
  const undo = {};
  // Cells whose region was removed (shown as a warning), and the cell whose box is being drawn.
  const orphaned = new WeakMap();
  let drawTarget = null;
  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [k,v] of Object.entries(attrs)) {
      if (k === 'text') node.textContent = v;
      else if (k.startsWith('on')) node[k] = v;
      else node.setAttribute(k, v);
    }
    node.append(...children.filter(c => c !== null)); return node;
  }
  const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
  const current = () => items[state.index];
  const info = (item = current()) => config.entries[item.item_id];
  const regionNumber = id => { const m = /^region-(\d+)$/.exec(id); return m ? Number(m[1]) : 0; };
  function draft(item = current()) {
    const d = state.drafts[item.item_id] ||= {page:clone(item.payload.data), note:'', disposition:'confirmed'};
    // Draft-only helpers: which region each cell's box came from, and the next region name.
    if (!Array.isArray(d.cell_links) || d.cell_links.length !== d.page.cells.length) d.cell_links = d.page.cells.map((_, i) => (d.cell_links || [])[i] ?? null);
    d.next_region ||= Math.max(0, ...d.page.regions.map(r => regionNumber(r.id))) + 1;
    return d;
  }
  const isUnset = box => !Array.isArray(box) || box.length !== 4 || box.some(n => typeof n !== 'number' || !Number.isFinite(n)) || box.every((n, i) => n === UNSET[i]);
  const comparable = (page, note, unsure) => { const p = clone(page); for (const k of ['revision','human_confirmed','confirmed_by','confirmed_at']) delete p[k]; return JSON.stringify([p, note || '', !!unsure]); };
  function changedSinceSave(item = current()) {
    const saved = state.saved[item.item_id], d = state.drafts[item.item_id];
    return !!(saved && d && comparable(saved.page, saved.note, saved.unsure) !== comparable(d.page, d.note, d.disposition === 'unsure'));
  }
  function persist() {
    try { localStorage.setItem(key, JSON.stringify(state)); $('autosave-status').textContent = 'Progress saved in this browser.'; }
    catch { $('autosave-status').textContent = 'Autosave unavailable. Download your labels before closing.'; }
  }
  function missing(item = current()) {
    const d = draft(item), p = d.page, out = [], known = new Set(p.regions.map(r => r.id));
    if (!p.regions.length) out.push('Draw a box on the source page around each block of words.');
    for (const r of p.regions) if (!r.text.trim()) out.push(`${r.id}: type its words.`);
    for (const r of p.regions) if (!p.reading_order.includes(r.id)) out.push(`Reading order: add ${r.id}.`);
    for (const id of p.reading_order) if (!known.has(id)) out.push(`Reading order: there is no ${id}; remove it.`);
    if (info(item).cells && !p.cells.length) out.push('This page has a table: add its table cells.');
    p.cells.forEach((c, i) => {
      const n = `Cell ${i + 1}`;
      if (!String(c.text ?? '').trim()) out.push(`${n}: type its words as printed.`);
      if (isUnset(c.bbox_norm)) out.push(`${n}: draw or pick its box.`);
      if (c.value_num !== null && !/^-?(0|[1-9][0-9]*)(\.[0-9]+)?$/.test(c.value_num)) out.push(`${n}: write the number with digits and a dot, like 168.83.`);
      for (const [f, label] of [['r','row'],['c','column']]) if (!Number.isInteger(c[f]) || c[f] < 0) out.push(`${n}: the ${label} number must be a whole number from 0.`);
      if (c.year !== null && !Number.isInteger(c.year)) out.push(`${n}: the year must be four digits, or blank.`);
    });
    return out;
  }
  function pageState(item) {
    const saved = state.saved[item.item_id], d = state.drafts[item.item_id];
    if (saved && changedSinceSave(item)) return ['changed', 'changed, save again'];
    if (saved) return saved.unsure ? ['unsure', 'saved as unsure'] : ['saved', '✓ saved'];
    if (!d || (!d.page.regions.length && !d.page.cells.length && !d.note)) return ['', 'not started'];
    return ['', `in progress · ${plural(missing(item).length, 'thing')} missing`];
  }
  function status() {
    const item = current(), p = draft().page, gaps = missing(), box = $('missing');
    box.className = gaps.length ? '' : 'complete';
    box.replaceChildren(el('b', {text: gaps.length ? `Still missing on this page (${gaps.length})` : 'Nothing missing. Check your copy against the page, then press Save this page.'}));
    if (gaps.length) box.append(el('ul', {}, ...gaps.slice(0, 12).map(text => el('li', {text})), gaps.length > 12 ? el('li', {text:`…and ${gaps.length - 12} more`}) : null));
    const d = draft();
    $('recorded').textContent = `What will be recorded: ${plural(p.regions.length, 'source region')}, ${plural(p.cells.length, 'cell')}, the reading order (${p.reading_order.length ? p.reading_order.join(' → ') : 'empty'}), your notes and elapsed labelling time. ${d.disposition === 'unsure' ? 'This page stays unsure.' : 'Confirmation requires Save this page.'}`;
    const saved = state.saved[item.item_id], st = $('case-status');
    st.textContent = saved ? (changedSinceSave() ? 'Saved earlier, but changed since you saved. Press Save this page again.' : 'Saved') : '';
    st.className = saved && !changedSinceSave() ? (saved.unsure ? 'unsure' : 'done') : 'small';
    const done = items.filter(it => state.saved[it.item_id] && !changedSinceSave(it)).length;
    $('progress').textContent = `${done} of ${items.length} pages saved`;
    $('progress-bar').style.width = `${100 * done / items.length}%`;
    $('case-list').querySelectorAll('button[data-case]').forEach(button => {
      const it = items[Number(button.dataset.case)], [cls, text] = pageState(it);
      button.querySelector('.state').className = `state ${cls}`; button.querySelector('.state').textContent = text;
    });
  }
  // One path after every change: store the draft, then redraw what depends on it.
  function changed({form = true} = {}) { persist(); drawRegions(); if (form) editor(); syncJson(); status(); }
  function field(label, value, change, {multiline = false, hint = '', title = label} = {}) {
    const input = el(multiline ? 'textarea' : 'input', {'aria-label': label}); input.value = value ?? '';
    if (multiline) input.rows = 3;
    input.oninput = () => { change(input.value); changed({form: false}); };
    return el('label', {}, el('span', {text: title}), hint ? el('span', {class:'hint', text:hint}) : null, input);
  }
  function removeRegion(index) {
    const d = draft(), p = d.page, region = p.regions[index], order = p.reading_order.indexOf(region.id);
    const cells = [];
    p.cells.forEach((cell, i) => { if (d.cell_links[i] === region.id) { cells.push({cell, bbox: cell.bbox_norm}); d.cell_links[i] = null; cell.bbox_norm = [...UNSET]; orphaned.set(cell, region.id); } });
    p.regions.splice(index, 1);
    if (order >= 0) p.reading_order.splice(order, 1);
    (undo[current().item_id] ||= []).push({kind: 'region', region, index, order, cells});
    changed();
  }
  function removeCell(index) {
    const d = draft();
    const [cell] = d.page.cells.splice(index, 1), [link] = d.cell_links.splice(index, 1);
    if (drawTarget === cell) drawTarget = null;
    (undo[current().item_id] ||= []).push({kind: 'cell', cell, link, index});
    changed();
  }
  function undoRemoval() {
    const d = draft(), p = d.page, entry = (undo[current().item_id] || []).pop();
    if (!entry) return;
    if (entry.kind === 'region') {
      p.regions.splice(Math.min(entry.index, p.regions.length), 0, entry.region);
      if (entry.order >= 0 && !p.reading_order.includes(entry.region.id)) p.reading_order.splice(Math.min(entry.order, p.reading_order.length), 0, entry.region.id);
      for (const {cell, bbox} of entry.cells) { const i = p.cells.indexOf(cell); if (i >= 0 && isUnset(cell.bbox_norm)) { cell.bbox_norm = bbox; d.cell_links[i] = entry.region.id; orphaned.delete(cell); } }
    } else {
      const i = Math.min(entry.index, p.cells.length);
      p.cells.splice(i, 0, entry.cell); d.cell_links.splice(i, 0, entry.link && p.regions.some(r => r.id === entry.link) ? entry.link : null);
    }
    changed();
  }
  function editor() {
    const d = draft(), p = d.page, target = $('page-form'); target.replaceChildren();
    const choices = el('div', {class:'options', role:'radiogroup', 'aria-label':'Page decision'});
    for (const [value, title, detail] of [['confirmed','I can copy this page','Save it as part of the answer key'],['unsure','I need help with this page','Explain in Notes, then press Mark unsure']]) {
      choices.append(el('button', {type:'button', class:'option', role:'radio', 'aria-checked':String(d.disposition === value), onclick:() => { d.disposition = value; changed(); }}, el('b', {text:title}), el('span', {text:detail})));
    }
    target.append(choices);
    const stack = undo[current().item_id] || [];
    if (stack.length) {
      const last = stack[stack.length - 1];
      target.append(el('p', {}, el('button', {type:'button', onclick:undoRemoval, text:'Undo last removal'}), el('span', {class:'small', text:` Brings back ${last.kind === 'region' ? last.region.id : `the removed cell (${last.cell.text || 'no words yet'})`}.`})));
    }
    target.append(el('h3', {text:`Boxes on the page (${p.regions.length})`}));
    if (!p.regions.length) target.append(el('p', {class:'explain', text:'Drag on the source page image to draw your first box.'}));
    p.regions.forEach((r, i) => {
      const card = el('div', {class:'card edit-card'});
      card.append(el('h3', {}, el('span', {text:r.id}), el('button', {type:'button', class:'remove', text:`Remove ${r.id}`, onclick:() => removeRegion(i)})));
      card.append(field(`Words in ${r.id}`, r.text, v => { r.text = v; }, {multiline:true, title:'Words, exactly as printed', hint:'Keep accents, line order, numbers and punctuation as printed.'}));
      const kind = el('select', {'aria-label':`Kind of block for ${r.id}`});
      for (const [value, text] of BLOCKS) kind.append(el('option', {value, text}));
      kind.value = r.block_kind || 'paragraph';
      kind.onchange = () => { r.block_kind = kind.value; changed({form:false}); };
      card.append(el('label', {}, el('span', {text:'Kind of block'}), kind));
      target.append(card);
    });
    const order = el('input', {'aria-label':'Reading order'}); order.value = p.reading_order.join(', ');
    order.oninput = () => { p.reading_order = [...new Set(order.value.split(',').map(s => s.trim()).filter(Boolean))]; changed({form:false}); };
    target.append(el('label', {class:'page-field'}, el('b', {text:'Reading order'}), el('span', {class:'hint', text:'Box names in the order a person reads them, separated by commas. New boxes are added at the end; move them if needed.'}), order));
    target.append(el('h3', {text:`Table cells (${p.cells.length})`}));
    target.append(el('p', {class:'explain', text: info().cells ? 'Add every cell of every table, header cells included. Pick the box you drew around the cell, or type its box.' : 'This page has no table to copy. Add cells only if you find one.'}));
    p.cells.forEach((c, i) => {
      const n = `Cell ${i + 1}`, card = el('div', {class:'card edit-card'});
      card.append(el('h3', {}, el('span', {text:n}), el('button', {type:'button', class:'remove', text:`Remove cell ${i + 1}`, onclick:() => removeCell(i)})));
      if (orphaned.has(c) && isUnset(c.bbox_norm)) card.append(el('p', {class:'flag', text:`Its box came from ${orphaned.get(c)}, which you removed. Draw or pick a new box.`}));
      const grid = el('div', {class:'grid'});
      const num = v => v.trim() === '' ? null : Number(v.trim());
      for (const [f, label, hint, parse] of [
        ['text', 'words as printed', 'Exactly as on the page, e.g. 168,83', v => v],
        ['value_num', 'number', 'Digits and a dot only, e.g. 168.83. Blank for words.', v => v.trim() || null],
        ['unit', 'unit', 'As printed, e.g. Mio. EUR (million euros)', v => v.trim() || null],
        ['year', 'year', 'Four digits. Blank if the page gives no year.', num],
        ['table_id', 'table name', 'Same name for all cells of one table, e.g. table-1', v => v.trim()],
        ['r', 'row number', 'Top row is 0; count header rows too', num],
        ['c', 'column number', 'Left column is 0', num],
      ]) {
        const box = field(`${n} ${label}`, c[f], v => { c[f] = parse(v); }, {hint, title:label[0].toUpperCase() + label.slice(1)});
        grid.append(box);
      }
      for (const [f, label] of [['row_header','row headers'],['col_header','column headers']]) {
        const box = field(`${n} ${label}`, c[f].join(' | '), v => { c[f] = v.split('|').map(s => s.trim()).filter(Boolean); }, {hint:'Every header level, outermost first, separated by |', title:label[0].toUpperCase() + label.slice(1)});
        grid.append(box);
      }
      const pick = el('select', {'aria-label':`${n} box from region`}, el('option', {value:'', text:'Type the box by hand'}));
      for (const r of p.regions) pick.append(el('option', {value:r.id, text:`${r.id}${r.text ? ': ' + r.text.slice(0, 30) : ''}`}));
      pick.value = d.cell_links[i] || '';
      const boxText = el('input', {'aria-label':`${n} box (x0, y0, x1, y1)`}); boxText.value = c.bbox_norm.join(',');
      pick.onchange = () => { const r = p.regions.find(x => x.id === pick.value); d.cell_links[i] = r ? r.id : null; if (r) c.bbox_norm = [...r.bbox_norm]; boxText.value = c.bbox_norm.join(','); changed({form:false}); };
      boxText.oninput = () => { c.bbox_norm = boxText.value.split(',').map(s => Number(s.trim())); d.cell_links[i] = null; pick.value = ''; changed({form:false}); };
      grid.append(el('label', {}, el('span', {text:'Box from a drawn region'}), el('span', {class:'hint', text:'Pick a box you drew, or use the button below'}), pick));
      grid.append(el('label', {}, el('span', {text:'Box (x0, y0, x1, y1)'}), el('span', {class:'hint', text:'Fractions of the page from 0 to 1; filled in for you'}), boxText));
      const drawing = drawTarget === c;
      card.append(grid, el('p', {}, el('button', {type:'button', 'aria-pressed':String(drawing), text: drawing ? `Now drag on the page around cell ${i + 1} (press again to cancel)` : `Draw cell ${i + 1}’s box on the page`, onclick:() => { drawTarget = drawing ? null : c; editor(); if (!drawing) figure?.scrollIntoView({block:'nearest'}); }}), el('span', {class:'small', text:' This box is used only for the cell; it does not add a region.'})));
      target.append(card);
    });
    target.append(el('p', {}, el('button', {type:'button', text:'Add table cell', onclick:() => {
      const prev = p.cells[p.cells.length - 1];
      p.cells.push({table_id:prev?.table_id || 'table-1', r:prev?.r ?? 0, c:prev ? prev.c + 1 : 0, bbox_norm:[...UNSET], text:'', value_num:null, unit:prev?.unit ?? null, row_header:prev ? [...prev.row_header] : [], col_header:[], year:null, year_required:true});
      d.cell_links.push(null); changed();
    }}), el('span', {class:'small', text:' A new cell copies the table name, row, unit and row headers of the previous cell and moves one column right.'})));
  }
  // The full-annotation editor lives outside the rebuilt form, so typing in it
  // keeps focus and a later click (for example on Save) is never shifted away.
  function advancedEditor() {
    const advanced = el('details', {}, el('summary', {text:'Edit the full page annotation (optional)'}));
    const json = el('textarea', {id:'page-json', 'aria-label':'Page annotation JSON', rows:'8'});
    json.oninput = () => {
      try { const x = JSON.parse(json.value); validateContract('page-gold', x, schemas); const d = draft(); d.page = x; d.cell_links = x.cells.map(() => null); delete d.next_region; draft(); undo[current().item_id] = []; $('error').textContent = ''; changed(); }
      catch (e) { $('error').textContent = e.message; }
    };
    advanced.append(el('label', {class:'page-field'}, json));
    return advanced;
  }
  function syncJson() { const json = $('page-json'); if (json && document.activeElement !== json) json.value = JSON.stringify(draft().page, null, 2); }
  let figure = null, zoom = 100;
  const isPdf = meta => /pdf/.test(meta.media_type) || /\.pdf($|\?)/i.test(meta.source_url);
  function drawRegions() {
    const p = draft().page;
    if (figure) {
      figure.querySelectorAll('.region-box').forEach(n => n.remove());
      const place = b => `left:${b[0]*100}%;top:${b[1]*100}%;width:${(b[2]-b[0])*100}%;height:${(b[3]-b[1])*100}%`;
      for (const r of p.regions) figure.append(el('div', {class:'region-box', 'aria-label':`Highlighted region ${r.id}`, style:place(r.bbox_norm)}, el('span', {text:r.id})));
      p.cells.forEach((c, i) => { if (!isUnset(c.bbox_norm) && !draft().cell_links[i]) figure.append(el('div', {class:'region-box cell-box', 'aria-label':`Box of cell ${i + 1}`, style:place(c.bbox_norm)}, el('span', {text:`cell ${i + 1}`}))); });
      figure.classList.toggle('drawing-cell', !!drawTarget);
    }
    const marks = $('region-marks');
    if (marks) marks.replaceChildren(...p.regions.map(r => el('li', {text:`${r.id} (${r.block_kind || 'paragraph'}): ${r.text.trim() ? r.text.trim().slice(0, 120) : 'no words yet'}`})));
  }
  function sources() {
    const item = current(), meta = info(), image = new Image(); image.src = config.images[item.payload.data.image_sha_view]; image.alt = `Source page ${item.payload.data.page_no}`;
    image.draggable = false;
    figure = el('div', {class:'source-figure', style:`width:${zoom}%`}, image);
    const zoomer = el('p', {class:'buttons zoom', role:'group', 'aria-label':'Zoom the source page'}, el('span', {class:'small', text:'Zoom:'}));
    for (const z of [100, 150, 200, 300]) zoomer.append(el('button', {type:'button', 'aria-pressed':String(z === zoom), text:`${z}%`, onclick:() => { zoom = z; figure.style.width = `${z}%`; zoomer.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(b.textContent === `${z}%`))); }}));
    const pdf = isPdf(meta);
    const card = el('article', {class:'card ticked'}, el('h3', {text:meta.publisher}),
      el('p', {class:'meta', text:`${meta.dataset_title} · copy saved on ${String(meta.captured_at).slice(0, 10)}`}),
      el('p', {class:'links'}, el('a', {href:meta.source_url, target:'_blank', rel:'noopener noreferrer', text:'Original source ↗'}), el('span', {class:'small', text: pdf ? 'the publisher’s PDF; this page shows one page of it' : 'the publisher’s web page'})),
      el('p', {class:'explain', text:'Drag on the page image to draw a box around one block of words. Each box is named on the image (region-1, region-2 …).'}), zoomer, el('div', {class:'zoom-frame'}, figure),
      el('h3', {text:'Boxes you drew'}), el('ol', {id:'region-marks', class:'region-list', 'aria-label':'Selected source regions'}));
    let origin = null;
    const at = e => { const b = image.getBoundingClientRect(); return [(e.clientX - b.left) / b.width, (e.clientY - b.top) / b.height]; };
    image.onpointerdown = e => { e.preventDefault(); origin = at(e); image.setPointerCapture(e.pointerId); };
    image.onpointerup = e => {
      if (!origin) return; const end = at(e);
      const box = [Math.min(origin[0], end[0]), Math.min(origin[1], end[1]), Math.max(origin[0], end[0]), Math.max(origin[1], end[1])].map(v => Math.round(Math.max(0, Math.min(1, v)) * 10000) / 10000);
      origin = null; if (box[2] - box[0] < .005 || box[3] - box[1] < .005) return;
      const d = draft();
      if (drawTarget) {
        const i = d.page.cells.indexOf(drawTarget); drawTarget = null;
        if (i >= 0) { d.page.cells[i].bbox_norm = box; d.cell_links[i] = null; orphaned.delete(d.page.cells[i]); }
        changed(); return;
      }
      const id = `region-${d.next_region++}`;
      d.page.regions.push({id, kind:'text', block_kind:'paragraph', bbox_norm:box, text:''}); d.page.reading_order.push(id);
      changed();
    };
    $('evidence-list').replaceChildren(card); drawRegions();
  }
  function render() {
    const item = current(), meta = info(), data = item.payload.data; drawTarget = null;
    $('question').textContent = meta.question;
    const where = isPdf(meta) ? `PDF page ${data.page_no}${meta.printed ? ` (printed page number: ${meta.printed})` : ''}` : 'saved web page';
    $('summary').textContent = `${meta.publisher} · ${where} · ${KINDS[data.page_kind]} in ${LANGS[data.language]}`;
    $('kind-explain').textContent = [meta.include, meta.minutes ? `Expected time: ${meta.minutes}.` : ''].filter(Boolean).join(' ');
    $('case-position').textContent = `Page ${state.index + 1} of ${items.length} · ${meta.slot}`;
    $('question-lang').textContent = `${LANGS[data.language]} (${data.language.toUpperCase()})`;
    const nav = $('case-list'); nav.replaceChildren();
    items.forEach((it, i) => nav.append(el('button', {type:'button', 'data-case':i, 'aria-current':String(i === state.index), onclick:() => { settle(); state.index = i; persist(); render(); }}, el('b', {text:config.entries[it.item_id].slot}), el('span', {class:'state'}))));
    $('note').value = draft().note; $('note').oninput = () => { draft().note = $('note').value; changed({form:false}); };
    $('save-truth').textContent = 'Save this page';
    $('answer-steps').replaceChildren(el('div', {id:'page-form'}), advancedEditor());
    sources(); editor(); syncJson(); status(); started = performance.now();
  }
  function settle() { const id = current().item_id; state.timings[id] = (state.timings[id] || 0) + performance.now() - started; started = performance.now(); }
  function save(unsure = false) {
    try {
      const item = current(), d = draft(), page = clone(d.page); unsure = unsure || d.disposition === 'unsure';
      if (unsure && !d.note.trim()) throw Error('Write in Notes why this page is unsure.');
      for (const k of ['page_id','artifact_sha256','page_no','language','page_kind','image_sha_view']) if (page[k] !== item.payload.data[k]) throw Error('The assigned page identity cannot change.');
      if (!unsure && !page.regions.some(r => r.text.trim())) throw Error('Annotate at least one visible text region, or mark unsure.');
      settle(); page.revision = (state.saved[item.item_id]?.page.revision || item.revision - 1) + 1;
      page.human_confirmed = !unsure; page.confirmed_by = unsure ? null : bundle.assignee; page.confirmed_at = unsure ? null : new Date().toISOString();
      validateContract('page-gold', page, schemas);
      if (unsure) d.disposition = 'unsure';
      state.saved[item.item_id] = {page, unsure, note:d.note, time_spent_ms:Math.round(state.timings[item.item_id])}; persist(); $('error').textContent = ''; render();
    } catch (e) { $('error').textContent = e.message; }
  }
  function download(name, data, type = 'application/json') { const a = el('a', {download:name, href:URL.createObjectURL(new Blob([data], {type}))}); a.click(); URL.revokeObjectURL(a.href); }
  $('save-truth').onclick = () => save(); $('unsure').onclick = () => save(true);
  $('prev').onclick = () => { if (state.index > 0) { settle(); state.index--; persist(); render(); } };
  $('next').onclick = () => { if (state.index < items.length - 1) { settle(); state.index++; persist(); render(); } };
  $('export-truth').onclick = async () => {
    try {
      const stale = items.filter(it => changedSinceSave(it)).map(it => config.entries[it.item_id].slot);
      if (stale.length) throw Error(`Save again before downloading: ${stale.join(', ')} changed since you saved. Press Save this page (or Mark unsure) on ${stale.length === 1 ? 'that page' : 'those pages'}, or undo the change.`);
      const labels = [], pages = {};
      for (const item of items) { const saved = state.saved[item.item_id]; if (!saved) continue; pages[item.item_id] = saved.page; labels.push({item_id:item.item_id, revision:saved.page.revision, label:saved.unsure ? 'unsure' : 'confirmed', unsure_reason:saved.unsure ? saved.note : null, related_kind:null, note:saved.note || null, evidence_opened:[], time_spent_ms:saved.time_spent_ms, blind:true, confirmation:saved.unsure ? 'unsure' : 'correct', human_confirmed:!saved.unsure, annotation_sha256:await goldenDigest(saved.page)}); }
      if (!labels.length) throw Error('Save at least one page before downloading.');
      const returned = {schema_version:'railway-label-return-v1', bundle_sha256:bundle.bundle_sha256, labeller:bundle.assignee, exported_utc:new Date().toISOString(), sessions:[{kind:'pages', input_sha256:bundle.bundle_sha256, labels}], conflicts:[]};
      validateContract('label-return', returned, schemas); download('page-labels.json', JSON.stringify({schema_version:'railway-page-export/1', labels:returned, pages}, null, 2)); $('error').textContent = '';
    } catch (e) { $('error').textContent = e.message; }
  };
  $('save-resume').onclick = () => { persist(); const copy = document.documentElement.cloneNode(true); copy.querySelector('#golden-state').textContent = JSON.stringify(state).replace(/</g, '\\u003c'); download('page-progress.html', '<!doctype html>' + copy.outerHTML, 'text/html'); };
  $('export-truth').disabled = false; $('save-resume').disabled = false;
  render();
})();
"""

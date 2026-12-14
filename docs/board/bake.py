#!/usr/bin/env python3
"""Bake docs/status.json into docs/index.html for readers without JavaScript.

The board page renders status.json in the browser at load. This script writes the same HTML into the
page between the marker comments, so the content is there when the script cannot run or the fetch fails:

    <!-- bake:board -->   overview, where we are, criteria, path to 100%   <!-- /bake:board -->
    <!-- bake:limits -->  known limits                                     <!-- /bake:limits -->
    <!-- bake:data -->    the part of status.json the panels need          <!-- /bake:data -->

Before baking it checks the references between sections: every checklist ref ({criterion, label} in
plan[].items and in closes[] of now / next / blocked) must name an existing item by its exact label,
phases and workstreams must exist, and no item may sit in two workstreams. Open items that no workstream
owns are reported as warnings.

Usage (standard library only, Python 3.9+):
    python3 docs/board/bake.py           check the references, then rewrite the baked blocks
    python3 docs/board/bake.py --check   exit 1 if a reference is broken or the baked blocks differ

The functions below mirror renderBoard / renderLimits in the page script. Change both together.
The status.json fields are described in its "_about" list.
"""
import json
import math
import re
import sys
from datetime import datetime, timedelta, timezone
from html import escape as _escape
from pathlib import Path

DOCS = Path(__file__).resolve().parent.parent
REPO = 'https://github.com/pol3et/railway-bigdata'
WD = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
MO = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
STATE = {'done': 'Done', 'partial': 'Partial', 'missing': 'Missing'}
LSTATE = {'build-now': 'Build now', 'after-freeze': 'After the freeze', 'stated': 'Stated limit', 'pending': 'Pending', 'deciding': 'Deciding now', 'dropped': 'Not for the defense'}
OWNERS = {'Nikita', 'Andrey', 'Lev', 'Team', 'agent'}


def esc(s):
    return _escape('' if s is None else str(s), quote=True).replace('&#x27;', '&#39;')


def parse(iso):
    return datetime.fromisoformat(iso.replace('Z', '+00:00'))


def local(iso):
    return parse(iso).astimezone(timezone(timedelta(hours=4)))


def fmt_local(iso):
    d = local(iso)
    return f'{WD[d.weekday()]} {d.day} {MO[d.month - 1]}, {d.hour:02d}:{d.minute:02d}'


def fmt_short(iso):
    d = local(iso)
    return f'{WD[d.weekday()]} {d.hour:02d}:{d.minute:02d}'


def fmt_utc(iso):
    d = parse(iso).astimezone(timezone.utc)
    return f'{d.day} {MO[d.month - 1]}, {d.hour:02d}:{d.minute:02d} UTC'


def pct_of(done, partial, n):
    return math.floor(100 * (done + 0.5 * partial) / n + 0.5) if n else 0


def counts(items):
    c = {'done': 0, 'partial': 0, 'missing': 0}
    for i in items:
        c[i['state']] = c.get(i['state'], 0) + 1
    return c


def num(x):
    """Format a number the way JavaScript prints it (57.5, 90, not 90.0)."""
    return str(int(x)) if float(x).is_integer() else repr(float(x))


def icon(s):
    return f'<svg class="ic s-{s}" aria-hidden="true"><use href="#i-{s}"/></svg>'


def blob(path, anchor=''):
    anchor = anchor or ''
    if path.endswith('/'):
        return f'{REPO}/tree/main/{path}'
    plain = '?plain=1' if anchor.startswith('#L') and path.endswith('.md') else ''
    return f'{REPO}/blob/main/{path}{plain}{anchor}'


def owner(o):
    n = 'Agents' if o == 'agent' else o
    return f'<span class="p {esc(o)}" data-who="{esc(o)}">{esc(n)}</span>'


def dom_id(item_id):
    """Checklist item C3.5 lives at #c3-5."""
    return 'c' + str(item_id)[1:].replace('.', '-', 1)


def index(d):
    return {(c['id'], it['label']): (c, it) for c in d['criteria'] for it in c['items']}


def ws_of(d, ix):
    m = {}
    for w in d.get('plan') or []:
        for r in w['items']:
            x = ix.get((r['criterion'], r['label']))
            if x and x[1]['id'] not in m:
                m[x[1]['id']] = (w, r.get('who') or w.get('people') or [])
    return m


def ws_items(w, ix):
    return [(r, ix[(r['criterion'], r['label'])]) for r in w['items'] if (r['criterion'], r['label']) in ix]


def first_href(ix, refs):
    for r in refs or []:
        x = ix.get((r['criterion'], r['label']))
        if x:
            return '#' + dom_id(x[1]['id'])
    return '#where'


def pips(items):
    return '<span class="pips" aria-hidden="true">' + ''.join(f'<i class="s-{esc(it["state"])}"></i>' for it in items) + '</span>'


def validate(d):
    """Return (errors, warnings) for the references between sections."""
    errors, warnings = [], []
    ix = index(d)
    ids = [it['id'] for c in d['criteria'] for it in c['items']]
    for i in ids:
        if not re.match(r'^C\d+\.\d+$', str(i)):
            errors.append(f'checklist item id {i!r} is not of the form C<criterion>.<n>')
    for i in sorted({i for i in ids if ids.count(i) > 1}):
        errors.append(f'checklist item id {i} is used twice')
    stations = {s['label'] for s in d['phase']['stations']}
    plan_ids = [w['id'] for w in d.get('plan') or []]

    def ref(where, r):
        if (r.get('criterion'), r.get('label')) not in ix:
            errors.append(f'{where}: no checklist item labelled "{r.get("label")}" under criterion {r.get("criterion")}')

    def owners(where, vals):
        for v in vals or []:
            if v not in OWNERS:
                errors.append(f'{where}: unknown owner {v!r}')

    for key in ('now', 'next', 'blocked'):
        for i, x in enumerate(d.get(key) or []):
            for r in x.get('closes') or []:
                ref(f'{key}[{i}].closes', r)
            if x.get('phase') and x['phase'] not in stations:
                errors.append(f'{key}[{i}].phase: {x["phase"]!r} is not a station label')
            owners(f'{key}[{i}].owner', [x.get('owner')])
    for where, lst in [('phase.stations', d['phase']['stations']), ('countdowns', d.get('countdowns') or [])]:
        for i, s in enumerate(lst):
            for wid in s.get('workstreams') or []:
                if wid not in plan_ids:
                    errors.append(f'{where}[{i}].workstreams: no plan entry {wid!r}')
            for ph in s.get('phases') or []:
                if ph not in stations:
                    errors.append(f'{where}[{i}].phases: {ph!r} is not a station label')
    seen = {}
    for w in d.get('plan') or []:
        owners(f'plan {w["id"]} people', w.get('people'))
        for r in w['items']:
            ref(f'plan {w["id"]}', r)
            owners(f'plan {w["id"]} who', r.get('who'))
            k = (r.get('criterion'), r.get('label'))
            if k in seen:
                errors.append(f'plan: "{r.get("label")}" is in both {seen[k]} and {w["id"]}')
            seen[k] = w['id']
    for i in sorted({i for i in plan_ids if plan_ids.count(i) > 1}):
        errors.append(f'plan id {i} is used twice')
    if d.get('plan'):
        for c in d['criteria']:
            for it in c['items']:
                if it['state'] != 'done' and (c['id'], it['label']) not in seen:
                    warnings.append(f'open item {it["id"]} "{it["label"]}" is in no workstream')
    return errors, warnings


class Renderer:
    def __init__(self, data):
        self.d = data
        self.tasks = data.get('tasks', {})

    def chip(self, tid):
        t = self.tasks.get(tid)
        if not t:
            return f'<span class="t"><b>{esc(tid)}</b></span>'
        return f'<a class="t" data-task="{esc(tid)}" href="{esc(blob(t["file"]))}" target="_blank" rel="noopener"><b>{esc(tid)}</b>{esc(t["title"])}</a>'

    def chips(self, ids):
        return ' '.join(self.chip(i) for i in (ids or []))

    @staticmethod
    def evidence(ev):
        out = []
        for tok in (s.strip() for s in str(ev or '').split(';')):
            if not tok:
                continue
            m = re.match(r'^PR #(\d+)$', tok)
            if m:
                out.append(f'<a href="{REPO}/pull/{m[1]}" target="_blank" rel="noopener">PR #{m[1]}</a>')
                continue
            m = re.match(r'^([\w.-]+(?:/[\w.-]+)*/?)(?::(\d+))?$', tok)
            if m and ('/' in m[1] or '.' in m[1]):
                segs = m[1].rstrip('/').split('/')
                name = segs[-1]
                if '.' not in name and len(segs) > 1:
                    name = '/'.join(segs[-2:])
                if m[1].endswith('/'):
                    name += '/'
                href = blob(m[1], '#L' + m[2] if m[2] else '')
                label = name + (':' + m[2] if m[2] else '')
                out.append(f'<a href="{esc(href)}" title="{esc(m[1])}" target="_blank" rel="noopener">{esc(label)}</a>')
                continue
            out.append(esc(tok))
        return ' · '.join(out)

    def step_li(self, s):
        return f'<li>{owner(s["owner"])}{esc(s["text"])}{" " + self.chip(s["task"]) if s.get("task") else ""}</li>'

    def board(self):
        d = self.d
        C = d['criteria']
        score = sum(c['score_now'] for c in C)
        target = sum(c['score_target'] for c in C)
        mx = 5 * len(C)
        top = d['readiness']['top_mark']
        allc = counts([i for c in C for i in c['items']])
        n_items = sum(len(c['items']) for c in C)
        all_pct = pct_of(allc['done'], allc['partial'], n_items)
        ix = index(d)
        ws = ws_of(d, ix)
        P = d.get('plan') or []

        def pcs(n):
            return num(math.floor(1000 * n / mx + 0.5) / 10)
        st = d['phase']['stations']
        h = '<section class="ov" aria-labelledby="ov-h"><h2 id="ov-h" class="vh">State of the project</h2>'
        h += f'<p class="lead"><b>{esc(d["phase"]["label"])}</b>{esc(d["phase"]["summary"])}</p>'
        h += f'<p class="upd">Updated {esc(fmt_utc(d["updated"]))} · times are local, +04:00</p>'
        h += f'<ol class="line" style="--n:{len(st)}" aria-label="Phases">' + ''.join(
            f'<li class="{esc(s["state"])}"{" aria-current=" + chr(34) + "step" + chr(34) if s["state"] == "now" else ""}>'
            f'<a class="so" href="{"#where" if s["state"] == "done" else "#plan"}" data-pop="st:{i}"><b>{esc(s["label"])}</b><small>{esc(s["when"])}</small></a></li>'
            for i, s in enumerate(st)) + '</ol>'
        h += f'<div class="tiles"><div class="tile score ramp" style="--p:{pcs(score)}"><p class="gh">Readiness</p>'
        h += f'<p class="big"><a class="tlink" href="#criteria">{score}<span class="u">/{mx} now</span> <span class="u" aria-hidden="true">→</span> {target}<span class="u">/{mx} target</span></a></p>'
        h += f'<span class="sbar" aria-hidden="true"><i class="fill" style="width:{pcs(score)}%"></i><i class="mk" style="left:{pcs(target)}%"></i><i class="mk tm" style="left:{pcs(top)}%"></i></span>'
        short = f'target is {top - target} short of the top mark' if target < top else 'target reaches the top mark'
        h += f'<p class="tn"><span class="key" aria-hidden="true"></span>target {target} &nbsp;<span class="key tm" aria-hidden="true"></span>top mark {top} · {short}</p>'

        def fs(s):
            return f'<a class="fs" href="#criteria" data-filter="{s}">{icon(s)}{allc[s]}<span class="vh"> {s}</span></a>'
        h += f'<p class="tn">Evidence checklist {all_pct}%: {fs("done")} {fs("partial")} {fs("missing")}</p></div>'
        for i, c in enumerate(d['countdowns']):
            h += f'<div class="tile cd" data-at="{esc(c["at"])}" data-pop="cd:{i}"><p class="gh"><span class="cdl">{esc(c["label"])}</span></p><p class="big"><span class="cdv">{esc(fmt_local(c["at"]))}</span></p><p class="tn"><span class="cdd"></span>{esc(c["detail"])}</p></div>'
        h += '</div><div class="nnb">'

        def io(x, k, i):
            return f'<a class="io" href="{first_href(ix, x.get("closes"))}" data-pop="{k}:{i}">{esc(x["text"])}</a>'
        h += f'<section class="col now"><h3 class="gh">Now<span class="c">{len(d["now"])}</span></h3><ul class="items">' + ''.join(
            f'<li data-own="{esc(x["owner"])}">{io(x, "now", i)}<span class="mt">{owner(x["owner"])}{esc(x["state"])} {self.chips(x["tasks"])}</span></li>' for i, x in enumerate(d['now'])) + '</ul></section>'
        n_shown = d.get('next_shown') or 5
        rest = max(0, len(d['next']) - n_shown)
        h += f'<section class="col next"><h3 class="gh">Next<span class="c">{len(d["next"])}</span></h3><ul class="items">' + ''.join(
            f'<li data-own="{esc(x["owner"])}"{" class=" + chr(34) + "xtra" + chr(34) if i >= n_shown else ""}>{io(x, "next", i)}<span class="mt">{owner(x["owner"])}{esc(x["when"])} {self.chips(x["tasks"])}</span></li>'
            for i, x in enumerate(d['next'])) + '</ul>'
        h += (f'<a class="more" href="#where">+{rest} more, in order, under Where we are</a>' if rest > 0 else '') + '</section>'
        h += f'<section class="col need"><h3 class="gh">Needs a person<span class="c">{len(d["blocked"])}</span></h3><ul class="items">' + ''.join(
            f'<li data-own="{esc(x["owner"])}">{io(x, "need", i)}<span class="mt">{owner(x["owner"])}waits on {esc(x["waits_on"])} {self.chips(x["tasks"])}</span></li>' for i, x in enumerate(d['blocked'])) + '</ul></section>'
        h += "</div><p class=\"hint\">Click an item, a phase or a countdown for details and the checklist items it closes. Click a name to show only that person's items.</p></section>"
        # where we are
        people = list(d['per_person'].keys())
        groups = []
        for x in d['done']:
            g = next((g for g in groups if g['name'] == x['group']), None)
            if not g:
                g = {'name': x['group'], 'items': []}
                groups.append(g)
            g['items'].append(x)
        h += f'<details class="sec" id="where"><summary><h2>Where we are</h2><span class="cnt">Done {len(d["done"])} · Now {len(d["now"])} · Next {len(d["next"])} · {len(people)} people</span></summary><div class="where">'
        h += '<section class="wc"><h3 class="gh">Done</h3>' + ''.join(
            f'<div class="grp"><h4>{esc(g["name"])}</h4><ul class="dl">' + ''.join(
                f'<li>{icon("done")}<span>{esc(x["text"])}' + (f' <a class="pr" href="{REPO}/pull/{x["pr"]}" target="_blank" rel="noopener">#{x["pr"]}</a>' if x.get('pr') else '') + '</span></li>'
                for x in g['items']) + '</ul></div>' for g in groups) + '</section>'
        h += '<section class="wc"><h3 class="gh">Now</h3><ol class="tl-o">' + ''.join(
            f'<li data-own="{esc(x["owner"])}"><span class="w">now</span><span>{esc(x["text"])}</span><span class="mt">{owner(x["owner"])}{esc(x["state"])} {self.chips(x["tasks"])}</span></li>' for x in d['now']) + '</ol>'
        h += '<h3 class="gh">Next, in order</h3><ol class="tl-o">' + ''.join(
            f'<li data-own="{esc(x["owner"])}"><span class="w">{esc(x["when"])}</span><span>{esc(x["text"])}</span><span class="mt">{owner(x["owner"])}{self.chips(x["tasks"])}</span></li>' for x in d['next']) + '</ol></section>'
        h += '<section class="wc pp"><h3 class="gh">Per person</h3>' + ''.join(
            f'<div class="card" data-own="{esc(n)}"><h4>{owner(n)}</h4><ul>' + ''.join(
                f'<li>{esc(x["text"])}<span class="mt">{esc(x["when"]) + " " if x.get("when") else ""}{self.chips(x["tasks"])}</span></li>' for x in d['per_person'][n]) + '</ul></div>'
            for n in people) + f'<p class="note">{esc(d["per_person_note"])}</p></section>'
        h += '</div></details>'
        # criteria
        h += '<section id="criteria" aria-labelledby="crit-h"><h2 id="crit-h">Readiness by criterion</h2>'
        plan_link = '; <a href="#plan">Path to 100%</a> shows who closes the rest, and when' if P else ''
        h += f'<p class="sub">Graders score eight criteria, 0 to 5 each; {top} of {mx} earns the top mark. Click a criterion for its checklist and the steps that close each gap{plan_link}.</p>'

        def lf(s):
            return f'<a class="fs" href="#criteria" data-filter="{s}">{icon(s)}{s}</a>'
        h += f'<p class="legend">{lf("done")}{lf("partial")}{lf("missing")}<span>Percent = round(100 × (done + ½ partial) ÷ items): readiness of evidence, not awarded points. Assessed {esc(fmt_utc(d["readiness"]["assessed"]))}. {esc(d["readiness"]["note"])}</span></p>'
        h += '<div class="focus"><h3 class="gh">What moves the score most</h3><ol>'
        for f in d['focus']:
            ids = list(dict.fromkeys(s['task'] for s in f['steps'] if s.get('task')))
            crit = ', '.join(f'<a href="#c{i}">{i}</a>' for i in f['criteria'])
            due = ' · by ' + esc(fmt_short(f['due'])) if f.get('due') else ''
            h += f'<li>{esc(f["label"])}<span class="mt"><span>criteria {crit}{due}</span> {self.chips(ids)}</span></li>'
        h += '</ol></div>'
        for g in d['goals']:
            h += f'<h3 class="gg">{esc(g["name"])}<span>{esc(g["detail"])}</span></h3>'
            for cid in g['criteria']:
                c = next((x for x in C if x['id'] == cid), None)
                if not c:
                    continue
                k = counts(c['items'])
                p = pct_of(k['done'], k['partial'], len(c['items']))
                h += f'<details class="cr ramp" id="c{c["id"]}" style="--p:{p}"><summary><span class="n">{c["id"]}</span><span class="ti">{esc(c["title"])}</span><span class="bar" aria-hidden="true"><i></i></span><span class="pct">{p}%</span>'
                h += f'<span class="sc"><span class="vh">score now </span><b>{c["score_now"]}</b><span aria-hidden="true">→</span><span class="vh">, target </span>{c["score_target"]}<span class="u">/5</span></span>'
                h += f'<span class="ty"><span>{icon("done")}{k["done"]}<span class="vh"> done</span></span><span>{icon("partial")}{k["partial"]}<span class="vh"> partial</span></span><span>{icon("missing")}{k["missing"]}<span class="vh"> missing</span></span></span></summary>'
                h += f'<div class="cb"><p><b>Graders check:</b> {esc(c["checks"])}</p><p><b>Now {c["score_now"]}/5:</b> {esc(c["score_now_reason"])} <b>Target {c["score_target"]}/5:</b> {esc(c["score_target_reason"])}</p><ul class="ck">'
                for it in c['items']:
                    w = ws.get(it['id'])
                    step_owners = [s['owner'] for s in it.get('steps') or []] if it['state'] != 'done' else []
                    own = ' '.join(dict.fromkeys(step_owners + (list(w[1]) if w else [])))
                    data_ws = f' data-ws="{esc(w[0]["id"])}"' if w else ''
                    h += f'<li class="it-{esc(it["state"])}" id="{dom_id(it["id"])}" data-own="{esc(own)}"{data_ws}>{icon(it["state"])}<div><span class="vh">{STATE.get(it["state"]) or esc(it["state"])}: </span><span class="lb">{esc(it["label"])}</span>'
                    if it.get('due') and it['state'] != 'done':
                        h += f'<span class="due">by {esc(fmt_short(it["due"]))}</span>'
                    if w:
                        h += f'<a class="wtag" href="#{esc(w[0]["id"].lower())}" title="Path to 100%: {esc(w[0]["id"])}, {esc(w[0]["title"])}">{esc(w[0]["id"])}</a>'
                    if it.get('note'):
                        h += f'<p class="nt">{esc(it["note"])}</p>'
                    if it['state'] != 'done' and it.get('steps'):
                        h += '<ol class="steps">' + ''.join(self.step_li(s) for s in it['steps']) + '</ol>'
                    h += f'<span class="ev">{self.evidence(it.get("evidence"))}</span></div></li>'
                h += f'</ul><p><b>What a 5 needs:</b> {esc(c["five_needs"])}</p><p><b>Tasks:</b> {self.chips(c["tasks"])}</p></div></details>'
        h += '</section>'
        # path to 100%
        if P:
            h += '<section id="plan" aria-labelledby="plan-h"><h2 id="plan-h">Path to 100%</h2>'
            h += f'<p class="sub">{allc["partial"] + allc["missing"]} open checklist items in {len(P)} workstreams. Open one for its items; each links to its place in the checklist above, where it carries the same tag.</p>'
            if d.get('plan_note'):
                h += f'<p class="legend"><span>{esc(d["plan_note"])}</span></p>'
            h += '<div class="wsl">'
            for w in P:
                xs = ws_items(w, ix)
                closed = sum(1 for _, (_, it) in xs if it['state'] == 'done')
                h += f'<details class="ws" id="{esc(w["id"].lower())}" data-own="{esc(" ".join(w.get("people") or []))}"><summary><span class="wn">{esc(w["id"])}</span><span class="ti">{esc(w["title"])}</span><span class="wo">{esc(w["owner"])}</span>{pips([it for _, (_, it) in xs])}<span class="wct"><b>{closed}</b>/{len(xs)} closed</span></summary>'
                detail = f'<p>{esc(w["detail"])}</p>' if w.get('detail') else ''
                h += f'<div class="wb"><p class="mt">{"".join(owner(o) for o in w.get("people") or [])}<span>{esc(w["when"])}</span></p>{detail}<ul class="wi">'
                for r, (c, it) in xs:
                    extra = ''
                    if r.get('who') or r.get('note'):
                        extra = '<span class="mt">' + ''.join(owner(o) for o in r.get('who') or []) + (f'<span>{esc(r["note"])}</span>' if r.get('note') else '') + '</span>'
                    h += f'<li>{icon(it["state"])}<div><span class="vh">{STATE.get(it["state"]) or esc(it["state"])}: </span><a class="cj" href="#{dom_id(it["id"])}">{c["id"]} · {esc(it["label"])}</a>{extra}</div></li>'
                h += f'</ul><a class="show" href="#criteria" data-filter-ws="{esc(w["id"])}">Show these {len(xs)} in the checklist</a></div></details>'
            h += '</div></section>'
        return h

    def limits(self):
        L = self.d['limits']
        by = {}
        for l in L:
            by[l['state']] = by.get(l['state'], 0) + 1
        summary = ' · '.join(f'{v} {esc(LSTATE.get(k, k).lower())}' for k, v in by.items())
        h = f'<details class="sec ref" id="limits"><summary><h3>Known limits</h3><span class="cnt">{len(L)} · {summary}</span></summary><ul class="lims">'
        for l in L:
            h += f'<li><details id="limit-{esc(l["id"])}"><summary><span class="rk">{l["rank"]}</span><span class="ti">{esc(l["title"])}</span><span class="state st-{esc(l["state"])}">{esc(LSTATE.get(l["state"], l["state"]))}</span>'
            h += (f'<span class="eff">{esc(l["effort"])}</span>' if l.get('effort') else '') + '</summary>'
            plan = ''
            if l.get('plan'):
                plan = '<p><b>Plan:</b></p><ol>' + ''.join(f'<li>{esc(s)}</li>' for s in l['plan']) + '</ol>'
            h += f'<div class="lb2"><p><b>Today:</b> {esc(l["today"])}</p><p><b>Recommendation:</b> {esc(l["recommendation"])}</p>{plan}</div></details>'
            links = ''.join(f'<a class="t" href="{esc(k["href"])}" target="_blank" rel="noopener">{esc(k["text"])}</a>' for k in l.get('links') or [])
            h += f'<span class="chips">{self.chips(l.get("tasks"))}{links}</span></li>'
        return h + '</ul></details>'

    def data_json(self):
        """The part of status.json the panels read, so they work when the fetch fails."""
        d = self.d
        sub = {k: d[k] for k in ('updated', 'phase', 'countdowns', 'now', 'next', 'blocked', 'done', 'plan', 'tasks') if k in d}
        sub['criteria'] = [{'id': c['id'], 'title': c['title'], 'items': [{'id': i['id'], 'label': i['label'], 'state': i['state']} for i in c['items']]} for c in d['criteria']]
        body = json.dumps(sub, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
        return f'<script type="application/json" id="board-data">{body}</script>'


def bake(html, data):
    r = Renderer(data)
    blocks = {'board': r.board(), 'limits': r.limits(), 'data': r.data_json()}
    for name, body in blocks.items():
        pattern = re.compile(r'(<!-- bake:%s -->).*?(<!-- /bake:%s -->)' % (name, name), re.S)
        if not pattern.search(html):
            raise SystemExit(f'marker bake:{name} not found in index.html')
        html = pattern.sub(lambda m: m.group(1) + '\n' + body + '\n' + m.group(2), html, count=1)
    return html


def main():
    index_html = DOCS / 'index.html'
    data = json.loads((DOCS / 'status.json').read_text(encoding='utf-8'))
    errors, warnings = validate(data)
    for w in warnings:
        print('warning:', w)
    if errors:
        for e in errors:
            print('error:', e)
        print(f'{len(errors)} broken reference(s) in status.json; nothing baked')
        return 1
    old = index_html.read_text(encoding='utf-8')
    new = bake(old, data)
    if '--check' in sys.argv:
        if new != old:
            print('index.html is out of date with status.json: run python3 docs/board/bake.py')
            return 1
        print('index.html matches status.json; checklist references resolve')
        return 0
    if new != old:
        index_html.write_text(new, encoding='utf-8')
        print('baked status.json into index.html')
    else:
        print('index.html already up to date')
    return 0


if __name__ == '__main__':
    sys.exit(main())

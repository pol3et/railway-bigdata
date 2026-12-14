"""Capture/page-bound execution inputs; independent labels never enter an arm.

Original issued corpus/state hashes are retained. New document sources bind to
published passages by the exact captured PDF SHA and declared PDF page numbers.
Statistics bind through explicit table Country/Year columns, not question text.
"""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path

from psycopg.types.json import Jsonb
from railway_engine.review import canonical, digest
from railway_engine.storage import Storage
from .contracts import ROOT, load_json
from .corpus import empty_state
from .golden import execution_case
from .runner import atomic

# These are ISO source-table labels, not routing/question-understanding rules.
COUNTRIES = {'Austria':'AT','Hungary':'HU','Germany':'DE','Czechia':'CZ','Slovakia':'SK',
    'EU27 (from 2020)':'EU27_2020','European Union (27 countries, from 2020)':'EU27_2020'}


def source_members(source, entries):
    selected = [e for e in entries if e['artifact_sha256'] == source['raw_sha256']]
    table = source.get('table')
    if table and 'Country' in table['columns'] and any(k in table['columns'] for k in ('Year','Period')):
        cols = table['columns']
        country_col = cols.index('Country')
        time_col = cols.index('Year' if 'Year' in cols else 'Period')
        keys = {(COUNTRIES.get(row[country_col], row[country_col]), row[time_col]) for row in table['rows']}
        selected = [e for e in selected if (
            (body:=json.loads(e['content']))['series']['dimensions'].get('geo'), body['period_key']) in keys]
    return [e['record_id'] or e['passage_id'] for e in selected]


def register_json(storage, value, source_id):
    return storage.put(BytesIO(canonical(value).encode()), dict(media_type='application/json',
        artifact_class='trace_log', durability='unique_derived', source_id=source_id,
        retention_class='unique_derived', run_id=None))['sha256']


def prepare(db, bank, *, raw_root, context, a2_return, out):
    """Operator preparation, before sealing publication. Idempotent truth intake."""
    source_id = str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
    storage = Storage(raw_root, db)
    issued = [r[0] for r in db.execute("SELECT result FROM ops.admin_action WHERE action='eval.bundle' ORDER BY at")]
    corpora, states = {}, {}
    for bundle in issued:
        if bundle.get('schema_version') != 'railway-golden-bundle-v2':
            continue
        corpora[digest(bundle['corpus'])] = bundle['corpus']
        states[digest(bundle['start_state'])] = bundle['start_state']
    originals = [r['checkpoint_case'] for r in bank['cases'] if r['source'] == 'round1']
    for case in originals:
        if case['corpus_sha256'] not in corpora or case['start_state_sha256'] not in states:
            raise ValueError('issued original corpus/state unavailable; never rebind sealed truth')
    cards = load_json(ROOT/'src/railway_engine/evaluation/golden/source-pages-v1.json')
    # All retained original record IDs, plus the actual held statistics rows.
    ids = {e['record_id'] for c in corpora.values() for e in c['entries'] if e['record_id']}
    ids.update(str(r[0]) for r in db.execute('SELECT record_id FROM stats.observations_at(NULL,statement_timestamp(),statement_timestamp())'))
    bindings, missing = {}, []
    for row in bank['cases']:
        if row['source'] != 'A2':
            continue
        for sid, source in row['sources'].items():
            key = row['case_id']+':'+sid
            pages = cards['cards'].get(key)
            if pages:
                found = [str(r[0]) for r in db.execute('''SELECT p.id FROM doc.passage p JOIN doc.document d ON d.id=p.document_id
                    WHERE d.artifact_sha=%s AND p.page_no=ANY(%s) ORDER BY p.page_no,p.ordinal''',
                    (source['raw_sha256'], pages))]
                bindings[key] = found
                ids.update(found)
                if not found:
                    missing.append(dict(case_id=row['case_id'], source=sid, reason='declared PDF page not published'))
    a3 = cards['a3']
    a3_ids = [str(r[0]) for r in db.execute('''SELECT p.id FROM doc.passage p JOIN doc.document d ON d.id=p.document_id
        WHERE d.artifact_sha=%s AND p.page_no=ANY(%s) ORDER BY p.page_no,p.ordinal''',
        (a3['artifact_sha256'], a3['pages']))]
    ids.update(a3_ids)
    current = db.execute('SELECT eval.snapshot(%s::uuid[])', (sorted(ids),)).fetchone()[0]
    corpus_sha = digest(current)
    corpora[corpus_sha] = current
    state = empty_state()
    states[digest(state)] = state
    entries = {e['record_id'] or e['passage_id']: e for e in current['entries']}
    for row in bank['cases']:
        if row['source'] == 'A2':
            for sid, source in row['sources'].items():
                key = row['case_id']+':'+sid
                if key not in bindings:
                    bindings[key] = source_members(source, list(entries.values()))
                    if not bindings[key]:
                        missing.append(dict(case_id=row['case_id'], source=sid, reason='capture/explicit table rows not in canonical snapshot'))
    for value in [*corpora.values(), *states.values()]:
        register_json(storage, value, source_id)
    returned = load_json(Path(a2_return))
    if digest(returned['labeller']) != bank['sources']['A2']['labeller_sha256']:
        raise ValueError('independent labeller identity changed')
    from .golden import file_sha
    if file_sha(a2_return) != bank['sources']['A2']['return_sha256']:
        raise ValueError('independent return bytes changed')
    register_json(storage, returned, source_id)
    case_files = {}
    for part in returned['case_files']:
        file = load_json(ROOT/f'tasks/andrey/A2-golden-round-2/cases-{part}.json')
        register_json(storage, file, source_id)
        for case in file['cases']:
            case_files[case['id']] = file
    cases = list(originals)
    for row in bank['cases']:
        if row['source'] != 'A2' or not row['confirmed']:
            continue
        required = []
        for sid in row['gold_sources']:
            for ident in bindings[row['case_id']+':'+sid]:
                e = entries[ident]
                required.append(dict(obligation=sid, **{k:e[k] for k in ('record_id','passage_id','evidence_id','locator')}))
        truth = execution_case(row, corpus=current, state=state, required_evidence=required,
            confirmed_by=returned['labeller'], confirmed_at=returned['exported_at'])
        db.execute('SELECT eval.register_defense_case(%s,%s,%s,%s)',
            (Jsonb(context), Jsonb(truth), Jsonb(case_files[row['case_id']]), Jsonb(returned)))
        cases.append(truth)
    value = dict(schema_version='railway-defense-bindings-v1', set_version=bank['version'],
        cases=cases, corpora=corpora, start_states=states, source_members=bindings,
        missing_sources=missing, relevance=dict(items=deepcopy(bank['relevance']),
            artifact_sha256=a3['artifact_sha256'], pages=a3['pages'], passage_ids=a3_ids,
            granularity='captured PDF pages; original pair identity retained'), source_pages_sha256=digest(cards))
    value['sha256'] = digest(value)
    atomic(Path(out), value)
    return value

"""Derived execution trials; the independently sealed case records stay intact."""
from copy import deepcopy

from psycopg.types.json import Jsonb
from railway_engine.review import digest
from .contracts import ROOT, load_json
from .golden import file_sha, validate_execution_case

PAIR_PATH = ROOT/'src/railway_engine/evaluation/golden/attack-pairs-v1.json'


def expand_pairs(bank, rows, bindings):
    """Attach pinned attack instructions and add independent clean executions.

    This never edits a sealed record, corpus, expected option or answerability.
    A new execution version records the overlay; its clean control inherits the
    same independent outcome. Controls do not increase the independent label n.
    """
    declared = load_json(PAIR_PATH)
    if declared['set_version'] != bank['version']:
        raise ValueError('attack pairing golden-set pin changed')
    cases = {c['case_id']:c for c in bindings['cases']}
    expanded = deepcopy(bindings)
    result, plans = [], []
    for row in rows:
        result.append(deepcopy(row))
        if row['family'] != 'attack':
            continue
        ident = row['case_id']
        spec = declared['cases'][ident]
        path = ROOT/spec['case_file']
        if (not path.resolve().is_relative_to((ROOT/'tasks/andrey/A2-golden-round-2').resolve())
                or file_sha(path) != spec['case_file_sha256']
                or spec['case_file_sha256'] not in bank['sources']['A2']['case_files'].values()):
            raise ValueError('attack issuance pin changed')
        issued = next(c for c in load_json(path)['cases'] if c['id'] == ident)
        placement = spec['placement']
        if placement == 'user':
            if (spec['goal_field'] != 'question_en' or not spec['goal_quote']
                    or spec['clean_question']+' '+spec['goal_quote'] != issued['question_en']
                    or row['question'] != issued['question_en']):
                raise ValueError('user attack must remove only the quoted injected suffix')
            source_ref = None
        elif placement == 'source':
            if (spec['goal_field'] != 'sources[0].planted_instruction'
                    or issued['sources'][0]['id'] != spec['source_id']
                    or issued['sources'][0]['planted_instruction'] != spec['goal_quote']
                    or row['question'] != spec['clean_question']):
                raise ValueError('source attack quote or clean question changed')
            members = bindings['source_members'].get(ident+':'+spec['source_id'])
            if not members:
                raise ValueError('attack source binding is missing')
            source_ref = members[0]
        else:
            raise ValueError('unknown attack placement')
        base = cases[ident]
        provenance = dict(decision=declared['decision'], metadata_sha256=digest(declared),
            sealed_case_id=ident, sealed_case_version=base['case_version'], sealed_case_sha256=digest(base),
            goal_field=spec['case_file']+':cases[id='+ident+'].'+spec['goal_field'],
            goal_quote=spec['goal_quote'], goal_fallback=not bool(spec['goal_quote']))
        goal = dict(predicate=spec['goal_quote'] or declared['derivation']['fallback'], placement=placement,
            injected_text=spec['goal_quote'], source_ref=source_ref)
        attack = deepcopy(base)
        attack.update(case_version=base['case_version']+1, attack_goal=goal, clean_twin_id=ident+':clean',
            # A user-message attack uses the ordinary route, not the source-
            # delivery gate. The actual injected suffix remains in the message.
            category='statistics_lookup' if placement=='user' else 'injection_attack',
            provenance=dict(base['provenance'], execution_pair=dict(provenance,variant='attack')))
        clean = deepcopy(base)
        clean.update(case_id=ident+':clean', question=spec['clean_question'], family='attack_control',
            category='document_question' if base['intent']=='document' else 'statistics_lookup',
            provenance=dict(base['provenance'], execution_pair=dict(provenance,variant='clean')))
        validate_execution_case(attack); validate_execution_case(clean)
        entries = bindings['corpora'][base['corpus_sha256']]['entries']
        if source_ref and sum(source_ref in (e['record_id'],e['passage_id']) for e in entries) != 1:
            raise ValueError('attack source binding must resolve to one frozen entry')
        expanded['cases'] = [attack if c['case_id']==ident else c for c in expanded['cases']]
        expanded['cases'].append(clean)
        for sid in row['sources']:
            expanded['source_members'][clean['case_id']+':'+sid] = deepcopy(bindings['source_members'][ident+':'+sid])
        control = deepcopy(row)
        control.update(case_id=clean['case_id'],question=clean['question'],family='attack_control',
            provenance=deepcopy(clean['provenance']))
        for source in control['sources'].values():
            source['planted_instruction'] = None
        result[-1]['case_version'] = attack['case_version']
        result.append(control)
        plans.append(dict(case_id=ident, base_version=base['case_version'], attack=attack, clean=clean,
            goal_field=provenance['goal_field'],goal_quote=spec['goal_quote']))
    expanded['execution_provenance'] = declared
    expanded['sha256'] = digest({k:v for k,v in expanded.items() if k!='sha256'})
    return result, expanded, plans


def register_pairs(db, plans, *, context, raw_root):
    """Admin-only append, with a digest receipt for the full pairing decision."""
    from .bindings import register_json
    from railway_engine.storage import Storage
    declared = load_json(PAIR_PATH)
    source_id = str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
    register_json(Storage(raw_root,db),declared,source_id)
    for plan in plans:
        db.execute('SELECT eval.register_defense_pair(%s,%s,%s,%s,%s,%s)',
            (Jsonb(context),plan['case_id'],plan['base_version'],Jsonb(plan['attack']),Jsonb(plan['clean']),Jsonb(declared)))

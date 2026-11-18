"""Reviewed start-page copy and deterministic proofs; never a prose router."""
from copy import deepcopy
import json
import logging
from pathlib import Path

from jsonschema import ValidationError

from railway_engine.ask.compile import CompileError, compile_ask
from railway_engine.catalogue import Catalogue, CatalogueError
from railway_engine.rules import SkillPolicy
from railway_engine.runtime.routing.model import RoutingFacts, eligible_skills, route_name

ROOT = Path(__file__).resolve().parents[4]
LOG = logging.getLogger(__name__)
KINDS = {'compare', 'rank', 'change', 'gaps', 'quarters', 'documents', 'project', 'web'}


def load_config():
    return json.loads((ROOT / 'config/start-examples.json').read_text())


def compile_proofs(item, snapshot, registry):
    """Compile declared scopes with the active operation policy and exact binding.

    The trusted origins come from this checked-in config, not a client payload.
    These proofs only gate advertising. Sending the text still uses model routing.
    """
    cat = Catalogue(snapshot)
    plans = []
    for proof in item['proofs']:
        skill = registry.active['statistics']
        policy = SkillPolicy(skill.id, skill.version, skill.operations, skill.rules, skill.digest)
        binding = cat._binding(proof['binding'])
        ask = deepcopy(proof['ask'])
        origin = {'context': 'start.example'}
        ask['publisher'] = {'id': binding['publisher_id'], 'from': origin}
        context = [binding['publisher_id'], ask['frequency']['value'],
                   ask['period']['from'] + '/' + ask['period']['to'],
                   *(m['metric'] for m in ask['measures']), *(g['id'] for g in ask['geos'])]
        if ask['geo_set']:
            context.append(ask['geo_set']['id'])
        plan = compile_ask(ask, snapshot, question=item['text'], skill=policy,
                           trusted_context={'start.example': context}, _options=False)
        if (any(s['binding_id'] != binding['binding_key'] for s in plan.sources)
                or len(plan.geos) < proof['min_geos'] or plan.coverage['observed'] == 0):
            raise ValueError('Example scope is not held')
        if not proof['allow_gaps'] and plan.coverage['missing']:
            raise ValueError('Example needs complete observations')
        # A partial published cell is not proof of a complete requested value.
        for source in plan.sources:
            ids = {s['id'] for s in cat._series(cat._binding(source['binding_id']))
                   if s['dimensions'][binding['dimension_map']['geo']] in source['geos']}
            if any(o['series_id'] in ids and source['period_from'] <= o['period_key'] <= source['period_to']
                   and 'partial' in o.get('cell_flags', []) for o in snapshot['observations']):
                raise ValueError('Example contains partial cells')
        plans.append(plan)
    return plans


def checked_examples(snapshot, registry, inventory, *, config=None):
    try:
        config = load_config() if config is None else config
        items = config['items']
        if (config['schema'] != 'start-examples/1' or not 6 <= len(items) <= 8
                or len({i['id'] for i in items}) != len(items)
                or len({i['text'] for i in items}) != len(items)
                or any(i['kind'] not in KINDS for i in items)):
            raise ValueError('Invalid start-example catalogue')
    except (OSError, ValueError, KeyError, TypeError):
        LOG.warning('Start examples unavailable: invalid configuration')
        return []
    evidence = set()
    if any(o['has_value'] for o in snapshot['observations']): evidence.add('statistics')
    if inventory['document_count']: evidence.add('documents')
    facts = RoutingFacts(evidence=frozenset(evidence), model=frozenset({'named_tools', 'forced_plan'}))
    eligible = {s.id for s in eligible_skills(registry, facts)}
    result = []
    for item in items:
        try:
            if item['skill'] not in eligible or route_name(item['skill']) != item['route']:
                continue
            required = item['requires']
            if not set(required.get('skills', [])) <= registry.active.keys(): continue
            if required.get('documents') and not inventory['document_count']: continue
            if 'project' in required and not any(
                    p['target_key'] == required['project'] and p['project_id'] in inventory['project_ids']
                    for p in snapshot.get('projects', [])):
                continue
            if item['skill'] in {'statistics', 'explain-change'} and not item['proofs']:
                raise ValueError('Statistical example has no proof')
            compile_proofs(item, snapshot, registry)
            result.append({k: item[k] for k in ('id', 'kind', 'text', 'shows', 'skill')})
        except (CompileError, CatalogueError, ValidationError, ValueError, KeyError, TypeError):
            LOG.info('Start example %s withheld: scope or skill proof unavailable', item.get('id', '?'))
    return result


def read_inventory(db):
    """Optional evidence is advertised only through the existing published views.

    Statistics-only deployments may lack the optional reader roles. Do not grant
    privileges, read base tables, or treat registered acquisition links as held.
    """
    documents, projects = db.execute("SELECT has_table_privilege(current_user,'agent_v.passages','SELECT'), "
                                    "has_table_privilege(current_user,'agent_v.money_flows','SELECT')").fetchone()
    count = db.execute('SELECT count(DISTINCT document_id) FROM agent_v.passages').fetchone()[0] if documents else 0
    ids = [str(r[0]) for r in db.execute('SELECT DISTINCT project_id FROM agent_v.money_flows WHERE project_id IS NOT NULL')] if projects else []
    return dict(document_count=count, project_ids=ids)

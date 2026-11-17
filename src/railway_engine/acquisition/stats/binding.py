"""Resolve retained profiles by digest, never a mutable dataset configuration."""
from psycopg.rows import tuple_row

from railway_engine.documents.publication.lineage import input_entry, input_manifest, config_digest

from .common import SchemaDrift
from . import registry
from .recipes import Recipe


def input_body(recipe, profile, captures):
    Recipe.from_config(recipe.config, profile)
    inputs = [input_entry(captures[r['item_key']]['sha256'], r['role'],
                          'sha256:' + captures[r['item_key']]['sha256'])
              for r in recipe.config['requests']]
    # A single metadata capture may supply several roles, but never duplicate entries.
    inputs = [dict(t) for t in dict.fromkeys(tuple(sorted(i.items())) for i in inputs)]
    return input_manifest(inputs, processor_key='acq.stats_parse@1',
                          processor_version=profile.processor_version, code_path=__file__,
                          settings=dict(dataset=profile.config['dataset'], source_id=recipe.config['source']['source_id'],
                                        profile_digest=profile.full_digest, profile=profile.config,
                                        acquisition_digest=recipe.full_digest, acquisition=recipe.config,
                                        base_config_digest=profile.config_digest),
                          pages=[], models=[], parents=[])


def profile_from_manifest(body, *, dataset=None):
    producer = body['recipe']
    settings = producer['settings']
    dataset = dataset or settings.get('dataset')
    if settings.get('dataset', dataset) != dataset:
        raise SchemaDrift('Dataset binding mismatch')
    if 'profile_digest' in settings or 'profile' in settings:
        profile = registry.Profile.from_config(settings['profile'])
        recipe = Recipe.from_config(settings['acquisition'], profile)
        if (profile.full_digest != settings['profile_digest'] or
                recipe.full_digest != settings['acquisition_digest'] or
                recipe.config['source']['source_id'] != settings['source_id'] or
                settings['base_config_digest'] != profile.config_digest):
            raise SchemaDrift('Retained profile/recipe digest mismatch')
        expected = {r['sha256'] for r in recipe.config['requests'] if r['role'] != 'data'}
        actual = {i['sha256'] for i in body['inputs'] if i['role'] in ('structure', 'codes')}
        if expected != actual:
            raise SchemaDrift('Retained metadata binding mismatch')
        data = [i['sha256'] for i in body['inputs'] if i['role'] == 'data']
        if len(data) != 1:
            raise SchemaDrift('Retained data binding mismatch')
        expected_inputs = {(r['sha256'] or data[0], r['role']) for r in recipe.config['requests']}
        if {(i['sha256'], i['role']) for i in body['inputs']} != expected_inputs:
            raise SchemaDrift('Retained request role/hash mismatch')
    else:
        # Historical manifests contain a locked v1 config digest (older imports
        # contain only a dataset). No revised profile can enter this fallback.
        identity = settings.get('base_config_digest', settings.get('config_digest'))
        profile = registry.PROFILES.by_digest(identity) if identity else registry.PROFILES.get(dataset)
        if not profile.compatibility:
            raise SchemaDrift('Legacy manifest requires an immutable compatibility profile')
    if (profile.config['dataset'] != dataset or producer['processor_key'] != 'acq.stats_parse@1'
            or producer['processor_version'] != profile.processor_version):
        raise SchemaDrift('Retained processor/profile binding mismatch')
    return profile


def manifest_body(db, sha):
    with db.cursor(row_factory=tuple_row) as cur:
        row = cur.execute("SELECT body FROM raw.manifest WHERE sha256=%s AND kind='input_manifest'", (sha,)).fetchone()
    if row is None:
        raise SchemaDrift('Input manifest missing')
    return row[0]


def job_profile(body, payload):
    profile = profile_from_manifest(body, dataset=payload['parser_id'])
    if (profile.processor_version != payload['parser_version'] or
            config_digest(profile.config_digest, payload['input_manifest_sha']) != payload['config_digest']):
        raise SchemaDrift('PARSER_CONFIGURATION_MISMATCH')
    settings = body['recipe']['settings']
    if settings.get('source_id', payload['source_id']) != payload['source_id']:
        raise SchemaDrift('Source/profile binding mismatch')
    return profile


def structure_bundle(store, body, profile, actor):
    if profile.compatibility and 'profile' not in body['recipe']['settings']:
        # v1 collection/group validation pins its historical metadata separately.
        return None
    bundle = {}
    for sha in profile.config['metadata_hashes']:
        with store.open(sha, {'purpose': 'statistics_metadata', 'actor_context': actor}) as stream:
            bundle[sha] = stream.read()
    return bundle

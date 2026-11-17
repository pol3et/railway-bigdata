"""Host-only capability; a successful ledger reservation grants dispatch."""
from railway_engine.calculations.contracts import validator


def validate_receipt(value):
    validator('schema/web-search.schema.json').validate(value)
    return value


def host_run():
    from railway_engine.skills.registry import default_registry
    from railway_engine.skills.run import SkillRun
    from railway_engine.skills.selection import Selection
    registry = default_registry()
    skill = registry.skills['web-search']
    m = skill.manifest
    limits = m['limits']
    if (m['schema_version'] != 'skill/2' or m['requires']['network'] != 'web'
            or m['requires']['model'] or m['tools']['allowed'] != ['web_search']
            or m['tools']['profile'] != 'web' or skill.operations != ('web_search',)
            or limits['role'] is not None or limits['model_calls'] or limits['output_tokens']
            or limits['tool_calls'] != 1 or not 0 < limits['deadline_s'] <= 20):
        raise ValueError('Invalid host-only web capability')
    return SkillRun(Selection(skill, registry.digest, 'web-search', 'direct', 'authorized-action'))

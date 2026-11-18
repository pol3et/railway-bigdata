"""Host-owned statistics limitations from typed eligibility and failure codes."""
from copy import deepcopy


def statistics_limitation(code, *, planning=False, unsupported=False):
    saved = ' Saved options do not need the model.'
    if code == 'NO_EVIDENCE':
        reason = 'unsupported_request' if unsupported else 'no_accepted_statistics'
        message = ('Statistics could not run for this unsupported request; no proposed alternative had usable held values.'
            if unsupported else 'No accepted statistics are available for this reading.')
    elif code == 'MODEL_UNQUALIFIED':
        reason = 'model_not_qualified'
        message = ('The model is not qualified for statistics planning.' if planning else
                   'The model is not qualified to run this analysis.') + saved
    elif code in ('MODEL_UNAVAILABLE', 'CONFIGURATION_MISSING', 'TOOL_UNAVAILABLE', 'STORAGE_UNAVAILABLE'):
        reason = 'service_unavailable'
        message = ('The analysis model is unavailable.' if code == 'MODEL_UNAVAILABLE' else
                   'The analysis service is not configured.' if code == 'CONFIGURATION_MISSING' else
                   'The statistics service is unavailable.') + saved
    elif code in ('UNSUPPORTED_FEATURE', 'UNSUPPORTED_REQUEST'):
        reason = 'unsupported_request'
        message = 'Statistics could not run because this request is not supported.'
    else:
        return None
    return dict(version='statistics-limitation/1', reason=reason, code=code, message=message)


def statistics_ineligibility(registry, facts):
    """Explain the registry requirements that excluded statistics, never the text."""
    from railway_engine.runtime.routing.model import eligible_skills
    if any(skill.id == 'statistics' for skill in eligible_skills(registry, facts)):
        return None
    skill = registry.active.get('statistics')
    if skill is None:
        return statistics_limitation('UNSUPPORTED_FEATURE')
    requires = skill.manifest['requires']
    if not set(requires['evidence']) <= facts.evidence:
        return statistics_limitation('NO_EVIDENCE')
    if not set(requires['model']) <= facts.model:
        return statistics_limitation('MODEL_UNQUALIFIED', planning=True)
    return statistics_limitation('UNSUPPORTED_FEATURE')


def limitation_answer(limitation, *, status='refused', widgets=()):
    return dict(status='refused' if status == 'failed' else status, reason=None, answer_type='refusal',
        claims=[], verdicts=[], coverage=[], widget_refs=deepcopy(list(widgets)), limitations=[],
        question=None, next_actions=[], limitation=deepcopy(limitation))

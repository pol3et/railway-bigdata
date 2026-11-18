"""Host-owned statistics limitations from typed eligibility and failure codes."""
from copy import deepcopy


def statistics_limitation(code, *, planning=False, unsupported=False):
    original_code = code
    code = code.split(':', 1)[0]
    saved = ' Saved options do not need the model.'
    stops = {
        'TIMEOUT': ('deadline_reached', 'The analysis reached its time limit. Retry, or narrow the question to fewer countries or periods.'),
        'BUDGET_REACHED': ('budget_reached', 'The turn reached its work or spending limit. Retry with a narrower question, or choose a saved option.'),
        'CANCELLED': ('cancelled', 'The analysis was cancelled. Any saved results remain available. Ask again to continue.'),
        'CHECK_FAILED': ('checks_failed', 'The proposed result failed its checks. Retry with a narrower question or choose a saved option.'),
        'INVALID_MODEL_OUTPUT': ('planning_failed', 'The model did not produce a valid plan. Retry or state the measure, countries and period explicitly.'),
        'PLANNING_FAILED': ('planning_failed', 'The proposed plan could not be validated. Try a narrower question or choose a saved option.'),
        'NO_VALID_OPTIONS': ('planning_failed', 'The proposed alternatives could not be validated. Try a narrower question with an explicit measure, country and period.'),
        'NO_PROGRESS': ('no_progress', 'Planning stopped because it was not making progress. Try a narrower question or choose a saved option.'),
        'USAGE_UNKNOWN': ('usage_unknown', 'Model usage could not be confirmed, so the turn stopped. Choose a saved option or retry after the service recovers.'),
        'STALE_VERSION': ('saved_reading_changed', 'The saved reading changed. Choose its current version and ask again.'),
        'UNAVAILABLE': ('saved_reading_changed', 'This saved reading or option is unavailable. Reopen the report and choose a current option.'),
    }
    if code in stops:
        reason, message = stops[code]
    elif code == 'NO_EVIDENCE' and planning:
        reason, message = stops['PLANNING_FAILED']
    elif code == 'NO_EVIDENCE':
        reason = 'unsupported_request' if unsupported else 'no_accepted_statistics'
        message = ('Statistics could not run for this unsupported request; no proposed alternative had usable held values.'
            if unsupported else 'No accepted statistics are available for this reading. Choose another measure or ask again after data is added.')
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
        message = 'Statistics could not run because this request is not supported. Choose a supported alternative or narrow the question.'
    else:
        return None
    return dict(version='statistics-limitation/2', reason=reason, code=original_code, message=message)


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
    return dict(status='refused' if status in ('failed', 'cancelled') else status, reason=None, answer_type='refusal',
        claims=[], verdicts=[], coverage=[], widget_refs=deepcopy(list(widgets)), limitations=[],
        question=None, next_actions=[], limitation=deepcopy(limitation))

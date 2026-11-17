"""The pre-E1 dispatch precedence, expressed as a closed ordered rule table.

No evidence fetch, classifier, eligibility reinterpretation, shadow pick or
trigger harness is introduced. Binders still run at their original boundaries.
"""
from dataclasses import dataclass, replace


def pending(request):
    from railway_engine.runtime.routing.document_checks import is_document_choice
    return bool(request['answer_to']) and not is_document_choice(request['message']['text'])


def undo(request):
    from railway_engine.runtime.routing.widget_edit import classify
    return classify(request['message']['text'], bool(request['selection'])) == 'undo'


def capability(request):
    from railway_engine.runtime.routing.capabilities import is_capability_question
    return is_capability_question(request['message']['text'])


def sources(request):
    from railway_engine.runtime.loop.sources import is_source_question
    return is_source_question(request['message']['text'])


def explanation(request):
    from railway_engine.runtime.routing.explain import is_explanation
    return is_explanation(request['message']['text'])


def edit(request):
    from railway_engine.runtime.routing.widget_edit import classify
    from railway_engine.runtime.routing.document_checks import is_document_choice
    # M34: selected free text is planned as a follow-up, a new Ask, or an
    # explicit wrong_skill switch. Typed continuations and undo precede this.
    if request['selection']:
        return is_document_choice(request['message']['text'])
    return bool(classify(request['message']['text'], False))


def document(request):
    from railway_engine.runtime.routing.document_checks import is_document_question
    return is_document_question(request['message']['text'])


def project(request):
    from railway_engine.runtime.routing.project_checks import is_project_question
    return is_project_question(request['message']['text'])


# Priority is intentionally fixed for the compatibility migration. In particular,
# a selected document choice still reaches edit, just as it did before E1.
RULES = (
    ('pending.answer', 'widget-edit', 'edit', 'pending', pending),
    ('widget.undo', 'widget-undo', 'edit', 'direct', undo),
    ('capabilities.question', 'capabilities', 'capability', 'rule', capability),
    ('sources.question', 'source-inspect', 'sources', 'direct', sources),
    ('explanation.change', 'explain-change', 'explanation', 'rule', explanation),
    ('widget.edit', 'widget-edit', 'edit', 'rule', edit),
    ('document.question', 'document-question', 'document', 'rule', document),
    ('project.question', 'project-finding', 'project', 'rule', project),
)
RULE_NAMES = frozenset([r[0] for r in RULES] + ['statistics.fallback', 'explanation.refusal'])


@dataclass(frozen=True)
class Selection:
    skill: object
    registry_digest: str
    route: str
    selected_by: str
    rule: str
    chain_index: int = 0

    def entry(self):
        return dict(skill_id=self.skill.id, skill_version=self.skill.version, skill_digest=self.skill.digest,
                    registry_digest=self.registry_digest, selected_by=self.selected_by, rule=self.rule,
                    shortlist=[], rule_margin=None, classifier_used=False, ambiguity=None,
                    decision='refuse' if self.route == 'unavailable' else 'proceed',
                    chain_index=self.chain_index, first_tool_seq=None, last_tool_seq=None)


def select(request, *, registry=None):
    from .registry import default_registry
    registry = registry or default_registry()
    for name, ident, route, selected_by, matches in RULES:
        if matches(request):
            if ident not in registry.active:
                return Selection(registry.skills['refusal'], registry.digest, 'unavailable', selected_by, name)
            return Selection(registry.skills[ident], registry.digest, route, selected_by, name)
    ident = 'stats-compare' if 'stats-compare' in registry.active else 'refusal'
    return Selection(registry.skills[ident], registry.digest, 'statistics' if ident == 'stats-compare' else 'unavailable', 'rule', 'statistics.fallback')


def statistics_skill(selection, scope, *, registry=None):
    from .registry import default_registry
    registry = registry or default_registry()
    ident = 'stats-lookup' if scope.recipe == 'lookup' else 'stats-compare'
    if ident not in registry.active: raise ValueError('Statistics skill is not active')
    return replace(selection, skill=registry.skills[ident])

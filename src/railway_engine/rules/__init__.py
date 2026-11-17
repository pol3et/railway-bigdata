"""Declarative rules over typed compiler facts."""
from .checks import CHECKS
from .registry import Registry, load_registry
from .types import EntityCollision, FieldIssue, MissingCell, PeriodCoverage, Repair, RuleContext, SkillPolicy, Violation


def evaluate(context: RuleContext, *, registry: Registry | None = None) -> list[Violation]:
    """Return violations and repair requests; never execute unchecked repairs."""
    if not isinstance(context, RuleContext):
        raise TypeError('Rule checks require a typed RuleContext')
    if context.stage not in {'plan', 'result', 'answer'}:
        raise ValueError('Unknown rule stage')
    registry = registry if registry is not None else load_registry()
    violations = []
    for rule in registry.rules:
        if rule.stage != context.stage:
            continue
        for finding in CHECKS[rule.check](context, rule.params):
            severity = rule.severity_by_operation.get(finding.operation, rule.severity)
            message = finding.detail if rule.check == 'allowed_operations' else rule.model_message
            violations.append(Violation(rule.id, severity, finding.path, message,
                                        rule.user_sentence, finding.detail, rule.repairs, rule.caveat, finding.facts))
    return violations

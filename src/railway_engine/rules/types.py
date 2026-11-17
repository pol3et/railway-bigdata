"""Facts prepared by the compiler; user questions never cross this boundary."""
from dataclasses import dataclass, field
from typing import Literal


EXECUTABLE_OPERATIONS = ('append', 'rescale.index_base', 'change.diff', 'change.pct',
                         'summary', 'select_point', 'rank', 'top_n')


@dataclass(frozen=True, slots=True)
class SkillPolicy:
    skill_id: str
    version: str
    operations: tuple[str, ...]
    rule_packs: tuple[str, ...]
    sha256: str


@dataclass(frozen=True, slots=True)
class Operand:
    path: str
    source_id: str
    metric_version_id: str
    publisher_id: str
    comparability_class: str
    frequency: str
    unit_code: str
    unit_dimension: str
    scale_to_base: str
    geo_rollup: str
    definition: tuple
    binding_id: str = ''
    metric_id: str = ''
    dataset_id: str = ''


@dataclass(frozen=True, slots=True)
class Operation:
    path: str
    op: str
    operands: tuple[Operand, ...] = ()
    fn: str | None = None
    across: str | None = None


@dataclass(frozen=True, slots=True)
class Endpoint:
    path: str
    op: str
    source_id: str
    geo: str
    period: str
    published: bool
    zero: bool
    partial: bool
    reason: str | None


@dataclass(frozen=True, slots=True)
class FieldIssue:
    path: str
    detail: str


@dataclass(frozen=True, slots=True)
class EntityCollision:
    path: str
    chosen_id: str
    not_held_id: str
    label: str


@dataclass(frozen=True, slots=True)
class PeriodCoverage:
    path: str
    requested: tuple[str, ...]
    held: tuple[str, ...]
    source_id: str = ''


@dataclass(frozen=True, slots=True)
class MissingCell:
    path: str
    geo: str
    period: str
    reason: str


@dataclass(frozen=True, slots=True)
class DenominatorNeed:
    path: str
    kind: str
    metric: str | None
    compatible: bool
    missing_cells: tuple[MissingCell, ...]


@dataclass(frozen=True, slots=True)
class OutputPeriod:
    path: str
    source_id: str
    period: str
    last_published: str | None


@dataclass(frozen=True, slots=True)
class RatioPair:
    numerator_binding: str
    denominator_binding: str
    numerator_metric: str
    denominator_metric: str
    dataset_id: str
    frequency: str


@dataclass(frozen=True, slots=True)
class RuleContext:
    stage: Literal['plan', 'result', 'answer'] = 'plan'
    invalid_ids: tuple[FieldIssue, ...] = ()
    invalid_origins: tuple[FieldIssue, ...] = ()
    collisions: tuple[EntityCollision, ...] = ()
    periods: tuple[PeriodCoverage, ...] = ()
    missing_cells: tuple[MissingCell, ...] = ()
    geos: tuple[str, ...] = ()
    aggregate_geos: tuple[str, ...] = ()
    compares_countries: bool = False
    step_count: int = 0
    cell_count: int = 0
    operations: tuple[Operation, ...] = ()
    endpoints: tuple[Endpoint, ...] = ()
    allowed_operations: tuple[str, ...] = ()
    frequency_issues: tuple[FieldIssue, ...] = ()
    denominator_needs: tuple[DenominatorNeed, ...] = ()
    output_periods: tuple[OutputPeriod, ...] = ()
    ratio_pairs: tuple[RatioPair, ...] = ()


@dataclass(frozen=True, slots=True)
class Repair:
    generator: str
    safe: bool


@dataclass(frozen=True, slots=True)
class Finding:
    path: str
    detail: str
    facts: dict = field(default_factory=dict)
    operation: str | None = None


@dataclass(frozen=True, slots=True)
class Violation:
    rule: str
    severity: str
    path: str
    message: str
    user_sentence: str
    detail: str
    repairs: tuple[Repair, ...]
    caveat: str | None
    facts: dict

    @property
    def user_message(self):
        return self.user_sentence

    def to_dict(self):
        return dict(rule=self.rule, severity=self.severity, path=self.path,
                    message=self.message, user_sentence=self.user_sentence,
                    detail=self.detail, caveat=self.caveat, facts=self.facts,
                    repairs=[dict(generator=r.generator, safe=r.safe) for r in self.repairs])

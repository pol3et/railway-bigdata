"""Facts prepared by the compiler; user questions never cross this boundary."""
from dataclasses import dataclass, field
from typing import Literal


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


@dataclass(frozen=True, slots=True)
class MissingCell:
    path: str
    geo: str
    period: str
    reason: str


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


@dataclass(frozen=True, slots=True)
class Repair:
    generator: str
    safe: bool


@dataclass(frozen=True, slots=True)
class Finding:
    path: str
    detail: str
    facts: dict = field(default_factory=dict)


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

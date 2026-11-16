"""Public trial identity only; adapters never receive truth or scoring rubrics."""
from dataclasses import dataclass, asdict
from railway_engine.review import digest

@dataclass(frozen=True)
class TrialIdentity:
    experiment_id: str
    case_id: str
    case_version: int
    arm: str
    repeat: int

    @classmethod
    def from_row(cls, row):
        return cls(**{key:row[key] for key in cls.__dataclass_fields__})

    def public(self):
        return asdict(self)

    @property
    def digest(self):
        return digest(self.public())

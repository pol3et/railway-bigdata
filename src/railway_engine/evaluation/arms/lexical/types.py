"""Internal pins; wire data always uses the canonical contracts."""

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from types import MappingProxyType

from railway_engine.contracts import DocumentRead, StreamSource
from railway_engine.review import canonical, digest


@dataclass(frozen=True)
class TrialIdentity:
    experiment_id: str
    case_id: str
    case_version: int
    repeat: int

    @property
    def sha256(self):
        return digest(dict(asdict(self), arm="lexical"))


class _Sources(Mapping):
    """Nested source values are detached on access; pins cannot drift by mutation."""

    def __init__(self, values):
        self._encoded = MappingProxyType(
            {key: canonical(value) for key, value in values.items()}
        )

    def __getitem__(self, key):
        return json.loads(self._encoded[key])

    def __iter__(self):
        return iter(self._encoded)

    def __len__(self):
        return len(self._encoded)


@dataclass(frozen=True)
class EvaluationScope:
    """Canonical host context and corpus authenticated by the admitted SQL receipt."""
    context_json: str
    corpus_json: str


@dataclass(frozen=True)
class CorpusPins:
    corpus_sha256: str
    reading_ids: tuple[str, ...]
    passage_ids: tuple[str, ...]
    sources: Mapping[str, StreamSource]
    scope: EvaluationScope | None = None

    def __post_init__(self):
        object.__setattr__(self, "reading_ids", tuple(self.reading_ids))
        object.__setattr__(self, "passage_ids", tuple(self.passage_ids))
        object.__setattr__(self, "sources", _Sources(self.sources))


@dataclass(frozen=True)
class TrialBinding:
    identity: TrialIdentity
    pins: CorpusPins
    start_state_sha256: str
    profile_sha256: str
    exposure_receipt: str
    report_id: str | None = None


@dataclass(frozen=True)
class Retrieved:
    passages: tuple[DocumentRead, ...]
    chunk_ids: tuple[str, ...]
    scores: tuple[float, ...]
    projection_sha256: str
    eligible_chunk_ids: tuple[str, ...] = ()


def profile_digest(profile):
    """Pin the shared public profile/qualification identity, never credentials."""
    from railway_engine.models.composition import profile_identity

    return digest(
        {
            "identity": profile_identity(profile),
            "capability_record_sha": profile.capability_record_sha,
            "capabilities": profile.capabilities,
        }
    )

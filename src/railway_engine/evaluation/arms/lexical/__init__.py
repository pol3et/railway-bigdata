"""Lexical top-five passages and one synthesis call."""

from .service import make_arm
from .types import CorpusPins, TrialBinding, TrialIdentity

__all__ = ["CorpusPins", "TrialBinding", "TrialIdentity", "make_arm"]

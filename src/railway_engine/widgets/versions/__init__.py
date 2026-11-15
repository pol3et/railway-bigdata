"""Atomic widget versions and undo, with C wire shapes and S/V providers."""

from .patches import apply_patches, spec_hash
from .service import WidgetVersions

__all__ = ["WidgetVersions", "apply_patches", "spec_hash"]

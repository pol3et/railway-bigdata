"""Content-addressed storage on a required mounted root; no local fallback."""
from .store import ArtifactUnavailable, IntegrityError, MountUnavailable, Storage

__all__ = ['Storage', 'ArtifactUnavailable', 'IntegrityError', 'MountUnavailable']

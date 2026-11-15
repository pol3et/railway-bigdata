"""Frozen document parse and publication ports, bound to host dependencies."""
from .structure import DocumentParser
from .publication import DocumentPublisher

__all__ = ['DocumentParser', 'DocumentPublisher']

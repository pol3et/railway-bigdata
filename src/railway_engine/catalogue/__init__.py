"""Curated checkpoint catalogue; no SQL or record identifiers supplied by models."""

from .reference import accept_reference, validate_reference
from .service import Catalogue, CatalogueError

__all__ = ["Catalogue", "CatalogueError", "accept_reference", "validate_reference"]

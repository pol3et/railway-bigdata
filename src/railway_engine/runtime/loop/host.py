"""Lifecycle adapter for CLI callers; stream hosts own their own lifecycle."""
from railway_engine.storage import Storage


class ModelStorage(Storage):
    """R's byte store with a narrow metadata reader for system model artifacts."""
    def _row(self, sha):
        from datetime import datetime
        row = self.scalar("SELECT raw.model_artifact(%s)", (sha,))
        if row is not None:
            row["stored_at"] = datetime.fromisoformat(row["stored_at"])
        return row

"""Dispatch source windows to the source owner's decoder; no parsing here."""


class CellWindows:
    def __init__(self, store):
        self.store = store
        self._decoders = {}

    def register(self, source_id, decoder):
        self._decoders[str(source_id)] = decoder

    def cell_window(self, artifact_sha, locator, options, *, actor_context):
        self.store.key(artifact_sha)
        row = self.store._row(artifact_sha)
        decoder = self._decoders.get(str(row["source_id"])) if row else None
        if decoder is None:
            raise ValueError("Source window decoder is unavailable")
        for name in ("rows_before", "rows_after"):
            value = options[name]
            if type(value) is not int or not 0 <= value <= 100:
                raise ValueError("Window row limits must be between zero and 100")
        if len(options["columns"]) > 100:
            raise ValueError("Window column limit exceeded")
        with self.store.open(
            artifact_sha, {"purpose": "cell_window", "actor_context": actor_context}
        ) as stream:
            result = decoder(stream, locator, options)
        return dict(result, source_hash=artifact_sha)

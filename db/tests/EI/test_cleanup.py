"""U12: even forced cleanup keeps transitive published dependencies."""

from psycopg.types.json import Jsonb


def test_force_preserves_reading_inputs(inputs, db):
    parent = inputs.register()
    value = inputs.body()
    value["parent_manifests"] = [parent]
    value["inputs"].append(
        dict(sha256=inputs.put(b"codes"), role="codes", version="2", member_path=None)
    )
    sha = inputs.register(value)
    reading = inputs.reading(sha)
    db.execute(
        "SELECT core.publish_reading(%s,%s)",
        (reading, Jsonb(dict(input_manifest_sha=sha))),
    )
    dependencies = [sha, parent] + [i["sha256"] for i in value["inputs"]]
    assert all(
        db.execute("SELECT raw.storage_required(%s)", (s,)).fetchone()[0]
        for s in dependencies
    )
    for retention in ("original", "unique_derived"):
        result = inputs.store.cleanup(
            dict(
                retention_class=retention,
                force=True,
                reason="Synthetic cleanup test",
                dry_run=False,
                actor_context={
                    "workspace_id": str(
                        db.execute("SELECT id FROM app.workspace LIMIT 1").fetchone()[0]
                    )
                },
            )
        )
        assert not set(result["removed"]) & set(dependencies)
        assert not result["failures"]
    assert all(
        (inputs.store.root / inputs.store.key(s)).is_file() for s in dependencies
    )

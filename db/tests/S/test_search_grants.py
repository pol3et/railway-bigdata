"""Search metadata readers can resolve pgvector without write privileges."""
import psycopg
import pytest


def test_admin_reader_resolves_vector_without_schema_or_data_writes(migrated_database):
    with psycopg.connect(**dict(migrated_database, user="admin_ro", autocommit=True)) as db:
        assert db.execute("SELECT '[1,0]'::public.vector <=> '[1,0]'::public.vector").fetchone()[0] == 0
        for statement in (
            "CREATE TABLE public.s_forbidden(id int)",
            "DELETE FROM doc.chunk",
            "INSERT INTO doc.chunk_embedding DEFAULT VALUES",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                db.execute(statement)

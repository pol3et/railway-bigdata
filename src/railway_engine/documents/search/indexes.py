"""Explicit deployment operation under data_owner, never a worker side effect."""

import hashlib

from psycopg import sql

from .embeddings import DIMENSION, MODEL, REVISION


def install_indexes(connection, model=MODEL, revision=REVISION):
    if not model or not revision:
        raise ValueError("model and immutable revision required")
    for language in ("en", "de", "hu"):
        connection.execute(
            sql.SQL(
                "CREATE INDEX IF NOT EXISTS {} ON doc.chunk USING gin(lex) WHERE language={}"
            ).format(
                sql.Identifier("f_chunk_" + language + "_lex"), sql.Literal(language)
            )
        )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS f_passage_identifier_lex ON doc.passage USING gin(to_tsvector('simple',text_unaccented))"
    )
    suffix = hashlib.sha256(f"{model}@{revision}:{DIMENSION}".encode()).hexdigest()[:24]
    connection.execute(
        sql.SQL("""CREATE INDEX IF NOT EXISTS {} ON doc.chunk_embedding
      USING hnsw ((vec::public.vector(1024)) public.vector_cosine_ops)
      WHERE model={} AND model_revision={} AND dimension=1024 AND state='ready'""").format(
            sql.Identifier("f_embedding_" + suffix),
            sql.Literal(model),
            sql.Literal(revision),
        )
    )

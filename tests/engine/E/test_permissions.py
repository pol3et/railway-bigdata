import psycopg


def test_publication_uses_real_doc_writer_grants(publication, db, database):
    from railway_engine.documents.parse import DocumentPublisher

    _publisher, draft, images, tables, context, storage = publication
    db.commit()
    with (
        psycopg.connect(database, autocommit=True) as reader,
        psycopg.connect(database, autocommit=True) as registry,
    ):
        storage.db = registry
        reader.execute("SET ROLE admin_ro")
        db.execute("SET ROLE doc_writer")
        result = DocumentPublisher(
            db, storage, read_connection=reader
        ).publish_document(draft, images, tables, context)
        assert result["status"] == "text_ready"
        db.rollback()

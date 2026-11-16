import psycopg


def test_publication_uses_real_doc_writer_grants(publication, db, database):
    from railway_engine.documents.parse import DocumentPublisher
    from railway_engine.documents.publication.lineage import parse_inputs

    _publisher, draft, images, tables, context, storage = publication
    db.commit()
    with (
        psycopg.connect(database, autocommit=True) as reader,
        psycopg.connect(database, autocommit=True) as registry,
    ):
        storage.db = db
        reader.execute("SET ROLE admin_ro")
        db.execute("SET ROLE doc_writer")
        result = DocumentPublisher(
            db, storage, read_connection=reader
        ).publish_document(
            draft,
            images,
            tables,
            context,
            input_manifest=parse_inputs(
                draft,
                images,
                context,
                settings={"fixture": "E-grants"},
                code_path=__file__,
            ),
            family_update=dict(
                families=["passages", "tables"], pages=None, expected_manifest_sha=None
            ),
        )
        assert result["status"] == "text_ready"
        db.rollback()

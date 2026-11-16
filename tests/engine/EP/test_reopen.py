"""Real PDF publisher participates in input and family publication."""

from copy import deepcopy
from railway_engine.documents.publication.lineage import input_manifest, input_entry


def parse_inputs(draft, images, context):
    entries = [input_entry(draft["document_key"], "data", "synthetic-pdf/1")]
    for page in images["pages"]:
        for key in ("image_sha_thumb", "image_sha_view"):
            entry = input_entry(page[key], "page_image", images["renderer_version"])
            if entry not in entries:
                entries.append(entry)
    return input_manifest(
        entries,
        processor_key=context["processor_key"],
        processor_version=context["processor_version"],
        code_path=__file__,
        settings={"fixture": "explicit-pdf"},
        pages=[p["page_no"] for p in images["pages"]],
        models=[],
        parents=[],
    )


def test_real_pdf_publisher_pins_inputs_and_families(publication, db):
    publisher, draft, images, tables, context, storage = publication
    body = parse_inputs(draft, images, context)
    result = publisher.publish_document(
        draft,
        images,
        tables,
        context,
        input_manifest=body,
        family_update=dict(
            families=["passages", "tables"], pages=None, expected_manifest_sha=None
        ),
    )
    reading, manifest = db.execute(
        "SELECT r.input_manifest_sha,d.generation_manifest_sha FROM core.reading r JOIN doc.document d ON d.edition_id=r.edition_id WHERE r.id=%s",
        (result["parse_run_id"],),
    ).fetchone()
    assert reading and manifest
    assert (
        db.execute(
            "SELECT body FROM raw.manifest WHERE sha256=%s", (reading,)
        ).fetchone()[0]
        == body
    )
    assert (
        publisher.publish_document(
            draft,
            images,
            tables,
            context,
            input_manifest=body,
            family_update=dict(
                families=["passages", "tables"], pages=None, expected_manifest_sha=None
            ),
        )
        == result
    )

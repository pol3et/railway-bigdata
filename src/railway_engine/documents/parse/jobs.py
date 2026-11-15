"""Component-owned registrations for J's existing runner."""
from .contracts import inline_schema, schema


def processor_manifests():
    result=[]
    for key,priority,queue in [('doc.parse@1','scheduled','doc'),('doc.parse_on_request@1','interactive','doc-express')]:
        result.append(dict(processor_key=key,owner_role='doc_writer',lane='doc',queue_key=queue,priority_class=priority,
            max_attempts=2,retryable_errors=['handler_error','timeout','structural_page_timeout'],backoff=dict(base_s=1,cap_s=30),
            timeout_s=1200,heartbeat_s=10,idempotency_template='doc:{artifact_sha256}:document-structure-1:{pages}:{language_hint}:{doc_type_hint}:{retention}:{display}:{rights_case}',
            payload_schema=inline_schema(schema('handoff')),result_schema=inline_schema(schema('doc-model','ParseResult')),
            cost_class='none',model_role_label=None,concurrency_cap=1,network='none',event_fields=['status','counts','instruction_like_text','text_unavailable_pages'],
            continuations=['doc.embed@1','doc.claim_extract@1'],handler='railway_engine.documents.parse.jobs:parse_job',
            test_ref=dict(duplicate='tests/engine/E/test_publication.py::test_repeated_parse_no_second_effect',killed='tests/engine/E/test_publication.py::test_killed_publication')))
    return result


def parse_job(ctx,payload):
    from .service import configured_service
    with configured_service(ctx,payload) as service:
        return service.run(ctx,payload)

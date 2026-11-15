"""Compose the frozen ports under J's lease/publication fence."""
from contextlib import contextmanager
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from .contracts import validate
from .publication import canonical_json, stable_id, DocumentPublisher
from .structure import DocumentParser

DEFAULT_POLICY=dict(mode='batch',max_rung='R3',vision_token_budget=0,deadline_s=900)


class ParseService:
    def __init__(self, parser, images, tables, publisher, reading_context, *, policy, embedding, claims, output_dir=None):
        self.parser,self.images,self.tables,self.publisher=parser,images,tables,publisher
        self.reading_context,self.policy=reading_context,policy
        self.embedding,self.claims=embedding,claims
        self.output_dir=Path(output_dir) if output_dir else None

    def run(self,ctx,payload):
        validate('handoff',payload)
        hints=dict(media_type=payload['media_type'],language_hint=payload['language_hint'],doc_type_hint=payload['doc_type_hint'],page_range=payload['pages'])
        draft=self.parser.parse_structure(payload['artifact_sha256'],hints,self.policy)
        images=self.images(payload['artifact_sha256'])
        normalized=self.tables(draft)
        # Canonical rows, succeeded result and children commit together, or none do.
        with ctx.jobs.publication(ctx.claim) as connection:
            result=self.publisher(connection).publish_document(draft,images,normalized,self.reading_context)
            continuations=[]
            if result['status']=='text_ready':
                continuations.append(dict(processor_key='doc.embed@1',payload=dict(reading_id=result['parse_run_id'],**self.embedding),priority_class=payload['priority_class']))
                eligible=[b for b in draft['blocks'] if b['text'] and b['strength']!='generated']
                for start in range(0,len(eligible),10):
                    batch=eligible[start:start+10]
                    continuations.append(dict(processor_key='doc.claim_extract@1',payload=dict(reading_id=result['parse_run_id'],passage_ids=[stable_id(result['parse_run_id'],b['block_id']) for b in batch],role='doc.claim_extract',input_digest=hashlib.sha256(canonical_json(batch)).hexdigest(),**self.claims),priority_class=payload['priority_class']))
            ctx.jobs.complete(ctx.claim,result,connection=connection,continuations=continuations)
        if self.output_dir:
            self.output_dir.mkdir(parents=True,exist_ok=True)
            target=self.output_dir/(str(ctx.claim.run['id'])+'.json')
            value=dict(schema_version='parse-measurements/1',artifact_sha=payload['artifact_sha256'],result=result,measurements=self.parser.measurements,
                qualification='Samples from this parse only; no all-document accuracy claim.')
            temporary=target.with_suffix('.partial')
            temporary.write_bytes(canonical_json(value)); temporary.replace(target)
        return result


def empty_or_normalize(draft, *, publisher_family, locale):
    if not draft['tables']:
        return dict(tables=[],cells=[],evidence_selectors=[],checks=[],counts=dict(tables=0,cells=0,flags=0))
    # Q owns this reader, including all numeric/locale interpretation.
    from railway_engine.documents.tables import normalize_tables
    return normalize_tables(draft,dict(publisher_family=publisher_family,locale=locale,symbol_policy_version='1'))


@contextmanager
def configured_service(ctx,payload):
    """Use only owner-provided connections/config; never read credential files.

    The runner's publication connection needs the doc_writer capability alongside
    its normal job_runner capability. Provisioning roles is outside this package.
    Metadata reads use the explicitly configured read-only connection.
    """
    from railway_engine.storage import Storage
    from railway_engine.documents.images import PageImages,renderer_config
    raw_root=os.environ['RAIL_RAW_ROOT']
    config_path=os.environ.get('RAIL_PARSE_CONFIG')
    if not config_path: raise ValueError('RAIL_PARSE_CONFIG public parser configuration is required')
    config=json.loads(Path(config_path).read_text())
    if set(config)!={'policy','embedding','claims','publisher_family','docling_artifacts_path','output_dir'}:
        raise ValueError('invalid public parser configuration')
    policy=dict(config['policy'],mode=payload['trigger'])
    validate('internal-ports',policy,'Policy')
    with psycopg.connect(os.environ['RAIL_ADMIN_RO_DATABASE_URL'],autocommit=True,row_factory=dict_row) as reader, psycopg.connect(os.environ['RAIL_DATABASE_URL'],autocommit=True) as storage_db:
        store=Storage(raw_root,storage_db)
        editions=reader.execute('SELECT e.id FROM core.edition e JOIN raw.fetch f ON f.id=e.first_fetch_id WHERE f.artifact_sha=%s AND e.captured_at=%s ORDER BY e.id',(payload['artifact_sha256'],payload['captured_at'])).fetchall()
        if len(editions)!=1: raise ValueError('handoff must resolve to exactly one stored edition')
        actor=payload['context']
        # Handoff attribution cannot contradict the runner's trusted context.
        for key,value in asdict(ctx.request).items():
            if actor[key]!=(str(value) if value is not None else None):
                raise ValueError('handoff context differs from runner context')
        run_id=str(ctx.claim.run['id'])
        parser=DocumentParser(store,payload,run_id=run_id,artifacts_path=config['docling_artifacts_path'])
        image_service=PageImages(store,actor_context=actor,run_id=run_id)
        identity=dict(config=config,hints={k:payload[k] for k in ('pages','language_hint','doc_type_hint','retention','display','rights_case')})
        context=dict(edition_id=str(editions[0]['id']),processor_key='doc.parse@1',processor_version='1',config_digest=hashlib.sha256(canonical_json(identity)).hexdigest(),role='primary',context=actor)
        def publisher(connection):
            return DocumentPublisher(connection,store,read_connection=reader,policy=policy)
        yield ParseService(parser,lambda sha:image_service.render_pages(sha,renderer_config()),
            lambda draft:empty_or_normalize(draft,publisher_family=config['publisher_family'],locale=payload['language_hint'] or 'und'),publisher,context,
            policy=policy,embedding=config['embedding'],claims=config['claims'],output_dir=config['output_dir'])

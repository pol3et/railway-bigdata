"""Export an issued blind bundle without editing it or manufacturing a return."""
import json
from pathlib import Path
from uuid import uuid4
from labelling.build_pages import build_page
from railway_engine.review import Review, canonical
from .selection import PrerequisiteMissing


def atomic_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name+'.'+uuid4().hex+'.partial')
    try:
        temporary.write_text(canonical(value)+'\n')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def export_bundle(bundle, *, out, assignee, evidence, assets, require_document=True):
    """Resume rendering from the same issued identity after an interrupted export.

    The generic text-only option supports other source types in conformance tests.
    The authentic project packet requires registered evidence and page rasters.
    """
    Review.verify_bundle(bundle)
    if bundle['mode'] != 'blind' or bundle['pool'] != 'dev' or bundle['assignee'] != assignee:
        raise ValueError('Blind development bundle and exact assignment required')
    ids = {e for item in bundle['items'] for e in item['payload']['data'].get('evidence_ids', [])}
    if require_document:
        if not ids or not ids <= set(evidence):
            raise ValueError('Missing registered evidence attachments')
        for eid in ids:
            resolution = evidence[eid]
            viewer = resolution['viewer_payload']
            if (resolution['retention'] != 'original_bytes' or resolution['display'] != 'full'
                    or viewer['kind'] != 'document' or not viewer['image_sha_view']
                    or viewer['image_sha_view'] not in assets):
                raise ValueError('Missing retained full-page evidence raster')
    out = Path(out)
    if not out.is_absolute():
        raise ValueError('Absolute packet path required')
    out.mkdir(parents=True, exist_ok=True)
    target = out/'bundle.json'
    if target.exists():
        previous = json.loads(target.read_text())
        Review.verify_bundle(previous)
        if previous != bundle:
            raise ValueError('Packet belongs to a different issued bundle')
    else:
        atomic_json(target, bundle)
    temporary = out/('review.'+uuid4().hex+'.partial.html')
    try:
        build_page(bundle, temporary, mode='pairs', blind=True, reviewer_id=assignee,
                   evidence=evidence, assets=assets)
        temporary.replace(out/'review.html')
    finally:
        temporary.unlink(missing_ok=True)
    receipt = dict(schema_version=1, bundle_path=str(target), bundle_sha256=bundle['bundle_sha256'],
                   html_path=str(out/'review.html'))
    atomic_json(out/'packet.json', receipt)
    return receipt


def packet(selection, identity, claims, *, review, writer, storage, out, translation_gateway=None):
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb
    from railway_engine.review.project.service import publish_candidates, load_spec
    from .selection import validate_selection, published_passages, page_caveat
    validate_selection(selection)
    if claims['status'] != 'succeeded' or not claims['claim_ids']:
        raise PrerequisiteMissing('A completed published assertion is required')
    db = writer.connection
    item = dict(document_id=selection['document_id'], edition_id=selection['edition_id'], sha256=selection['source_sha256'])
    with db.transaction():
        rows = published_passages(db, item, page=selection['pdf_page'])
        chosen = [r for r in rows if r['passage_id'] == selection['passage_id']]
        if len(chosen) != 1 or chosen[0]['passages_sha'] != selection['passages_sha']:
            raise ValueError('Selected passage generation changed')
        context_rows = published_passages(db, item, page=selection['pdf_page']+1)
        if not context_rows:
            raise ValueError('Missing context page')
        selected_pages = [chosen[0], context_rows[0]]
        with db.cursor(row_factory=dict_row) as cur:
            candidates = cur.execute('''SELECT c.*,s.subject_label,s.property_code,s.qualifiers,r.evidence_id::text,rd.input_manifest_sha
                FROM fact.claim c JOIN core.record r ON r.id=c.id JOIN core.reading rd ON rd.id=r.reading_id
                JOIN fact.statement s ON s.id=c.statement_id
                JOIN doc.document d ON d.id=%s JOIN raw.manifest head ON head.sha256=d.generation_manifest_sha
                JOIN raw.manifest g ON g.sha256=head.body#>>'{families,claims}'
                WHERE c.id=ANY(%s::uuid[]) AND c.passage_id=%s AND c.modality='assertion' AND c.quote_verified
                  AND c.quote_exact=%s AND rd.status='published'
                  AND EXISTS(SELECT FROM jsonb_array_elements(g.body->'members') m WHERE m->>'id'=c.id::text)
                ORDER BY c.id''', (selection['document_id'], claims['claim_ids'], selection['passage_id'], selection['quote']['text'])).fetchall()
        if len(candidates) != 1:
            raise ValueError('One complete current attributed assertion required')
        claim = candidates[0]
        caveat = dict(status=selection['page_status'], escalations=selection['page_escalations'])
        if claim['qualifiers'].get('source_page') != caveat:
            raise ValueError('Claim page provenance differs from selection')
        evidence, assets, pages = {}, {}, []
        for passage in selected_pages:
            state = page_caveat(db, storage, passage, review.workspace_id)
            with db.cursor(row_factory=dict_row) as cur:
                row = cur.execute('''SELECT e.selector,e.quote_exact,e.strength,e.retention,e.display,
                    a.stored_at,rd.published_at,f.requested_uri,s.publisher_label,d.title,
                    pg.width_pt,pg.height_pt,pg.image_sha_thumb,pg.image_sha_view,p.bbox,p.bbox_norm
                    FROM doc.passage p JOIN raw.evidence e ON e.id=p.evidence_id
                    JOIN raw.artifact a ON a.sha256=e.artifact_sha JOIN doc.document d ON d.id=p.document_id
                    JOIN core.reading rd ON rd.id=p.reading_id JOIN core.edition ed ON ed.id=rd.edition_id
                    JOIN raw.fetch f ON f.id=ed.first_fetch_id JOIN raw.source s ON s.id=f.source_id
                    JOIN doc.page pg ON (pg.reading_id,pg.page_no)=(p.reading_id,p.page_no) WHERE p.id=%s''',
                    (passage['passage_id'],)).fetchone()
            if not row['image_sha_view']:
                raise ValueError('Missing full-page raster')
            caption = f"PDF page {passage['page_no']}: {state['page_status']}."
            if state['page_status'] == 'needs_review':
                caption += ' This page has other blocks that need review: '+', '.join(state['page_escalations'])+'.'
            with storage.open(row['image_sha_view'], dict(purpose='project_real_review_page',
                         actor_context={'workspace_id':review.workspace_id, 'user_id':review.actor_id})) as stream:
                assets[row['image_sha_view']] = stream.read()
            def stamp(value):
                return value.isoformat().replace('+00:00', 'Z')
            evidence[passage['evidence_id']] = dict(kind='passage',
                source=dict(source_id=selection['source_id'], publisher_label=row['publisher_label'],
                            title=(row['title'] or 'Projekt Koralmbahn')+' — '+caption, edition_ref=selection['edition_id']),
                artifact_sha=selection['source_sha256'], selector=row['selector'], quote_exact=row['quote_exact'],
                retention=row['retention'], display=row['display'], strength=row['strength'],
                known_from=selection['captured_at'], stored_at=stamp(row['stored_at']), processed_at=stamp(row['published_at']),
                publisher_url=row['requested_uri'], viewer_payload=dict(kind='document',
                    image_sha_thumb=row['image_sha_thumb'], image_sha_view=row['image_sha_view'],
                    locator=dict(page=passage['page_no'], page_size_pt=dict(width=float(row['width_pt']), height=float(row['height_pt'])),
                        boxes_pt=[[float(x) for x in row['bbox']]] if row['bbox'] else [],
                        boxes_norm=[[float(x) for x in row['bbox_norm']]] if row['bbox_norm'] else [],
                        char_offsets=dict(start=0,end=len(passage['text'])), selector=row['selector'])))
            pages.append(dict(page_no=passage['page_no'], image_sha256=row['image_sha_view'], caption=caption, **state))
        spec = load_spec(canonical(dict(project_id=identity['project_id'], assignee=selection['assignee'], relations=[
            dict(subject_id=str(claim['id']), predicate='about', object_id=identity['project_id'], evidence_ids=[selection['evidence_id']])])).encode())
        assertions = publish_candidates(writer, spec)
    from labelling.review_context import case_card, claim_fields, translate_passages
    if translation_gateway is None:
        raise ValueError('Display translation gateway required before bundle issuance')
    passages = [dict(evidence_id=eid, language=selection.get('language', 'de'), original=e['quote_exact'])
                for eid, e in evidence.items() if e['quote_exact']]
    translated = translate_passages(passages, gateway=translation_gateway,
        run_ref=dict(kind='job', run_id=claims['run_id'], step='review-display-translation'))
    for passage, english in zip(passages, translated):
        passage['english'] = english
    context = dict(case_card=case_card(selection['project_name'], claim, evidence[selection['evidence_id']]['source'],
        selection['pdf_page'], decision='Decide whether this statement is about this project. This does not decide whether the claim is true.'), passages=passages,
        claim_fields=claim_fields(claim))
    with review.db.transaction():
        # The existing pair contract carries source context in its signed labels.
        # Create the item with that context before issuance; never edit a bundle.
        payload = dict(kind='pairs', review_context=context, data=dict(subject_id=str(claim['id']), object_id=identity['project_id'], predicate='about',
            subject_label=selection['quote']['text']+'\n\n'+'\n'.join(p['caption'] for p in pages),
            object_label=selection['project_name'], evidence_ids=list(evidence)))
        iid = review.create_item('match.passage_about_project', payload, subject_record_id=assertions[0],
                                 subject_refs=dict(source_pages=pages), origin='owner')
        review.db.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', ('project-real-bundle:'+iid,))
        prior = review.db.execute("""SELECT result FROM ops.admin_action WHERE action='review.bundle_issued'
            AND workspace_id=%s AND result->>'assignee'=%s AND result->'items' @> %s ORDER BY at""",
            (review.workspace_id, selection['assignee'], Jsonb([{'item_id':iid}]))).fetchall()
        if len(prior) > 1:
            raise ValueError('Multiple issued packets require reconciliation')
        bundle = prior[0][0] if prior else review.bundle([iid], assignee=selection['assignee'], mode='blind', pool='dev')
    out = Path(out)
    receipt = export_bundle(bundle, out=out, assignee=selection['assignee'], evidence=evidence, assets=assets)
    for page in pages:
        (out/f"page-{page['page_no']}.png").write_bytes(assets[page['image_sha256']])
    atomic_json(out/'evidence.json', evidence)
    atomic_json(out/'spec.json', spec)
    atomic_json(out/'claim.json', {k:str(v) if k in ('id','passage_id','statement_id') and v is not None else v for k,v in claim.items()})
    receipt.update(pages=pages, claim_id=str(claim['id']), spec_path=str(out/'spec.json'))
    atomic_json(out/'packet.json', receipt)
    return receipt

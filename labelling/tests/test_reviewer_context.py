import copy
import hashlib
import json
import re

import pytest
from playwright.sync_api import expect

from .conftest import make_bundle, reseal, export_return


def context():
    text = 'Die Kosten stiegen.'
    return dict(case_card=dict(project='Example railway', claim='Example railway: cost overrun; revised.',
        publisher='Audit office', document_title='Audit report', page=42,
        decision='Decide whether this statement is about this project. This does not decide whether the claim is true.'),
        passages=[dict(evidence_id=None, language='de', original=text, english=dict(
            text='Costs increased.', origin='machine', model_id='scripted', prompt_version='display-translation/1',
            source_text_sha256=hashlib.sha256(text.encode()).hexdigest(), captured_evidence_id=None))])


def contextual_bundle():
    bundle = make_bundle(count=1, role='reviewer')
    bundle['items'][0]['payload']['review_context'] = context()
    return reseal(bundle)


def test_pack_requires_card_and_english():
    from labelling.reviewer_pack import check_judgements
    bundle = contextual_bundle()
    check_judgements(bundle)
    broken = copy.deepcopy(bundle)
    broken['items'][0]['payload']['review_context']['passages'][0]['english'] = None
    with pytest.raises(ValueError, match='English'):
        check_judgements(broken)
    del bundle['items'][0]['payload']['review_context']['case_card']
    with pytest.raises(ValueError, match='case card'):
        check_judgements(bundle)


def test_reviewer_hides_controls_problem_exports(page, built, tmp_path):
    bundle = contextual_bundle()
    page.goto(built(bundle, blind=True).as_uri())
    page.wait_for_timeout(200)
    assert page.locator('#error').inner_text() == ''
    expect(page.locator('#status')).to_have_text('Ready')
    assert page.locator('#annotation-label').is_hidden()
    assert page.locator('#export-payload').is_hidden()
    assert page.locator('#payload-import-label').is_hidden()
    assert page.locator('#case-card').inner_text().startswith('Example railway')
    assert 'machine translation, for reading only' in page.locator('#source').inner_text()
    page.get_by_label('Problem with this task', exact=True).fill('The page is blurry')
    page.locator('#label').select_option('unsure')
    page.locator('#reason').select_option('other')
    page.locator('#save').click()
    result = export_return(page, tmp_path)
    assert result['sessions'][0]['labels'][0]['problem'] == 'The page is blurry'
    assert 'Costs increased.' not in json.dumps(result)


def test_snippet_key_unchanged():
    from railway_engine.evaluation.documents._snippet_page import SCRIPT, BODY, LANGUAGES
    assert "KEY = 'railway-snippets:' + B.bundle_sha256" in SCRIPT
    assert 'Type exactly what is inside the box, as printed' in BODY
    assert LANGUAGES == {'de': 'German', 'hu': 'Hungarian', 'en': 'English'}
    assert 'Problem with this task' in BODY


def test_translation_uses_forced_gateway_once():
    from labelling.review_context import translate
    class Scripted:
        calls = []
        def complete(self, *args, **kwargs):
            self.calls.append((args, kwargs))
            return dict(model_id='scripted', tool_call=dict(name='display_translation', arguments=dict(english='Costs increased.')))
    gateway = Scripted()
    result = translate('Die Kosten stiegen.', 'de', gateway=gateway, run_ref={'step':'translation'})
    assert result['text'] == 'Costs increased.'
    assert result['source_text_sha256'] == hashlib.sha256('Die Kosten stiegen.'.encode()).hexdigest()
    assert len(gateway.calls) == 1
    assert gateway.calls[0][1]['tool_choice'] == 'display_translation'


@pytest.mark.parametrize('role', ['reviewer', 'editor'])
def test_visible_review_has_no_engineering_detail(page, built, role):
    from .conftest import example, item_id, IMAGE_SHA
    bundle = make_bundle(count=2, role=role)
    eid = item_id(90)
    title = 'Audit report — PDF page 42: needs_review. This page has other blocks that need review: quote_not_unique_or_mismatched.'
    for item in bundle['items']:
        ctx = context()
        ctx['case_card']['document_title'] = title
        ctx['claim_fields'] = dict(property='cost_overrun', kind='finding', determination='revised',
                                   value=None, currency=None, unit=None)
        ctx['passages'].append(dict(ctx['passages'][0], original='Projekt Beispiel',
            english=dict(ctx['passages'][0]['english'], text='Example project',
                         source_text_sha256=hashlib.sha256('Projekt Beispiel'.encode()).hexdigest())))
        item['payload']['review_context'] = ctx
        item['payload']['data']['evidence_ids'] = [eid]
    selector = dict(selector_type='pdf_region', page=42, bbox=[1,2,3,4], bbox_norm=[0.1,0.2,0.3,0.4])
    resolution = dict(kind='passage', source=dict(source_id=item_id(91), publisher_label='Audit office', title=title, edition_ref='test'),
        artifact_sha='a'*64, selector=selector, quote_exact='Die Kosten stiegen.', retention='original_bytes', display='full',
        strength='text_layer_verified', known_from='2026-11-15T17:59:33.285609Z', stored_at='2026-11-15T00:00:00Z', processed_at='2026-11-15T00:00:00Z',
        publisher_url='https://example.invalid/report', viewer_payload=dict(kind='document', image_sha_thumb=None, image_sha_view=IMAGE_SHA,
            locator=dict(page=42, page_size_pt=dict(width=600,height=800), boxes_pt=[], boxes_norm=[],
                         char_offsets=dict(start=0,end=20), selector=selector)))
    page.goto(built(reseal(bundle), blind=True, evidence={eid: resolution}).as_uri())
    expect(page.locator('#status')).to_have_text('Ready')
    visible = page.locator('body').inner_text()
    if role == 'reviewer':
        for pattern in (r'[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}',
                        'needs_review', 'quote_not_unique', 'bbox', r'\d{4}-\d\d-\d\dT\d\d:', r'\bpairs\b'):
            assert not re.search(pattern, visible), pattern
        expect(page.locator('#case-card')).to_contain_text('The system read this statement as a cost-overrun finding about the Example railway project.')
        expect(page.locator('#case-card')).to_contain_text('Audit office · Audit report · page 42')
        assert visible.count('page 42') == 2  # Once in the card and once in the source line.
        expect(page.locator('#items')).to_contain_text('Statement 2')
        assert page.get_by_label('Import return JSON').is_hidden()
        assert page.locator('#change').is_hidden()
        expect(page.locator('#source')).to_contain_text('Page context the system used to link the statement to the project')
        assert page.locator('.source-image').is_visible()
    else:
        for text in (eid, 'needs_review', 'quote_not_unique', 'bbox', '2026-11-15T17:59:33.285609Z', 'pairs'):
            assert text in visible
        assert page.locator('#change').is_visible()
        assert page.get_by_label('Import return JSON').is_visible()


def test_reviewer_claim_uses_only_structured_numbers():
    from labelling.review_context import reviewer_claim_line
    fields = dict(property='cost_overrun', kind='finding', determination='revised', value=None, currency=None, unit=None,
                  quote='Costs rose by 24% to EUR 123 billion.')
    assert reviewer_claim_line('Example', fields) == 'The system read this statement as a cost-overrun finding about the Example project.'
    fields.update(value='24', unit='%')
    assert reviewer_claim_line('Example', fields).endswith('The recorded figure is 24%.')

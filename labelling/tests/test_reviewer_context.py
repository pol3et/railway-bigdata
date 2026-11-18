import copy
import hashlib
import json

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
    from railway_engine.evaluation.documents._snippet_page import SCRIPT, BODY
    assert "KEY = 'railway-snippets:' + B.bundle_sha256" in SCRIPT
    assert 'Hungarian and English text' in BODY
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

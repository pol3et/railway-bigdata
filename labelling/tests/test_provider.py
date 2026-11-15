"""Final integration uses C's schemas and examples, with no schema stand-in."""

import copy
import json

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource
from playwright.sync_api import expect

from labelling.tests.conftest import IMAGE_SHA, PNG, REPO, digest, example, item_id, export_payload, export_return, make_bundle, reseal


def validate(name, value):
    schemas = [json.loads(path.read_text()) for path in (REPO / 'contracts/schema').glob('*.schema.json')]
    registry = Registry().with_resources((schema['$id'], Resource.from_contents(schema)) for schema in schemas)
    schema = next(s for s in schemas if s['$id'].endswith('/' + name + '.schema.json'))
    Draft202012Validator(schema, registry=registry, format_checker=FormatChecker()).validate(value)


@pytest.mark.parametrize('mode', ['cases', 'answers', 'pairs', 'pages'])
def test_export_matches_real_provider_schema(page, built, tmp_path, mode):
    bundle = make_bundle(mode, count=1)
    validate('review-bundle', bundle)
    page.goto(built(bundle, mode=mode).as_uri())
    page.keyboard.press('c')
    returned = export_return(page, tmp_path)
    validate('label-return', returned)
    label = returned['sessions'][0]['labels'][0]
    assert label['confirmation'] == 'correct'
    assert label['human_confirmed'] is True


def test_case_correction_export_reimport_is_lossless(page, built, tmp_path):
    bundle = make_bundle('cases', count=1)
    page.goto(built(bundle, mode='cases').as_uri())
    page.keyboard.press('m')
    page.get_by_label('Intent', exact=True).select_option('document')
    page.get_by_label('Answer type', exact=True).select_option('passage')
    page.keyboard.press('Control+Enter')
    value = export_payload(page, tmp_path)
    validate('golden-case', value)
    assert (value['intent'], value['answer_type']) == ('document', 'passage')
    file = tmp_path / 'case.json'
    file.write_text(json.dumps(value))
    page.get_by_label('Import corrected payload').set_input_files(file)
    assert export_payload(page, tmp_path) == value


def test_unknown_fields_in_canonical_bundle_are_rejected(bundle, tmp_path):
    from labelling.build_pages import build_page
    bundle['items'][0]['payload']['data']['model_family'] = 'LEAK'
    bundle = reseal(bundle)
    with pytest.raises(ValueError, match='schema'):
        build_page(bundle, tmp_path / 'bad.html', mode='pairs')


def test_prelabel_input_hash_mismatch_is_rejected(bundle, tmp_path):
    from labelling.build_pages import build_page
    from labelling.tests.conftest import digest
    bundle['items'][0]['prelabel']['input_sha256'] = '0' * 64
    bundle.pop('bundle_sha256')
    bundle['bundle_sha256'] = digest(bundle)
    with pytest.raises(ValueError, match='prelabel'):
        build_page(bundle, tmp_path / 'bad.html', mode='pairs')


def test_blind_serialized_bundle_matches_provider_schema(built, bundle):
    path = built(bundle, blind=True)
    wire = json.loads(path.read_text().split('<script id="bundle-data" type="application/json">')[1].split('</script>')[0])
    validate('review-bundle', wire['bundle'])
    assert wire['bundle']['mode'] == 'blind'
    assert all('prelabel' not in item for item in wire['bundle']['items'])


def test_blind_page_does_not_ship_suggested_cells(built):
    bundle = make_bundle('pages', count=1)
    bundle['items'][0]['payload']['data']['cells'] = [{'table_id': 't', 'r': 0, 'c': 0, 'bbox_norm': [0.1, 0.1, 0.4, 0.4], 'text': 'LEAK-SUGGESTED-CELL', 'value_num': None, 'unit': None}]
    target = built(reseal(bundle), mode='pages', blind=True)
    assert 'LEAK-SUGGESTED-CELL' not in target.read_text()


def test_raster_hash_is_checked_at_build_and_open(page, tmp_path):
    from labelling.build_pages import build_page
    bundle = make_bundle('pages', count=1)
    target = tmp_path / 'page.html'
    with pytest.raises(ValueError, match='asset hash'):
        build_page(bundle, target, mode='pages', assets={IMAGE_SHA: PNG + b'changed'})
    build_page(bundle, target, mode='pages', assets={IMAGE_SHA: PNG})
    text = target.read_text()
    text = text.replace('data:image/png;base64,iVBOR', 'data:image/png;base64,BBBBB')
    target.write_text(text)
    page.goto(target.as_uri())
    expect(page.get_by_role('alert')).to_contain_text('asset hash')


def test_return_revision_cannot_precede_issued_revision(page, built, tmp_path):
    bundle = make_bundle(count=1)
    bundle['items'][0]['revision'] = 4
    page.goto(built(reseal(bundle)).as_uri())
    page.keyboard.press('c')
    value = export_return(page, tmp_path)
    assert value['sessions'][0]['labels'][0]['revision'] == 4
    # Clear the local saved label by opening a fresh page context.
    value['sessions'][0]['labels'][0]['revision'] = 2
    path = tmp_path / 'stale.json'
    path.write_text(json.dumps(value))
    context = page.context.browser.new_context(accept_downloads=True)
    other = context.new_page()
    other.goto(built(reseal(bundle)).as_uri())
    other.get_by_label('Import return JSON').set_input_files(path)
    expect(other.get_by_role('alert')).to_contain_text('revision')
    context.close()


def test_answer_claim_keyboard_review_is_preserved_in_return(page, built, tmp_path):
    bundle = make_bundle('answers', count=1)
    bundle['items'][0]['payload']['data']['claims'] = [{'id': 'c1', 'text': 'Synthetic candidate claim', 'relation': 'observed', 'evidence_ids': [], 'value_refs': [], 'quote_refs': [], 'corroborated_by': [], 'independence': None}]
    page.goto(built(reseal(bundle), mode='answers').as_uri())
    page.keyboard.press('m')
    page.get_by_label('Label', exact=True).select_option('not_supported')
    page.get_by_role('button', name='Review claim c1', exact=True).click()
    page.keyboard.press('2')
    page.keyboard.press('Control+Enter')
    value = export_return(page, tmp_path)
    validate('label-return', value)
    row = value['sessions'][0]['labels'][0]
    assert row['label'] == 'not_supported'
    assert 'c1: not_supported' in row['note']


def test_blind_page_never_reuses_assisted_local_state(context, built):
    bundle = make_bundle('pages', count=1)
    bundle['items'][0]['payload']['data']['cells'] = [{'table_id': 't', 'r': 0, 'c': 0, 'bbox_norm': [0.1, 0.1, 0.4, 0.4], 'text': 'LEAK-SAVED-CELL', 'value_num': None, 'unit': None}]
    bundle = reseal(bundle)
    first = context.new_page()
    first.goto(built(bundle, mode='pages').as_uri())
    first.keyboard.press('c')
    expect(first.locator('#count')).to_have_text('1 / 1 saved')
    second = context.new_page()
    second.goto(built(bundle, mode='pages', blind=True).as_uri())
    expect(second.locator('#count')).to_have_text('0 / 1 saved')
    expect(second.get_by_label('Annotation JSON')).not_to_contain_text('LEAK-SAVED-CELL')


def test_resolved_offline_evidence_is_inert_and_recorded(page, built, tmp_path):
    bundle = make_bundle(count=1)
    evidence_id = item_id(90)
    bundle['items'][0]['payload']['data']['evidence_ids'] = [evidence_id]
    attack = '<img src="https://invalid.example" onerror="window.ATTACKED=true">'
    resolution = {
        'kind': 'passage', 'source': {'source_id': item_id(91), 'publisher_label': 'Synthetic publisher', 'title': 'Synthetic offline source', 'edition_ref': 'synthetic'},
        'artifact_sha': 'a' * 64, 'selector': example('locator'), 'quote_exact': attack,
        'retention': 'original_bytes', 'display': 'excerpt', 'strength': 'text_layer_verified',
        'known_from': '2026-11-15T00:00:00Z', 'stored_at': '2026-11-15T00:00:00Z', 'processed_at': '2026-11-15T00:00:00Z',
        'publisher_url': 'https://example.invalid/source', 'viewer_payload': {'kind': 'news', 'text': attack, 'xpath': '/html/body/p', 'publisher_url': 'https://example.invalid/source'},
    }
    page.goto(built(reseal(bundle), evidence={evidence_id: resolution}).as_uri())
    expect(page.get_by_text('Synthetic offline source', exact=True)).to_be_visible()
    expect(page.get_by_text(attack, exact=True)).to_be_visible()
    assert page.evaluate('window.ATTACKED === undefined')
    page.keyboard.press('c')
    row = export_return(page, tmp_path)['sessions'][0]['labels'][0]
    assert row['evidence_opened'] == [evidence_id]


def test_canonical_null_note_import_is_lossless(page, built, bundle, tmp_path):
    returned = example('label_return')
    returned.update(bundle_sha256=bundle['bundle_sha256'], labeller=bundle['assignee'])
    returned['sessions'][0].update(kind='pairs', input_sha256=bundle['bundle_sha256'])
    returned['sessions'][0]['labels'][0].update(item_id=bundle['items'][0]['item_id'], label='yes', human_confirmed=True)
    validate('label-return', returned)
    path = tmp_path / 'canonical.json'
    path.write_text(json.dumps(returned))
    page.goto(built(bundle).as_uri())
    page.get_by_label('Import return JSON').set_input_files(path)
    expect(page.locator('#count')).to_have_text('1 / 3 saved')
    assert export_return(page, tmp_path)['sessions'] == returned['sessions']


def test_public_empty_return_is_rejected(page, built, bundle, tmp_path):
    returned = example('label_return')
    returned.update(bundle_sha256=bundle['bundle_sha256'], labeller=bundle['assignee'])
    returned['sessions'][0].update(kind='pairs', input_sha256=bundle['bundle_sha256'], labels=[])
    path = tmp_path / 'empty.json'
    path.write_text(json.dumps(returned))
    page.goto(built(bundle).as_uri())
    page.get_by_label('Import return JSON').set_input_files(path)
    expect(page.get_by_role('alert')).to_be_visible()
    expect(page.locator('#count')).to_have_text('0 / 3 saved')


def test_page_source_identity_cannot_be_edited(page, built, tmp_path):
    bundle = make_bundle('pages', count=1)
    page.goto(built(bundle, mode='pages').as_uri())
    page.keyboard.press('c')
    original = export_payload(page, tmp_path)
    page.get_by_role('button', name='Needs change [M]').click()
    changed = copy.deepcopy(original)
    changed['artifact_sha256'] = 'b' * 64
    page.get_by_label('Annotation JSON').fill(json.dumps(changed))
    page.keyboard.press('Control+Enter')
    expect(page.get_by_role('alert')).to_contain_text('identity')
    assert export_payload(page, tmp_path) == original


@pytest.mark.parametrize('mode', ['cases', 'pages'])
def test_unsure_golden_assignment_stays_a_draft(page, built, tmp_path, mode):
    bundle = make_bundle(mode, count=1)
    bundle['pool'] = 'golden_core'
    page.goto(built(reseal(bundle), mode=mode, blind=True).as_uri())
    page.get_by_label('Label', exact=True).select_option('unsure')
    page.get_by_label('Unsure reason', exact=True).select_option('insufficient_information')
    page.keyboard.press('Control+Enter')
    expect(page.locator('#count')).to_have_text('1 / 1 saved')
    row = export_return(page, tmp_path)['sessions'][0]['labels'][0]
    assert row['confirmation'] == 'unsure'
    payload = export_payload(page, tmp_path)
    validate('golden-case' if mode == 'cases' else 'page-gold', payload)
    assert payload['pool'] == 'dev' and payload['human_confirmed'] is False

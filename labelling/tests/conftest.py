"""Synthetic inputs derived from the merged lane C provider contracts."""

import copy
import hashlib
import json
import os
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parents[2]
PNG = bytes.fromhex('89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de0000000c49444154789c63f8ffff3f0005fe02fe0def46b80000000049454e44ae426082')
IMAGE_SHA = hashlib.sha256(PNG).hexdigest()


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def item_id(number):
    return f"00000000-0000-4000-8000-{number:012d}"


def example(name):
    manifest = json.loads((REPO / 'contracts/examples/manifest.json').read_text())
    return copy.deepcopy(next(entry['instance'] for entry in manifest['examples'] if entry['name'] == name and entry['valid']))


def make_bundle(mode='pairs', count=3, role='editor'):
    result = example('review_bundle')
    result.update(mode='assisted', assignee='labeller-1', assignee_role=role, pool='dev')
    template = result['items'][0]
    result['items'] = []
    for number in range(1, count + 1):
        item = copy.deepcopy(template)
        item.update(item_id=item_id(number), item_kind={'pairs': 'match.contract_implements_project', 'pages': 'parse.page_gold', 'cases': 'eval.golden_case', 'answers': 'judge.answer'}[mode], revision=1)
        if mode == 'pairs':
            data = item['payload']['data']
            data.update(subject_label=f'Synthetic pair {number}: same project?', object_label='Synthetic West', evidence_ids=[])
            labels = ['yes', 'no', 'unsure', 'related']
        elif mode == 'pages':
            data = example('page_gold')
            data.update(pool='dev', human_confirmed=False, confirmed_by=None, confirmed_at=None, image_sha_view=IMAGE_SHA)
            labels = ['confirmed', 'unsure']
        elif mode == 'cases':
            data = example('golden_case')
            data.update(pool='dev', human_confirmed=False, confirmed_by=None, confirmed_at=None, question='Synthetic case question')
            labels = ['confirmed', 'unsure']
        else:
            data = example('golden_case')['expected_answer']
            labels = ['supports', 'not_supported', 'cannot_tell', 'partial']
        item['payload'] = {'kind': mode, 'data': data}
        item['label_space'] = labels
        prelabel = example('prelabel')
        prelabel.update(item_id=item['item_id'], model_family='synthetic-proposer-family', proposed_labels=[{'field': 'label', 'label': labels[0]}])
        item['prelabel'] = prelabel
        result['items'].append(item)
    return reseal(result)


@pytest.fixture
def bundle():
    return make_bundle()


def reseal(bundle):
    result = copy.deepcopy(bundle)
    for item in result['items']:
        item['payload_sha256'] = digest(item['payload'])
        if 'prelabel' in item:
            item['prelabel']['input_sha256'] = item['payload_sha256']
    result.pop('bundle_sha256', None)
    result['bundle_sha256'] = digest(result)
    return result


@pytest.fixture(scope='module')
def browser():
    # Stop the sync driver's event loop before another lane starts its browser.
    with sync_playwright() as playwright:
        executable = os.environ.get('LA_CHROMIUM_EXECUTABLE')
        if not executable:
            cached = sorted((Path.home() / 'Library/Caches/ms-playwright').glob('chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'))
            executable = str(cached[-1]) if cached else None
        browser = playwright.chromium.launch(executable_path=executable, headless=True)
        yield browser
        browser.close()


@pytest.fixture
def context(browser):
    context = browser.new_context(accept_downloads=True, viewport={'width': 1440, 'height': 1000})
    yield context
    context.close()


@pytest.fixture
def built(tmp_path):
    def build(bundle, mode='pairs', **kwargs):
        from labelling.build_pages import build_page
        target = tmp_path / f'{mode}.html'
        build_page(bundle, target, mode=mode, assets={IMAGE_SHA: PNG}, **kwargs)
        return target
    return build


@pytest.fixture
def page(context):
    page = context.new_page()
    page.set_default_timeout(5000)
    yield page
    page.close()


def export_return(page, tmp_path):
    with page.expect_download() as downloaded:
        page.get_by_role('button', name='Export JSON', exact=True).click()
    path = tmp_path / 'return.json'
    downloaded.value.save_as(path)
    return json.loads(path.read_text())


def export_payload(page, tmp_path):
    with page.expect_download() as downloaded:
        page.get_by_role('button', name='Export corrected payload', exact=True).click()
    path = tmp_path / 'payload.json'
    downloaded.value.save_as(path)
    return json.loads(path.read_text())

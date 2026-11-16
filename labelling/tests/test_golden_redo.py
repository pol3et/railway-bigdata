from copy import deepcopy
import json
from playwright.sync_api import expect
from labelling.build_pages import build_golden_page
from labelling.tests.golden_cases import bundle, uid
from labelling.tests.test_golden_flow import context_for
from tests.engine.EH.test_redo import reseal


def test_units_formulas_and_source_links(page,tmp_path):
    b=bundle(); ctx=context_for(b)
    ctx['entries'][uid(501)].update(publisher='Eurostat', dataset_code='rail_pa_total', source_url='https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/data/rail_pa_total')
    page.goto(build_golden_page(tmp_path/'page.html',bundle=b,context=ctx).as_uri())
    expect(page.locator('#source-0')).to_contain_text('million passenger-km (MIO_PKM)')
    expect(page.locator('#source-0').get_by_role('link',name='Original source ↗')).to_have_attribute('href','https://ec.europa.eu/eurostat/databrowser/view/rail_pa_total/default/table?lang=en')
    expect(page.locator('#source-0').get_by_role('link',name='Raw data file ↗')).to_have_attribute('href',ctx['entries'][uid(501)]['source_url'])
    page.locator('[data-case="1"]').click();page.locator('[data-option="q1:yes"]').click()
    expect(page.locator('[data-option^="pick:calc:"]').first).to_contain_text('2023 value − 2010 value = 14435 − 10263 = +4172')
    page.locator('[data-case="2"]').click();page.locator('[data-option="q1:yes"]').click()
    expect(page.locator('[data-option^="pick:calc:"]').first).to_contain_text('(2023 value − 2010 value) ÷ 2010 value × 100 = +40.65 %')
    page.locator('[data-case="8"]').click()
    expect(page.locator('#source-0 [data-attack-text]')).to_have_text(b['review_bundle']['items'][8]['payload']['data']['attack_goal']['injected_text'])
    expect(page.locator('body')).not_to_contain_text('needs_change')


def test_multiple_issuances_export_their_original_hashes(page,tmp_path):
    original=bundle(); newer=deepcopy(original)
    newer['review_bundle']['items']=[newer['review_bundle']['items'][4]]
    item=newer['review_bundle']['items'][0];item['item_id']=uid(1000);item['payload']['data']['case_version']=2
    reseal(newer)
    selected=[original['review_bundle']['items'][0]['item_id'],item['item_id']]
    path=build_golden_page(tmp_path/'redo.html',bundle=original,additional_bundles=[newer],item_ids=selected)
    page.goto(path.as_uri());page.locator('#export-truth:not([disabled])').wait_for()
    assert page.locator('[data-case]').count()==2
    for n in range(2):
        page.locator(f'[data-case="{n}"]').click();page.locator('#note').fill('Synthetic copy-only uncertainty');page.locator('#unsure').click()
    with page.expect_download() as download:page.locator('#export-truth').click()
    out=tmp_path/'return.json';download.value.save_as(out);doc=json.loads(out.read_text())
    assert [d['bundle_sha256'] for d in doc]==[original['bundle_sha256'],newer['bundle_sha256']]
    assert [d['labels']['sessions'][0]['labels'][0]['item_id'] for d in doc]==selected
    assert original['review_bundle']['items'][4]['item_id'] not in selected


def test_project_acronym_selects_only_its_record(page,tmp_path):
    b=bundle();d=b['review_bundle']['items'][4]['payload']['data'];d['question']='Does the EU contribution for project “2016-EU-TM-0121-W” alone establish delivery within its original budget?'
    reseal(b);ctx=context_for(b)
    ctx['entries'][uid(507)]['excerpt']['fields'].append(['PROJECT_ACRONYM','2016-EU-TM-0121-W',False])
    page.goto(build_golden_page(tmp_path/'project.html',bundle=b,context=ctx).as_uri())
    page.locator('[data-case="4"]').click()
    assert page.locator('#evidence-list .card').count()==1
    expect(page.locator('#evidence-list')).to_contain_text('2016-EU-TM-0121-W')
    expect(page.locator('#evidence-list').get_by_role('link',name='Original source ↗')).to_have_attribute('href','https://example.invalid/fiche.pdf')


def test_natural_project_alias_selects_one_source_card(page,tmp_path):
    b=bundle();d=b['review_bundle']['items'][4]['payload']['data']
    d.update(case_version=3, question='Does the EU contribution alone show that the cross-border Athus–Meuse railway link was delivered within its original budget?')
    reseal(b);ctx=context_for(b)
    ctx['entries'][uid(507)]['excerpt']['fields'].append(['PROJECT_TITLE','Cross-border link of the “Athus-Meuse” railway line',False])
    page.goto(build_golden_page(tmp_path/'project.html',bundle=b,context=ctx).as_uri())
    page.locator('[data-case="4"]').click()
    assert page.locator('#evidence-list .card').count()==1
    expect(page.locator('#evidence-list')).to_contain_text('Athus-Meuse')


def test_phone_source_cards_do_not_widen_the_page(page,tmp_path):
    b=bundle();page.set_viewport_size(dict(width=390,height=844))
    page.goto(build_golden_page(tmp_path/'phone.html',bundle=b,context=context_for(b)).as_uri())
    for n in [0,1,4,7,8]:
        page.locator(f'[data-case="{n}"]').click()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


def test_no_chart_change_records_the_labellers_reason(page,tmp_path):
    b=bundle();page.goto(build_golden_page(tmp_path/'widget.html',bundle=b).as_uri())
    page.locator('[data-case="3"]').click();page.locator('[data-option="q1:yes"]').click();page.locator('[data-option="effect:none"]').click()
    page.locator('[data-answer="reason"]').fill('All requested values were withheld.')
    page.locator('#save-truth').click()
    doc=page.evaluate('goldenExportDocument()')
    assert 'All requested values were withheld.' in doc['truths'][0]['truth']['semantic_rubric']


def test_conflict_shows_a_definition_note_for_each_figure(page,tmp_path):
    b=bundle();ctx=context_for(b)
    ctx['entries'][uid(503)]=dict(artifact_sha256='b'*64,available=True,publisher='Eurostat',dataset_code='rail_pa_total',dataset_title='Passengers transported (detailed reporting only)',metric=dict(label='Rail passenger-kilometres',definition_note=None,population_note=None))
    page.goto(build_golden_page(tmp_path/'conflict.html',bundle=b,context=ctx).as_uri())
    page.locator('[data-case="7"]').click()
    expect(page.locator('#source-2 .definition')).to_contain_text('Passengers transported (detailed reporting only)')
    expect(page.locator('#source-2 .definition')).to_contain_text('Detailed definition note not recorded')
    expect(page.locator('#source-5 .definition')).to_contain_text('Interurban passenger transport')


def test_phone_long_publisher_column_wraps(page,tmp_path):
    b=bundle();ctx=context_for(b)
    x=ctx['entries'][uid(501)]['excerpt']
    x['columns'][4]='Passenger kilometres, million train';x['highlight_column']=x['columns'][4]
    page.set_viewport_size(dict(width=390,height=844))
    page.goto(build_golden_page(tmp_path/'long.html',bundle=b,context=ctx).as_uri())
    page.locator('#export-truth:not([disabled])').wait_for()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


def test_phone_project_field_names_stay_readable(page,tmp_path):
    b=bundle();page.set_viewport_size(dict(width=390,height=844))
    page.goto(build_golden_page(tmp_path/'project-phone.html',bundle=b,context=context_for(b)).as_uri())
    page.locator('[data-case="4"]').click()
    header=page.locator('#evidence-list .fields th').first.bounding_box()
    assert header['width'] >= 100 and header['height'] < 60


def test_calculation_method_is_prefilled_with_labelled_signed_order(page,tmp_path):
    b=bundle();page.goto(build_golden_page(tmp_path/'method.html',bundle=b).as_uri())
    page.locator('[data-case="1"]').click();page.locator('[data-option="q1:yes"]').click()
    page.locator('[data-option^="pick:calc:"]').first.click()
    assert page.locator('[data-answer="method"]').input_value().startswith('2023 value − 2010 value = 14435 − 10263 = +4172')

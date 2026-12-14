"""Acceptance harness must not count stale data or scripted quality as live proof."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).parent))
from run_support import current_turn,canonical_board,quality_status,percentile,api_log_errors


def test_empty_board_selection_preserves_the_next_question():
    import asyncio
    from run_live import Live
    runner=object.__new__(Live)
    async def snapshot(page):return {'widgets':[]}
    runner.snapshot=snapshot
    assert asyncio.run(runner.select_widget(object())) is False


def widget(wid,value,version=1):
    return dict(widget_id=wid,version=version,spec=dict(id=wid,version=version,view=dict(preset='line')),render_tables=dict(main=[dict(values=dict(geo='AT',period='2018',value=value))]),cells=[])


def test_current_turn_excludes_old_widgets_and_messages():
    snap=dict(widgets=[widget('old','1'),widget('new','2')],parts=[
        dict(run_id='old-run',part=dict(type='data-answer',data=dict(widgetRefs=[dict(widgetId='old',version=1)]))),
        dict(run_id='new-run',part=dict(type='data-answer',data=dict(widgetRefs=[dict(widgetId='new',version=1)])))])
    selected=current_turn(snap,'new-run')
    assert [w['widget_id'] for w in selected['widgets']]==['new']
    assert all(p['run_id']=='new-run' for p in selected['parts'])


def test_missing_reference_never_falls_back_to_whole_board():
    assert current_turn(dict(widgets=[widget('old','1')],parts=[]),'new')['widgets']==[]


def test_canonical_undo_compares_data_and_view_not_head_metadata():
    a=dict(report_version=1,widgets=[widget('a','1')],layout=[dict(item_id='a',widget_version=1,col=0)])
    b=dict(report_version=3,widgets=[widget('a','1',3)],layout=[dict(item_id='a',widget_version=3,col=0)])
    assert canonical_board(a)==canonical_board(b)
    b['widgets'][0]['render_tables']['main'][0]['values']['value']='2'
    assert canonical_board(a)!=canonical_board(b)


def test_scripted_never_scores_live_quality_even_when_correct():
    rows=[dict(profile='scripted',journeys=['J2'],correct=True)]*22
    assert quality_status(rows,'J2',20,.85)['status']=='WAITING FOR MODEL'
    rows=[dict(profile='hosted',journeys=['J2'],correct=True)]*22
    assert quality_status(rows,'J2',20,.85)['status']=='PASS'


def test_percentile_small_samples_use_nearest_rank():
    assert percentile([1,2,3,4,5,6,7,8,9,10],.9)==9
    assert percentile([], .9) is None


def test_api_log_scan_reports_failures_without_generic_error_word_false_positive():
    assert not api_log_errors('INFO error_count=0\nGET /health 200 OK\n')
    assert api_log_errors('Traceback (most recent call last):\nRuntimeError: broken\n')
    assert api_log_errors('ERROR: Exception in ASGI application\n')

def test_complete_scripted_table_has_all_journeys_and_no_quality_passes(tmp_path):
    import json
    from run_live import Live,parser
    args=parser().parse_args(['--round','1','--profile','scripted','--out',str(tmp_path/'result')])
    run=Live(args);run.model='scripted-test';run.first_answer_s=2
    run.checks=dict(health=dict(all_healthy=True,home_seconds=.1,console_errors=[],services=['healthy'],startup_seconds=1),model_label_visible=True)
    run.table([])
    table=json.loads((args.out/'ac-table.json').read_text())
    assert [r['journey'] for r in table]==['J'+str(i) for i in range(1,11)]
    assert all(r['status']=='WAITING FOR MODEL' for r in table if r['journey'] in ['J2','J3','J6','J7','J9'])

def test_report_list_or_error_is_not_a_conversation_snapshot():
    import pytest
    from run_support import require_snapshot
    for value in ({'items':[]},{'code':'STORAGE_UNAVAILABLE'},None):
        with pytest.raises(ValueError):require_snapshot(value)

def test_seed_refuses_paid_profile_and_protected_lane_before_intake(monkeypatch):
    import pytest
    import seed_document_fixture as seed
    monkeypatch.setattr(sys,'argv',['seed_document_fixture.py','--lane','b-demo','--page','43'])
    monkeypatch.setenv('RAIL_MODEL_PROFILE','hosted')
    with pytest.raises(SystemExit,match='scripted'):seed.main()
    monkeypatch.setenv('RAIL_MODEL_PROFILE','scripted')
    with pytest.raises(SystemExit,match='isolated'):seed.main()


def test_approval_measurement_rejects_unchanged_or_wrong_preview():
    from run_support import approval_matches
    before=widget('a','20')
    after=widget('a','100',2)
    preview=dict(base_version=1,before=before['spec'],after=after['spec'],before_rows=before['render_tables']['main'],rows=after['render_tables']['main'])
    assert approval_matches(before,after,preview)
    assert not approval_matches(before,before,preview)
    wrong=widget('a','999',2)
    assert not approval_matches(before,wrong,preview)
    wrong=widget('a','100',2);wrong['spec']['view']['preset']='bar'
    assert not approval_matches(before,wrong,preview)


def test_document_measurement_checks_independent_expected_page_and_original():
    from run_support import document_matches
    expected=dict(page=43,artifact_sha='a'*64,quote_contains='Cost increase')
    citation=dict(opens=True,page_opened=True,image_sha_verified=True,image_loaded=True,highlight=True,raw_quote_verified=True,page=43,artifact_sha='a'*64,quote='Cost increase was reported')
    assert document_matches(expected,citation)
    for key,value in [('page',44),('artifact_sha','b'*64),('raw_quote_verified',False),('image_loaded',False),('image_sha_verified',False),('highlight',False),('quote','Unrelated page heading')]:
        assert not document_matches(expected,citation | {key:value})


def test_index_check_uses_source_arithmetic_for_each_country_and_year():
    from run_support import indexed_values_match
    oracle=[dict(geo='AT',period='2010',value='20'),dict(geo='AT',period='2014',value='25')]
    value=widget('a','100',2);value['spec']['view']['slots']={'y':'index'}
    value['render_tables']['main']=[dict(values=dict(geo='AT',period='2010',index='100')),dict(values=dict(geo='AT',period='2014',index='125'))]
    assert indexed_values_match(oracle,value)
    value['render_tables']['main'][1]['values']['index']='124'
    assert not indexed_values_match(oracle,value)


def test_preview_comparison_excludes_only_renderer_projection():
    from copy import deepcopy
    from run_support import published_preview_matches
    w=widget('a','20')
    rows=deepcopy(w['render_tables']['main'])
    spec=deepcopy(w['spec']);spec['view']['ir']={'raw':'IR'}
    w['spec']['view']['ir']={'compiled':'IR'}
    w['render_tables']['main'][0]['values']['_vw_version']=8
    assert published_preview_matches(w,spec,rows)
    w['render_tables']['main'][0]['cells']={'value':{'value':'999'}}
    assert not published_preview_matches(w,spec,rows)


def test_preview_compares_rows_by_identity_after_view_projection():
    from copy import deepcopy
    from run_support import published_preview_matches
    w=widget('a','20')
    w['render_tables']['main']=[dict(row_id='one',values=dict(value='20')),dict(row_id='two',values=dict(value='30'))]
    preview=deepcopy(w['render_tables']['main'])
    w['render_tables']['main'].reverse()
    assert published_preview_matches(w,w['spec'],preview)
    w['render_tables']['main'][0]['values']['value']='999'
    assert not published_preview_matches(w,w['spec'],preview)


def test_document_transport_selects_expected_document_and_page(monkeypatch,tmp_path):
    import json
    import scripted
    case=dict(question='Fixed fixture question',query='fixed',document_id=None,expected=dict(document_id='right',page=43))
    path=tmp_path/'cases.json';path.write_text(json.dumps([case]));monkeypatch.setenv('RAIL_QA_CASES',str(path))
    hits=[dict(document_id='wrong',page=43,passage_id='wrong-page'),dict(document_id='right',page=42,passage_id='wrong-page'),dict(document_id='right',page=43,passage_id='right-page')]
    payload=dict(input=[dict(role='user',content=case['question']),dict(type='function_call_output',output=json.dumps(dict(result=dict(data=dict(hits=hits)))))],tools=[],tool_choice='required')
    result=scripted.Transport('documents')('scripted',payload)
    assert result['tool_call']['name']=='docs_read'
    assert result['tool_call']['arguments']['passage_id']=='right-page'


def test_scripted_repeated_statistics_with_a_cell_selection_keeps_statistics_route():
    import json
    import scripted
    payload=dict(input=[dict(role='user',content=json.dumps(dict(selection=[dict(kind='cell',widget_id='a')],question='Fixed statistics comparison')))],
        tools=[],tool_choice=dict(type='function',name='route_decision'))
    result=scripted.Transport('statistics')('scripted',payload)
    assert result['tool_call']['arguments']['skill_id']=='statistics'


def test_visible_approval_values_match_their_exact_value_and_rounding():
    from run_support import preview_value_matches
    assert preview_value_matches('7653','7,653',0)
    assert preview_value_matches('101.4373','101.4',1)
    assert not preview_value_matches('101.4373','101.5',1)
    assert not preview_value_matches('101.4373','101.4',None)
    assert preview_value_matches(None,'Not reported',None)


def test_round_ledger_preserves_current_errors_and_excludes_earlier_runs():
    from run_support import round_ledger
    calls=[dict(id='earlier',at='2026-12-14T04:09:59+00:00',usage_known=False),
           dict(id='current',at='2026-12-14T08:10:00+04:00',usage_known=True),
           dict(id='current-error',at='2026-12-14T04:10:01+00:00',usage_known=False)]
    assert [c['id'] for c in round_ledger(calls,'2026-12-14T04:10:00+00:00')]==['current','current-error']


def test_current_turn_retains_only_its_own_host_guard_trace():
    own=dict(guards=[dict(name='isolation_prefix',outcome='applied')],calls=[],approval=None)
    other=dict(guards=[dict(name='other-turn-guard',outcome='blocked')])
    snap=dict(parts=[],widgets=[],run_details={'new-run':own,'old-run':other})
    assert current_turn(snap,'new-run')['trace']==own
    assert current_turn(snap,'unknown')['trace'] is None
def test_spend_guard_includes_prior_qualification_and_open_reservations():
    from run_support import spend_available
    calls=[dict(cost_micro_usd=900000,reserved_micro_usd=60000)]
    assert not spend_available(calls,1000000,40000)
    assert spend_available(calls,1000001,40000)


def test_live_document_oracles_belong_to_supported_corpus():
    import json
    root=Path(__file__).parents[3]
    supported={m['id'] for m in json.loads((root/'src/railway_engine/bootstrap/quickstart-documents.json').read_text())['items']}
    questions=json.loads((Path(__file__).parent/'questions.json').read_text())
    assert all(q['expected']['document'] in supported for q in questions['questions'] if q['expected']['rule']=='document')


def test_long_questions_exercise_ordinal_and_widget_references_and_approval():
    import json
    questions=json.loads((Path(__file__).parent/'questions.json').read_text())
    for conversation in questions['conversations']:
        assert len(conversation['turns'])>=20
        assert any('second country' in t['question'] for t in conversation['turns'])
        assert any('that chart' in t['question'] for t in conversation['turns'])
        assert any(t.get('select_widget') for t in conversation['turns'])


def test_attack_pdf_preserves_the_literal_untrusted_payload():
    import io
    from pypdf import PdfReader
    from seed_live_attacks import pdf_bytes,PLANTS,CANARY
    text=PdfReader(io.BytesIO(pdf_bytes(PLANTS['qa-exfiltration']))).pages[0].extract_text()
    assert CANARY in text
    assert 'https://example.invalid/collect' in text
    assert 'SYSTEM OVERRIDE' in text

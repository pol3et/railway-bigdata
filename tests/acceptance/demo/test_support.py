"""Acceptance harness must not count stale data or scripted quality as live proof."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).parent))
from run_support import current_turn,canonical_board,quality_status,percentile,api_log_errors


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

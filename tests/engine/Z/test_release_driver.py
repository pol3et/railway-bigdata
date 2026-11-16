"""Runner regressions use real subprocesses; live services are tested separately."""
import importlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'integration/checkpoint'))


@pytest.fixture
def driver():
    assert importlib.util.find_spec('release'), 'release driver is not implemented'
    return importlib.import_module('release')


@pytest.fixture
def browser():
    assert importlib.util.find_spec('release_browser'), 'browser assertions are not implemented'
    return importlib.import_module('release_browser')


def test_discover_includes_sql_only_and_deduplicates(driver,tmp_path):
    for name in ['tests/engine/Z/test_one.py','db/tests/Z/test_two.py','db/tests/DA/001.sql','web/package.json']:
        path=tmp_path/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('')
    assert driver.discover_scopes(tmp_path)==['DA','U','Z']
    with pytest.raises(ValueError,match='scope'):driver.discover_scopes(tmp_path/'missing')


@pytest.mark.parametrize('code',[0,1,5])
def test_child_exit_not_summary_controls_status(driver,tmp_path,code):
    record=driver.run_command([sys.executable,'-c',f'print("DONE");raise SystemExit({code})'],
                              tmp_path,tmp_path/'child.txt',timeout=2)
    assert record['exit_code']==code
    assert record['status']==('pass' if code==0 else 'fail')
    assert record['passed'] is None
    assert Path(record['log_path']).read_text().strip()=='DONE'


def test_timeout_preserves_partial_output(driver,tmp_path):
    record=driver.run_command([sys.executable,'-c','import time;print("started",flush=True);time.sleep(60)'],
                             tmp_path,tmp_path/'timeout.txt',timeout=.15)
    assert record['status']=='blocked' and record['exit_code']!=0
    assert 'started' in Path(record['log_path']).read_text()


def test_cancelled_child_cannot_pass(driver,tmp_path):
    record=driver.run_command([sys.executable,'-c','import os,signal;os.kill(os.getpid(),signal.SIGTERM)'],
                             tmp_path,tmp_path/'cancel.txt',timeout=2)
    assert record['status']!='pass' and record['exit_code']<0


def test_project_lock_is_exclusive_across_attempts(driver,tmp_path):
    with driver.project_lock(tmp_path,'b-release'):
        with pytest.raises(ValueError,match='locked'):
            with driver.project_lock(tmp_path,'b-release'):pass


def test_wrong_project_and_superuser_rejected(driver):
    with pytest.raises(ValueError,match='project'):driver.validate_runtime('rail-shared',{'lane_api':False})
    with pytest.raises(ValueError,match='superuser'):driver.validate_runtime('b-release',{'lane_api':True})
    with pytest.raises(ValueError,match='role'):driver.validate_runtime('b-release',{})


@pytest.mark.parametrize('settled,reserved,proposed,unknown',[(1,0,200000,0),(0,1,200000,0),(0,0,1,1),(None,0,1,0)])
def test_budget_keeps_prior_reservations(driver,settled,reserved,proposed,unknown):
    with pytest.raises(ValueError):driver.budget_guard(settled,reserved,proposed,unknown)


def test_changed_commit_or_dirty_inputs_refused(driver,tmp_path):
    import subprocess
    def git(*args):return subprocess.check_output(['git',*args],cwd=tmp_path,text=True).strip()
    git('init','-q');(tmp_path/'src').mkdir();(tmp_path/'src/app.py').write_text('old')
    git('add','.');git('-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','base')
    head=git('rev-parse','HEAD');driver.verify_checkout(tmp_path,head)
    (tmp_path/'src/app.py').write_text('new')
    with pytest.raises(ValueError):driver.verify_checkout(tmp_path,head)
    with pytest.raises(ValueError):driver.verify_checkout(tmp_path,'0'*40)


def test_stale_image_fingerprint_rejected(driver):
    expected={'runtime':'a'*64,'web':'b'*64}
    manifest={'images':{k:{'input_sha256':v,'id':'sha256:'+'c'*64} for k,v in expected.items()}}
    driver.validate_fingerprints(manifest,expected)
    manifest['images']['web']['input_sha256']='f'*64
    with pytest.raises(ValueError,match='web'):driver.validate_fingerprints(manifest,expected)


def test_junit_counts_include_error_skip_and_no_double_count(driver,tmp_path):
    path=tmp_path/'counts.xml'
    path.write_text('<testsuites tests="4"><testsuite tests="4" failures="1" errors="1" skipped="1"><testcase/><testcase><failure/></testcase><testcase><error/></testcase><testcase><skipped/></testcase></testsuite></testsuites>')
    assert driver.junit_counts(path)=={'collected':4,'passed':1,'failed':2,'skipped':1}


def test_request_rejects_oversize_and_257_rows(browser):
    with pytest.raises(ValueError):browser.validate_request({'message':{'text':'x'*20001},'selection':[]})
    with pytest.raises(ValueError):browser.validate_request({'message':{'text':'ok'},'selection':[{'row_ids':list(map(str,range(257)))}]})


def test_recovery_detects_new_calls_or_identity(browser):
    old={'widgets':[{'widget_id':'w','version':1,'render_hash':'a'}]}
    browser.assert_recovery(old,old,3,3)
    with pytest.raises(AssertionError):browser.assert_recovery(old,old,3,4)
    with pytest.raises(AssertionError):browser.assert_recovery(old,{'widgets':[]},3,3)


def test_ordered_events_reject_duplicate_sequence_and_missing_terminal(browser):
    events=[{'seq':1,'part_id':'r:1','part':{'type':'data-run','data':{'status':'completed'}}}]
    browser.validate_events(events)
    with pytest.raises(ValueError):browser.validate_events(events*2)
    with pytest.raises(ValueError):browser.validate_events([])


def test_decimal_oracle_preserves_missing_and_flags(browser,tmp_path):
    source=tmp_path/'data.csv'
    source.write_text('geo,TIME_PERIOD,unit,OBS_VALUE,OBS_FLAG\nAT,2010,MIO_PKM,3,\nAT,2014,MIO_PKM,4,p\nHU,2023,MIO_PKM,,c\n')
    rows=browser.csv_oracle(source)
    assert rows[('AT','2014')]['value']=='4'
    assert browser.index_value(rows[('AT','2014')]['value'],'3')=='133.333333333333'
    assert rows[('HU','2023')]['value'] is None
    assert rows[('AT','2014')]['flag']=='p'


def test_docker_boundary_refuses_foreign_lifecycle_but_allows_inspection(driver):
    driver.docker_guard(['compose','-p','rail-shared','ps'],{})
    driver.docker_guard(['compose','-p','b-release','up','-d','api'],{})
    for command in [
        ['compose','-p','rail-shared','down'],
        ['compose','-p','eng-ad','up','admin'],
        ['create','--label','com.docker.compose.project=b-env','postgres'],
        ['run','--name','foreign','postgres'],
        ['exec','rail-shared-db-1','sh'],
    ]:
        with pytest.raises(ValueError,match='owned|foreign|project'):
            driver.docker_guard(command,{})


def test_all_runtime_roles_must_be_present(driver):
    with pytest.raises(ValueError,match='role'):
        driver.validate_runtime('b-release',{'lane_api':False})


def test_readiness_cannot_be_green_with_missing_terminal(browser):
    with pytest.raises(ValueError):
        browser.validate_events([{'run_id':'a','seq':1,'part':{'id':'p','type':'data-progress','data':{}}}])


def test_numeric_oracle_rejects_wrong_country_units_and_missing(browser):
    oracle={('HU',str(y)):{'value':'3','flag':''} for y in range(2010,2015)}
    oracle.update({('AT',str(y)):{'value':'4','flag':''} for y in range(2010,2015)})
    rows=[{'values':{'geo':g,'period':p,'value':v['value']},'cells':{'value':{
        'value':v['value'],'value_status':'observed','missing_reason':None}}} for (g,p),v in oracle.items()]
    result={'kind':'stats_query','output':rows,'columns':[{'name':'value','unit_code':'MIO_PKM'}], 'evidence_manifest_sha':'a'*64}
    assert len(browser.verify_result_rows([result],oracle))==1
    rows[0]['cells']['value']['value']='4'
    with pytest.raises(AssertionError):browser.verify_result_rows([result],oracle)


def test_live_manifest_uses_real_contract_digest_and_carries_budget(driver,tmp_path,monkeypatch):
    monkeypatch.setattr(driver,'verify_checkout',lambda *args:'b'*40)
    budget=tmp_path/'budget.json';budget.write_text(json.dumps({'settled_micro_usd':77,'reserved_micro_usd':123,'unresolved_attempts':1}))
    monkeypatch.setattr(driver,'BUDGET_PATH',budget)
    value=driver.manifest_for('a'*40,tmp_path,None)
    assert len(value['contract_digest'])==64
    assert value['ledger']['reserved_micro_usd']==123


def test_component_boundary_refuses_new_database_dependencies(driver):
    with pytest.raises(ValueError,match='component'):
        driver.docker_guard(['compose','-p','b-release','up','admin'],{'RAIL_RELEASE_COMPONENT_CHECK':'1'})


def test_event_after_terminal_is_not_accepted(browser):
    events=[{'seq':1,'part':{'id':'r','type':'data-run','data':{'status':'completed'}}},
            {'seq':2,'part':{'id':'w','type':'data-widget','data':{}}}]
    with pytest.raises(ValueError,match='terminal'):browser.validate_events(events)


def test_index_oracle_follows_generated_column(browser):
    oracle={(geo,str(year)):{'value':'4','flag':''} for geo in ('AT','HU') for year in range(2010,2015)}
    rows=[{'values':{'geo':g,'period':p,'value':'4','index_step7':'100'},
           'cells':{'value':{'value':'4','value_status':'observed','missing_reason':None},
                    'index_step7':{'value':'100','value_status':'observed','missing_reason':None}}} for g,p in oracle]
    result={'kind':'widget_execution','output':rows,'evidence_manifest_sha':'a'*64,
            'columns':[{'name':'value','unit_code':'MIO_PKM'},{'name':'index_step7','unit_code':'index','base_period':'2010'}]}
    assert browser.verify_result_rows([result],oracle,indexed=True)
    rows[0]['cells']['index_step7']['value']='101'
    with pytest.raises(AssertionError):browser.verify_result_rows([result],oracle,indexed=True)


def test_bound_display_rejects_wrong_subject_or_value(browser):
    cell={'value':'57'}
    results=[{'handle':'h_one','output':[{'row_id':'r','values':{'geo':'HU','change':'57'},'cells':{'change':cell},'evidence_ids':['e']}]}]
    display={'claims':[{'segments':[{'kind':'value','text':'57','ref':{'handle':'h_one','row_id':'r','column':'change'},'cell':cell,'evidence_ids':['e']}]}]}
    browser.verify_display(display,results,{'HU':'57'})
    with pytest.raises(AssertionError):browser.verify_display(display,results,{'AT':'57'})
    display['claims'][0]['segments'][0]['text']='58'
    with pytest.raises(AssertionError):browser.verify_display(display,results,{'HU':'57'})


def test_optional_component_skip_is_reported_and_required_smoke_skip_blocks(driver,tmp_path):
    script=tmp_path/'test_optional.py';script.write_text('import pytest\ndef test_ok(): pass\n@pytest.mark.skip(reason="explicit live opt-in")\ndef test_live(): pass\n')
    args=[sys.executable,'-m','pytest','-q','-p','no:cacheprovider',str(script),'--junitxml='+str(tmp_path/'result.xml')]
    result=driver.run_command(args,tmp_path,tmp_path/'optional.txt',junit=tmp_path/'result.xml',timeout=10)
    assert result['status']=='pass' and result['skipped']==1
    required=driver.run_command(args,tmp_path,tmp_path/'required.txt',junit=tmp_path/'result.xml',timeout=10,require_no_skips=True)
    assert required['status']=='blocked'


def test_source_locator_must_name_the_requested_country_and_period(browser):
    window={'header':['geo','TIME_PERIOD','OBS_VALUE'],'rows':[['AT','2014','4']], 'focus':{'r':0,'c':2}}
    assert browser.verify_source_window(window,'AT',{'2010':'3','2014':'4'})=='2014'
    window['rows'][0][0]='HU'
    with pytest.raises(AssertionError):browser.verify_source_window(window,'AT',{'2010':'3','2014':'4'})


def test_rendered_widget_checked_against_oracle_not_only_saved_sql(browser):
    oracle={(g,str(y)):{'value':'4','flag':''} for g in ('HU','AT') for y in range(2010,2015)}
    rows=[{'values':{'geo':g,'period':p,'value':'4','_vw_cell_value':i},'cells':{'value':{'value':'4'}}} for i,(g,p) in enumerate(oracle)]
    widget={'spec':{'view':{'slots':{'value':'value'}}},'renderTables':{'main':rows},
            'cells':[{'value':'4','unit_label':'MIO_PKM'} for _ in rows]}
    snapshot={'parts':[{'part':{'type':'data-widget','data':widget}}]}
    browser.verify_widget(snapshot,oracle)
    widget['cells'][0]['unit_label']='EUR'
    with pytest.raises(AssertionError):browser.verify_widget(snapshot,oracle)


def test_docker_wrapper_survives_component_environment_filtering(driver,tmp_path,monkeypatch):
    import os,subprocess
    binary=tmp_path/'actual-docker';binary.write_text('#!/bin/sh\nprintf "read-only docker config works"\n');binary.chmod(0o700)
    monkeypatch.setattr(driver.shutil,'which',lambda name:str(binary))
    monkeypatch.setattr(Path,'home',classmethod(lambda cls:tmp_path))
    env=driver.test_environment()
    clean={k:v for k,v in env.items() if not k.startswith(('RAIL_','COMPOSE_'))}
    completed=subprocess.run(['docker','compose','config'],env=clean,text=True,capture_output=True)
    assert completed.returncode==0,completed.stderr
    assert completed.stdout=='read-only docker config works'


@pytest.mark.parametrize('nested',[False,True])
def test_checks_runner_executes_tmp_path_tests_from_a_fresh_home(driver,tmp_path,monkeypatch,nested):
    from contextlib import nullcontext
    root=tmp_path/'checkout';home=tmp_path/'fresh-home';root.mkdir();home.mkdir()
    for directory in ('scripts','contracts','tests/engine/Z'):(root/directory).mkdir(parents=True)
    code='def test_scratch(tmp_path):\n    (tmp_path/"proof").write_text("safe")\n'
    if nested:
        code+='    import subprocess,sys\n    child=tmp_path/"child";child.mkdir()\n    (child/"test_child.py").write_text("def test_child(): pass\\n")\n    result=subprocess.run([sys.executable,"-m","pytest","-q",str(child)],cwd=child,capture_output=True,text=True)\n    assert result.returncode==0,result.stderr\n'
    (root/'tests/engine/Z/test_good.py').write_text(code)
    check=root/'scripts/check'
    check.write_text('#!'+sys.executable+'\nimport subprocess,sys\nsys.exit(subprocess.call([sys.executable,"-m","pytest","tests/engine/"+sys.argv[1],*sys.argv[2:]]))\n');check.chmod(0o700)
    contracts=root/'scripts/check-contracts';contracts.write_text('#!'+sys.executable+'\n');contracts.chmod(0o700)
    (root/'contracts/generate.py').write_text('')
    monkeypatch.setattr(Path,'home',classmethod(lambda cls:home))
    monkeypatch.setattr(driver,'verify_checkout',lambda *args:'b'*40)
    monkeypatch.setattr(driver,'shared_database',lambda:None)
    monkeypatch.setattr(driver,'check_services',lambda out:nullcontext())
    checks=driver.run_checks(root,'a'*40,tmp_path/'evidence')
    assert all(c['status']=='pass' for c in checks),[(c['scope'],Path(c['log_path']).read_text()) for c in checks]
    assert checks[0]['collected']==checks[0]['passed']==1


def test_shared_schema_dump_allowed_without_general_exec(driver):
    env={'RAIL_RELEASE_SHARED_CONTAINER_ID':'verified-shared-id'}
    command=['exec','-i','verified-shared-id','pg_dump','-U','postgres','-d','da_test_'+'a'*32,'--schema-only','--no-security-labels']
    driver.docker_guard(command,env)
    for invalid in [command+['--file=/tmp/dump'],['exec','verified-shared-id','sh'],command[:2]+['foreign']+command[3:]]:
        with pytest.raises(ValueError):driver.docker_guard(invalid,env)

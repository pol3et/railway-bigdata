"""Exact-application-revision release runner; no production code or shared lifecycle changes.

Run with the worktree's Python. All subcommands retain nonpassing evidence. The
all command is the single reproduction entry point; system never bypasses gates.
"""
from contextlib import contextmanager
from datetime import datetime, UTC
import argparse
import asyncio
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_receipt import artifact, atomic_json, atomic_text, digest, inventory, make_receipt, write_receipt, valid_project

OWNED = {'tests/integration/checkpoint/release.py', 'tests/integration/checkpoint/release_browser.py',
         'tests/integration/checkpoint/release_receipt.py', 'tests/integration/checkpoint/release_cases.json',
         'tests/engine/Z/test_release_driver.py', 'tests/engine/Z/test_release_receipt.py',
         'tests/engine/Z/test_release_environment.py'}
PROJECT = 'b-release'
BUDGET_PATH = Path.home()/'t9/<user>/data/RAILWAY/b-release/budget-state.json'
SMOKES = {'retained':['tests/engine/BS/test_retained.py'],
          'safety':['tests/engine/BE/test_actions.py','tests/engine/ST/test_http.py'],
          'recovery':['tests/engine/ST/test_recovery.py','tests/engine/BR/test_lifecycle.py','tests/engine/LU/test_turn.py']}


def now(): return datetime.now(UTC).isoformat()


def configure_project(project):
    global PROJECT, BUDGET_PATH
    if not valid_project(project): raise ValueError('invalid or protected release project')
    PROJECT = project
    BUDGET_PATH = Path.home()/'t9/<user>/data/RAILWAY'/project/'budget-state.json'


def ports():
    return {'RAIL_POSTGRES_PORT': os.environ.get('RAIL_POSTGRES_PORT', '55488'),
            'RAIL_WEB_PORT': os.environ.get('RAIL_WEB_PORT', '3488')}


def git(root, *args):
    return subprocess.check_output(['git',*args],cwd=root,text=True,stderr=subprocess.DEVNULL).strip()


def discover_scopes(root):
    root=Path(root); scopes=set()
    for base in ('tests/engine','db/tests'):
        if not (root/base).is_dir(): continue
        for folder in (root/base).iterdir():
            if folder.is_dir() and re.fullmatch('[A-Z]{1,2}',folder.name) and (
                    any(folder.glob('test_*.py')) or (base=='db/tests' and any(folder.glob('*.sql')))):
                scopes.add(folder.name)
    if (root/'web/package.json').is_file(): scopes.add('U')
    if not scopes: raise ValueError('no scopes discovered')
    return sorted(scopes)


def verify_checkout(root, head):
    if not re.fullmatch('[0-9a-f]{40}',head): raise ValueError('full application SHA required')
    try:
        git(root,'merge-base','--is-ancestor',head,'HEAD')
        changed=set(git(root,'diff','--name-only',head,'HEAD').splitlines())
        dirty=git(root,'status','--porcelain','--untracked-files=all')
    except subprocess.CalledProcessError: raise ValueError('application SHA unavailable or not an ancestor') from None
    if changed-OWNED: raise ValueError('application differs from selected SHA: '+', '.join(sorted(changed-OWNED)))
    if dirty: raise ValueError('checkout must be clean, including harness inputs')
    return git(root,'rev-parse','HEAD')


@contextmanager
def project_lock(directory, project):
    if project!=PROJECT: raise ValueError('foreign project')
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    with (directory/(project+'.lock')).open('a+') as handle:
        try: fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise ValueError('project locked by another release attempt') from None
        try: yield
        finally: fcntl.flock(handle,fcntl.LOCK_UN)


def validate_runtime(project, roles):
    if project!=PROJECT: raise ValueError('foreign project')
    if any(value is not False for value in (roles or {}).values()): raise ValueError('superuser runtime refused')
    if set(roles or {}) != {'lane_api','lane_agent','lane_evidence','lane_workspace'}: raise ValueError('runtime role proof missing')


def budget_guard(settled, reserved, proposed, unresolved):
    if any(type(x) is not int or x<0 for x in (settled,reserved,proposed,unresolved)):
        raise ValueError('unknown spend; reconciliation required')
    if unresolved: raise ValueError('unresolved paid attempt; no automatic retry')
    if settled+reserved+proposed>200000: raise ValueError('lane spend cap exceeded')


def validate_fingerprints(manifest, expected):
    for kind, value in expected.items():
        if manifest.get('images',{}).get(kind,{}).get('input_sha256')!=value:
            raise ValueError('stale '+kind+' image fingerprint')


def junit_counts(path):
    result=dict.fromkeys(('collected','passed','failed','skipped'))
    if path is None or not Path(path).is_file(): return result
    try:
        cases=ET.parse(path).getroot().findall('.//testcase')
        failed=sum(c.find('failure') is not None or c.find('error') is not None for c in cases)
        skipped=sum(c.find('skipped') is not None for c in cases)
        return dict(collected=len(cases),passed=len(cases)-failed-skipped,failed=failed,skipped=skipped)
    except (ET.ParseError,OSError): return result


def run_command(argv, root, log, *, timeout=900, env=None, junit=None, require_no_skips=False):
    """Exit codes are authoritative. Kill only the child process group on interruption."""
    log=Path(log);log.parent.mkdir(parents=True,exist_ok=True)
    status='fail'; code=None; reason=''; started=now()
    with log.open('w') as output:
        try:
            child=subprocess.Popen(argv,cwd=root,env=env,stdout=output,stderr=subprocess.STDOUT,start_new_session=True)
        except OSError as exc:
            output.write(type(exc).__name__+': executable unavailable\n');reason='executable unavailable'
        else:
            try:
                code=child.wait(timeout=timeout);status='pass' if code==0 else 'fail'
            except (subprocess.TimeoutExpired,KeyboardInterrupt) as exc:
                reason='timeout' if isinstance(exc,subprocess.TimeoutExpired) else 'interrupted'
                status='blocked'
                os.killpg(child.pid,signal.SIGTERM)
                try: child.wait(timeout=3)
                except subprocess.TimeoutExpired: os.killpg(child.pid,signal.SIGKILL);child.wait()
                code=child.returncode
                output.write('\nrelease runner: '+reason+'\n')
    counts=junit_counts(junit)
    not_run=[]
    if junit is not None and Path(junit).is_file():
        try:
            for case in ET.parse(junit).getroot().findall('.//testcase'):
                skipped=case.find('skipped')
                if skipped is not None:
                    not_run.append({'test':case.get('classname','')+'::'+case.get('name',''),
                                    'reason':skipped.get('message') or skipped.text or 'unspecified'})
        except ET.ParseError: pass
    if counts['skipped'] and (require_no_skips or counts['collected']==counts['skipped']):
        status='blocked' if status=='pass' else status
    if counts['collected']==0 and junit is not None: status='fail'
    return dict(argv=list(map(str,argv)),exit_code=code,status=status,reason=reason,**counts,
                not_run=not_run,required_skipped=(counts['skipped'] or 0) if require_no_skips else 0,
                log_path=str(log.resolve()),log_sha256=digest(log),started_at=started,finished_at=now())


def docker_guard(argv, env):
    """Refuse subprocess fixture lifecycle calls outside the assigned project."""
    if not argv: raise ValueError('Docker command missing')
    args=list(argv)
    if args[0]=='compose':
        actions={'up','down','stop','rm','restart','start','run','create','kill','build','pull'}
        if not actions.intersection(args): return
        project=env.get('COMPOSE_PROJECT_NAME')
        for flag in ('-p','--project-name'):
            if flag in args: project=args[args.index(flag)+1]
        if project!=PROJECT: raise ValueError('foreign Compose project lifecycle refused')
        if env.get('RAIL_RELEASE_COMPONENT_CHECK')=='1':
            raise ValueError('component Compose lifecycle refused; tests must use the shared database')
        if {'build','pull'}.intersection(args): raise ValueError('implicit image changes refused')
        return
    if args[0] in ('container','volume','network','image'): args=args[1:]
    if not args: raise ValueError('Docker action missing')
    if args[0] in ('inspect','ps','ls','info','version','logs','port'): return
    if args[0] in ('run','create'):
        if 'com.docker.compose.project='+PROJECT not in args:
            raise ValueError('container must be labelled with owned project')
        return
    if args[0]=='exec':
        target=next((a for a in args[1:] if not a.startswith('-')), '')
        if target==env.get('RAIL_RELEASE_SHARED_CONTAINER_ID'):
            command=args[args.index(target)+1:]
            if (args[:args.index(target)]==['exec','-i'] and len(command)==7
                    and command[:4]==['pg_dump','-U','postgres','-d']
                    and re.fullmatch(r'da_test_[0-9a-f]{32}',command[4])
                    and command[5:]==['--schema-only','--no-security-labels']): return
            raise ValueError('shared database exec requires the read-only test schema dump')
        if not target.startswith(PROJECT+'-'): raise ValueError('exec requires an owned container')
        return
    # Lifecycle by exact name only. Fixture-owned random IDs are deliberately
    # refused rather than guessing whether they belong to another running lane.
    if args[0] in ('rm','stop','start','restart','kill'):
        targets=[a for a in args[1:] if not a.startswith('-')]
        if targets and all(a.startswith(PROJECT+'-') or a.startswith(PROJECT+'_') for a in targets): return
    raise ValueError('Docker lifecycle outside owned project refused')


def guarded_docker(argv):
    try: docker_guard(argv,os.environ)
    except ValueError as exc:
        print('release Docker boundary: '+str(exc),file=sys.stderr);return 2
    os.execv(os.environ['RAIL_RELEASE_DOCKER_BINARY'],['docker',*argv])


def test_environment(shared_id=None):
    env=dict({k:v for k,v in os.environ.items() if not any(word in k for word in ('API_KEY','TOKEN','SECRET','PASSWORD','ENV_FILE'))},
             RAIL_TEST_DATABASE_URL='postgresql://postgres@127.0.0.1:55430/postgres',RAIL_TEST_LANE=PROJECT,
             COMPOSE_PROJECT_NAME=PROJECT, **ports(),
             RAIL_RELEASE_COMPONENT_CHECK='1',RAIL_EVAL_SYSTEM='0',RAIL_EVAL_LIVE='0',RAIL_LEXICAL_LIVE='0',
             PYTHONDONTWRITEBYTECODE='1',PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',PYTEST_ADDOPTS='-p no:cacheprovider',
             PYTHONPATH=str(ROOT/'src')+os.pathsep+str(ROOT),HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1')
    env.pop('RAIL_TEST_POSTGRES_PORT',None)
    folder=Path.home()/'.cache/agents/release'/PROJECT/'docker-guard';folder.mkdir(parents=True,exist_ok=True)
    wrapper=folder/'docker'
    binary=shutil.which('docker')
    atomic_text(wrapper,'#!'+sys.executable+'\nimport os,sys\nos.environ[\"RAIL_RELEASE_DOCKER_BINARY\"]='+repr(binary)+'\nos.environ[\"RAIL_RELEASE_COMPONENT_CHECK\"]=\"1\"\nos.environ[\"RAIL_RELEASE_SHARED_CONTAINER_ID\"]='+repr(shared_id or '')+'\nsys.path.insert(0,'+
                repr(str(Path(__file__).resolve().parent))+')\nimport release\nrelease.configure_project('+repr(PROJECT)+')\nraise SystemExit(release.guarded_docker(sys.argv[1:]))\n')
    wrapper.chmod(0o700)
    env['RAIL_RELEASE_DOCKER_BINARY']=binary
    temporary=Path.home()/'.cache/agents/release'/PROJECT/'tmp';temporary.mkdir(parents=True,exist_ok=True)
    env['TMPDIR']=str(temporary)
    env['PATH']=str(folder)+os.pathsep+str(ROOT/'.venv/bin')+os.pathsep+env.get('PATH','')
    env['RAIL_TEST_OCR_CONTAINER']=PROJECT+'-ocr'
    return env


def shared_database():
    from infra.containers.environment import shared_container
    return shared_container('rail-shared',55430,allow_legacy=True)


@contextmanager
def ocr_helper(out):
    image=os.environ.get('RAIL_RELEASE_OCR_IMAGE')
    if not image:
        yield
        return
    name=PROJECT+'-ocr'
    existing=subprocess.run(['docker','container','inspect',name],capture_output=True)
    if existing.returncode==0: raise ValueError('existing owned OCR helper; refuse to replace')
    record=run_command(['docker','run','-d','--pull','never','--name',name,
        '--label','com.docker.compose.project='+PROJECT,'--label','io.railway.lane='+PROJECT,
        image,'sleep','infinity'],ROOT,Path(out)/'ocr-start.txt',timeout=30)
    atomic_json(Path(out)/'ocr-helper.json',record)
    try:
        # A missing OCR image remains an explicit failing component check.
        yield
    finally:
        if record['status']=='pass':
            subprocess.run(['docker','rm','-f',name],check=True,capture_output=True)


@contextmanager
def check_services(out):
    if any(owned_resources().values()):
        raise ValueError('existing release project resources; do not risk a prior paid ledger')
    try:
        with ocr_helper(out): yield
    finally:
        atomic_json(Path(out)/'check-cleanup.json',cleanup())


def run_checks(root, head, out):
    root=Path(root);out=Path(out); harness=verify_checkout(root,head);shared=shared_database()
    scopes=discover_scopes(root)
    commands=[(s,[str(root/'scripts/check'),s]) for s in scopes]
    commands += [('contracts',[str(root/'scripts/check-contracts')]),
                 ('bindings',[sys.executable,'contracts/generate.py','--check'])]
    records=[]
    with check_services(out):
        for scope,argv in commands:
            print('CHECK '+scope,flush=True)
            junit=out/'checks'/(scope+'.xml') if scope not in ('U','bindings') else None
            env=test_environment(shared['id'] if shared else None)
            if junit:
                temporary=Path.home()/'.cache/agents/release'/PROJECT/'pytest'/scope
                temporary.parent.mkdir(parents=True,exist_ok=True)
                # CLI-only options must not leak into pytest subprocesses launched
                # by component tests from inside their own temporary directories.
                argv=[*argv,'--basetemp',str(temporary),'--junitxml',str(junit.resolve())]
            record=run_command(argv,root,out/'checks'/(scope+'.txt'),env=env,junit=junit,
                               require_no_skips=scope in ('AD','E','F','I','Q'))
            record.update(scope=scope,head=head,harness_head=harness)
            records.append(record);atomic_json(out/'checks.json',records)
            if record['reason']=='interrupted': break
            print(f"{scope}: {record['status']} exit={record['exit_code']} passed={record['passed']}",flush=True)

    verify_checkout(root,head)
    return records


def smoke(case, head, out):
    """Use only disposable runner containers attached to the existing shared DB."""
    harness=verify_checkout(ROOT,head);shared=shared_database()
    image=os.environ.get('RAIL_RELEASE_TEST_IMAGE') or os.environ.get('RAIL_RUNTIME_IMAGE')
    if not image: raise ValueError('RAIL_RELEASE_TEST_IMAGE required: existing test runtime, no implicit build')
    image_id=subprocess.check_output(['docker','image','inspect','--format','{{.Id}}',image],text=True).strip()
    raw=Path(os.environ.get('RAIL_RAW_ROOT',Path.home()/'t9/<user>/data/RAILWAY/raw')).resolve()
    marker=Path.home()/'t9/README.md'
    if not marker.is_file() or not raw.is_dir(): raise ValueError('retained mount/T9 missing')
    # Imports write provenance attachments. Copy only verified retained originals
    # into this attempt's owned drive, preserving the shared raw landing unchanged.
    from railway_engine.bootstrap.retained import default_manifest
    from railway_engine.storage import Storage
    attempt=hashlib.sha256(str(Path(out).resolve()).encode()).hexdigest()[:16]
    drive=marker.parent/'<user>/data/RAILWAY'/PROJECT/'smoke'/attempt/case
    drive.mkdir(parents=True,exist_ok=True)
    # Docker Desktop needs the nested file mountpoint to exist in the bind root.
    shutil.copyfile(marker,drive/'README.md')
    inputs=[]
    for item in default_manifest()['captures']:
        key=Storage.key(item['sha256']);source=raw/key;target=drive/'raw'/key
        if source.stat().st_size!=item['byte_count'] or digest(source)!=item['sha256']:
            raise ValueError('retained smoke input hash/size differs: '+item['item_key'])
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(source,target)
        if digest(target)!=item['sha256']: raise ValueError('retained smoke copy differs')
        inputs.append(dict(item_key=item['item_key'],sha256=item['sha256'],byte_count=item['byte_count']))
    name=PROJECT+'-smoke-'+case
    folder=Path(out)/'smoke'/case;folder.mkdir(parents=True,exist_ok=True)
    atomic_json(folder/'inputs.json',dict(drive=str(drive),captures=inputs))
    argv=['docker','run','--rm','--pull','never','--name',name,'--network',next(iter(shared['networks'])),
          '--label','com.docker.compose.project='+PROJECT,'--label','io.railway.lane='+PROJECT,
          '--workdir','/app','--env','RAIL_TEST_DATABASE_URL=postgresql://postgres@'+shared['name'].lstrip('/')+':5432/postgres',
          '--env','RAIL_TEST_LANE='+PROJECT,'--env','RAIL_BS_RAW_ROOT=/drive/raw',
          '--env','RAIL_EXTERNAL_DRIVE_MARKER=/drive/README.md','--env','PYTHONPATH=/app/src:/app:/test-deps',
          '--env','PYTHONDONTWRITEBYTECODE=1','--env','PYTEST_DISABLE_PLUGIN_AUTOLOAD=1']
    for part in ('src','tests','db','contracts','config','infra','pyproject.toml'):
        argv+=['--mount',f'type=bind,src={ROOT/part},dst=/app/{part},readonly']
    for src,dst in [(drive,'/drive'),(marker.resolve(),'/drive/README.md'),(folder.resolve(),'/results')]:
        argv+=['--mount',f'type=bind,src={src},dst={dst}'+(',readonly' if dst=='/drive/README.md' else '')]
    for module in ('pytest','_pytest','pluggy','iniconfig','packaging','pygments'):
        path=Path(importlib.util.find_spec(module).origin).parent
        argv+=['--mount',f'type=bind,src={path},dst=/test-deps/{module},readonly']
    py=Path(importlib.util.find_spec('py').origin)
    bootstrap="from pathlib import Path; import sys; (Path.home()/'t9').symlink_to('/drive', target_is_directory=True); import pytest; raise SystemExit(pytest.main(sys.argv[1:]))"
    argv+=['--mount',f'type=bind,src={py},dst=/test-deps/py.py,readonly',image_id,
           'python','-c',bootstrap,'-q','-p','no:cacheprovider','--junitxml=/results/results.xml',*SMOKES[case]]
    try:
        record=run_command(argv,ROOT,folder/'output.txt',timeout=600,junit=folder/'results.xml',require_no_skips=True)
    finally:
        # Exact owned name; never lifecycle operations on rail-shared.
        subprocess.run(['docker','rm','-f',name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    record.update(image_id=image_id,head=head,harness_head=harness)
    atomic_json(folder/'execution.json',record)
    spec=next(c for c in inventory()['cases'] if c['id']==case)
    return dict(spec,status=record['status'],terminal=record['exit_code']==0,
                reason='Docker fixtures; injected model transport; '+record['reason'],head=head,harness_head=harness,
                artifacts=[artifact(folder/'execution.json'),artifact(folder/'output.txt'),artifact(folder/'inputs.json')]+(
                    [artifact(folder/'results.xml')] if (folder/'results.xml').is_file() else []))


def verified_images():
    from infra.containers import image_sets as images
    path=os.environ.get('RAIL_IMAGES_MANIFEST')
    if not path: raise ValueError('RAIL_IMAGES_MANIFEST missing; no unverified live image')
    data=images._load_manifest(Path(path))
    platform=images.host_platform();assets=images.model_assets()
    inputs={kind:value for kind,value in images.fingerprints(ROOT,platform,assets).items() if kind in ('runtime','web')}
    validate_fingerprints(data,inputs)
    for kind in inputs:
        row=data['images'][kind]
        images._verify(images.inspect_image(row['ref']),kind,inputs[kind],platform,expected_id=row['id'])
    return data


def manifest_for(head, out, media):
    from contracts.generate import digest_manifest
    harness=verify_checkout(ROOT,head)
    value=dict(schema_version=1,head=head,harness_head=harness,project=PROJECT,started_at=now(),finished_at=now(),
               contract_digest=digest_manifest()['contract_digest'],
               migration_manifest_sha256=digest(ROOT/'contracts/migrations.json'),
               capture_manifest_sha256=digest(ROOT/'src/railway_engine/bootstrap/demo-captures.json'),
               image_ids={},profile_identity_sha256=None,expected_scopes=discover_scopes(ROOT)+['contracts','bindings'],
               ledger=json.loads(BUDGET_PATH.read_text()) if BUDGET_PATH.exists() else {'settled_micro_usd':0,'reserved_micro_usd':0,'unresolved_attempts':0},
               page_qualification={'status':'blocked','reason':'not yet available per lane rulings'},preflight_errors=[],
               reproduction=shlex.join([sys.executable,str(Path(__file__).resolve()),'all','--head',head,'--out','<new-attempt>','--media',str(media or '<T9-directory>')]))
    value['environment']={key:os.environ.get(key) for key in (
        'RAIL_IMAGES_MANIFEST','RAIL_RELEASE_TEST_IMAGE','RAIL_RELEASE_OCR_IMAGE',
        'RAIL_RAW_ROOT','RAIL_MODEL_CACHE_ROOT','RAIL_LEGACY_MANIFEST','RAIL_TEST_CHROMIUM_EXECUTABLE','RAIL_TF_FULL_FREIGHT')}
    from importlib.metadata import version, PackageNotFoundError
    value['test_packages']={}
    for package in ('pytest','psycopg','playwright','pdfplumber','docling','lxml',
                    'lingua-language-detector','sentence-transformers','transformers'):
        try: value['test_packages'][package]=version(package)
        except PackageNotFoundError: value['test_packages'][package]=None
    value['environment'].update(COMPOSE_PROJECT_NAME=PROJECT,**ports(),
        RAIL_MODEL_PROFILE='hosted',RAIL_HOSTED_MODEL='gpt-6-luna',RAIL_HOSTED_REASONING_EFFORT='low',
        RAIL_MODEL_BUDGET_SCOPE=PROJECT+'-live',RAIL_MODEL_SCOPE_CAP_MICRO_USD='200000')
    return value


def owned_resources():
    return {kind:subprocess.check_output(['docker',*args,'--filter','label=com.docker.compose.project='+PROJECT],text=True).split()
            for kind,args in [('containers',['ps','-aq']),('volumes',['volume','ls','-q']),('networks',['network','ls','-q'])]}


def cleanup(*, volumes=True):
    resources=owned_resources()
    for kind,command in [('containers',['docker','rm','-f']),('networks',['docker','network','rm']),('volumes',['docker','volume','rm'])]:
        if resources[kind] and (kind!='volumes' or volumes):
            subprocess.run([*command,*resources[kind]],check=True,capture_output=True)
    return owned_resources()


def live_system(head, out, media, manifest, checks, cases):
    """Reserve the whole remaining lane allowance before any startup qualification."""
    from release_browser import journey, ledger_snapshot, runtime_roles
    if (Path(out)/'startup.json').exists():
        raise ValueError('a paid startup was already attempted here; use a new attempt after reconciliation')
    if sorted(c['scope'] for c in checks)!=sorted(manifest['expected_scopes']) or any(
            c['status']!='pass' or c['exit_code']!=0 for c in checks):
        raise ValueError('offline component/contract gates not all passing; live start blocked')
    by_id={c['id']:c for c in cases}
    if any(by_id.get(c,{}).get('status')!='pass' for c in SMOKES):
        raise ValueError('all three Docker smoke gates must pass before live startup')
    if not media: raise ValueError('--media required')
    marker=Path.home()/'t9/README.md'
    if not marker.is_file(): raise ValueError('T9 missing')
    media=Path(media).resolve();allowed=(Path.home()/'t9/<user>/data/RAILWAY'/PROJECT).resolve()
    if not media.is_relative_to(allowed): raise ValueError('media must be in assigned release T9 directory')
    images=verified_images()
    manifest['image_ids']={k:v['id'] for k,v in images['images'].items() if k in ('runtime','web')}
    if any(owned_resources().values()): raise ValueError('existing release resources; retain ledger and reconcile before fresh run')
    if not os.environ.get('RAIL_HOSTED_ENV_FILE'): raise ValueError('owner-supplied RAIL_HOSTED_ENV_FILE required')
    budget_path=BUDGET_PATH
    prior=json.loads(budget_path.read_text()) if budget_path.exists() else dict(settled_micro_usd=0,reserved_micro_usd=0,unresolved_attempts=0)
    budget_guard(prior['settled_micro_usd'],prior['reserved_micro_usd'],0,prior['unresolved_attempts'])
    allowance=200000-prior['settled_micro_usd']-prior['reserved_micro_usd']
    if allowance<=0: raise ValueError('lane budget exhausted')
    budget_guard(prior['settled_micro_usd'],prior['reserved_micro_usd'],allowance,prior['unresolved_attempts'])
    media.mkdir(parents=True,exist_ok=True)
    reserved=dict(prior,reserved_micro_usd=allowance,unresolved_attempts=1,head=head,attempt=str(out))
    atomic_json(budget_path,reserved);manifest['ledger']=reserved
    origin='http://localhost:'+ports()['RAIL_WEB_PORT']
    env=dict(os.environ,COMPOSE_PROJECT_NAME=PROJECT,**ports(),
             RAIL_PUBLIC_ORIGIN=origin,RAIL_MODEL_PROFILE='hosted',RAIL_HOSTED_MODEL='gpt-6-luna',
             RAIL_HOSTED_REASONING_EFFORT='low',RAIL_RUNTIME='engine',RAIL_MODEL_BUDGET_SCOPE=PROJECT+'-live',
             RAIL_MODEL_SCOPE_CAP_MICRO_USD=str(allowance),RAIL_MODEL_RUN_CAP_MICRO_USD=str(allowance),
             RAIL_OUTPUT_ROOT=str(media),RAIL_RUNTIME_IMAGE=images['images']['runtime']['ref'],
             RAIL_WEB_IMAGE=images['images']['web']['ref'])
    try:
        record=run_command([str(ROOT/'scripts/dev'),'--lane',PROJECT],ROOT,Path(out)/'startup.txt',timeout=300,env=env)
        atomic_json(Path(out)/'startup.json',record)
        if record['status']!='pass': raise ValueError('answer stack startup failed; see startup.txt')
        validate_runtime(PROJECT,runtime_roles(PROJECT))
        qualification=media/'checkpoint/stream/qualification/hosted.json'
        manifest['profile_identity_sha256']=json.loads(qualification.read_text())['identity_sha256']
        atomic_json(Path(out)/'qualification.json',json.loads(qualification.read_text()))
        return asyncio.run(journey(origin,PROJECT,Path(out),media))
    finally:
        reconciled=False
        try:
            ledger=ledger_snapshot(PROJECT)
            atomic_json(Path(out)/'ledger-final.json',ledger)
            manifest['ledger_artifact']=artifact(Path(out)/'ledger-final.json')
            aggregate=dict(settled_micro_usd=prior['settled_micro_usd']+ledger['settled_micro_usd'],
                           reserved_micro_usd=ledger['reserved_micro_usd'],unresolved_attempts=ledger['unresolved_attempts'])
            atomic_json(budget_path,aggregate);manifest['ledger']=aggregate
            reconciled=aggregate['unresolved_attempts']==0 and aggregate['reserved_micro_usd']==0
        except Exception:
            # Preserve the reservation if the ledger cannot be read. Never declare zero cost.
            manifest['preflight_errors'].append('ledger unavailable; full startup allowance remains reserved')
        atomic_json(Path(out)/'cleanup.json',cleanup(volumes=reconciled))


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=['checks','smoke','system','receipt','all'])
    parser.add_argument('--head',required=True);parser.add_argument('--out',required=True,type=Path)
    parser.add_argument('--media',type=Path);parser.add_argument('--case',choices=list(SMOKES))
    parser.add_argument('--project',default='b-release')
    parser.add_argument('--offline',action='store_true',help='block the live journey before any paid start')
    args=parser.parse_args(argv)
    out=args.out.expanduser().resolve();out.mkdir(parents=True,exist_ok=True)
    if args.command=='smoke' and not args.case: parser.error('smoke requires --case')
    if args.command in ('all','system') and not args.media: parser.error('--media required')
    lockdir=Path.home()/'.cache/agents/release'
    try:
        configure_project(args.project)
        with project_lock(lockdir,PROJECT):
            if (out/'manifest.json').exists():
                manifest=json.loads((out/'manifest.json').read_text())
                if manifest['head']!=args.head or manifest['harness_head']!=verify_checkout(ROOT,args.head):
                    raise ValueError('attempt belongs to a different revision; use a new --out directory')
            else: manifest=manifest_for(args.head,out,args.media)
            if manifest.get('project',PROJECT)!=PROJECT:
                raise ValueError('attempt belongs to a different project')
            manifest['offline_only']=args.offline
            manifest['reproduction']=shlex.join([sys.executable,str(Path(__file__).resolve()),'all',
                '--project',PROJECT,*(['--offline'] if args.offline else []),'--head',args.head,
                '--out','<new-attempt>','--media','<new-T9-attempt>'])
            checks=json.loads((out/'checks.json').read_text()) if (out/'checks.json').exists() else []
            cases=json.loads((out/'cases.json').read_text()) if (out/'cases.json').exists() else []
            operation_failed=False
            try:
                if args.command in ('all','checks'): checks=run_checks(ROOT,args.head,out)
                if args.command in ('all','smoke'):
                    for name in SMOKES if args.command=='all' else [args.case]:
                        try: row=smoke(name,args.head,out)
                        except Exception as exc:
                            row=dict(next(c for c in inventory()['cases'] if c['id']==name),status='blocked',
                                     terminal=False,artifacts=[],reason=str(exc))
                        cases=[c for c in cases if c['id']!=name]+[row]
                        atomic_json(out/'cases.json',cases)
                if args.command in ('all','system'):
                    try:
                        if args.offline: raise ValueError('offline-only: live journey blocked before paid start')
                        rows=live_system(args.head,out,args.media,manifest,checks,cases)
                        atomic_json(out/'system.json',{'status':'executed','cases':[{k:c[k] for k in ('id','status','reason')} for c in rows]})
                        for row in rows: row.update(head=args.head,harness_head=manifest['harness_head'])
                        cases=[c for c in cases if c['transport']!='live']+rows
                    except Exception as exc:
                        manifest['preflight_errors'].append(str(exc));operation_failed=True
                        atomic_json(out/'system.json',{'status':'blocked','reason':str(exc),'paid_start_attempted':(out/'startup.json').exists()})
                        if (out/'live-cases.json').exists():
                            rows=json.loads((out/'live-cases.json').read_text())
                            for row in rows: row.update(head=args.head,harness_head=manifest['harness_head'])
                            cases=[c for c in cases if c['transport']!='live']+rows
                verify_checkout(ROOT,args.head)
            except (Exception,KeyboardInterrupt) as exc:
                manifest['preflight_errors'].append(type(exc).__name__+': '+str(exc));operation_failed=True
            finally:
                manifest['finished_at']=now()
                atomic_json(out/'manifest.json',manifest);atomic_json(out/'cases.json',cases)
                receipt=make_receipt(manifest,checks,cases);write_receipt(out,receipt)
            print(json.dumps({'demo_gate':receipt['demo_gate'],'counts':receipt['counts'],'receipt':str(out/'receipt.json')}),flush=True)
            if receipt['demo_gate']=='fail': return 1
            if operation_failed: return 2
            if args.command=='checks': return 0 if checks and all(c['status']=='pass' for c in checks) else 2
            if args.command=='smoke': return {'pass':0,'fail':1}.get(next(c['status'] for c in cases if c['id']==args.case),2)
            return 0 if receipt['demo_gate']=='pass' else 2
    except (ValueError,subprocess.CalledProcessError) as exc:
        atomic_json(out/'refused.json',{'status':'blocked','reason':str(exc),'head':args.head,'at':now()})
        print('release blocked: '+str(exc));return 2


if __name__=='__main__': raise SystemExit(main())

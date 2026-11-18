"""Exercise native pgweb, not a replacement admin application or mocked HTTP API."""
import os
import sys
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from playwright.sync_api import expect, sync_playwright
from psycopg.conninfo import conninfo_to_dict
import yaml

from infra.containers.environment import shared_container, validate_lane

ROOT = Path(__file__).resolve().parents[3]
ORIGIN = 'http://eng-ad.internal'


@pytest.fixture(scope='session')
def browser_page(database):
    project = validate_lane(os.environ.get('COMPOSE_PROJECT_NAME', 'b-ad-test'))
    if project == 'b-demo':
        raise ValueError('protected demo project')
    options = conninfo_to_dict(database['url'])
    assert options['host'] in ('127.0.0.1', 'localhost') and options['port'] == '55430', (
        'AD browser requires the shared test database')
    shared = shared_container('rail-shared', 55430, allow_legacy=True)
    container = project + '-ad-' + uuid4().hex[:12]
    # P owns the pinned image, base service and /queries mount; AD only adds its query flags.
    assert (ROOT/'infra/admin/compose.yaml').is_file(), 'AD pgweb query wiring is missing'
    image = yaml.safe_load((ROOT/'compose.yaml').read_text())['services']['admin']['image']
    flags = yaml.safe_load((ROOT/'infra/admin/compose.yaml').read_text())['services']['admin']['command']
    url = 'postgresql://admin_ro@' + shared['name'].lstrip('/') + ':5432/' + options['dbname'] + '?sslmode=disable'
    command = ['docker', 'run', '--detach', '--rm', '--pull', 'never', '--name', container,
               '--label', 'com.docker.compose.project=' + project,
               '--label', 'io.railway.lane=' + project,
               '--network', next(iter(shared['networks'])), '--read-only', '--tmpfs', '/tmp:size=32m',
               '--mount', f'type=bind,src={ROOT / "infra/admin"},dst=/queries,readonly',
               '--env', 'PGWEB_DATABASE_URL=' + url, '--entrypoint', '/usr/bin/pgweb', image, *flags]
    try:
        subprocess.run(command, check=True, capture_output=True)
        deadline = time.monotonic() + 30
        while True:
            ready = subprocess.run(['docker', 'exec', container, 'curl', '--fail', '--silent',
                                    '--max-time', '2', 'http://127.0.0.1:8080/'], capture_output=True)
            if ready.returncode == 0:
                break
            if time.monotonic() >= deadline:
                raise RuntimeError('owned pgweb helper did not become ready')
            time.sleep(.2)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=os.environ.get('RAIL_TEST_CHROMIUM_EXECUTABLE'))
            page = browser.new_page()

            def relay(route):
                # Docker Desktop has no host route to unpublished container ports. Relay real
                # HTTP bytes via docker exec; there is no listener, fake data or extra host port.
                request=route.request
                parsed=urlsplit(request.url)
                target='http://127.0.0.1:8080'+parsed.path+('?' + parsed.query if parsed.query else '')
                args=['docker','exec','-i',container,'curl','-sS','--max-time','15','-i',
                      '-X',request.method,target]
                for name in ('content-type','x-session-id'):
                    if name in request.headers:
                        args.extend(['-H',name+': '+request.headers[name]])
                body=request.post_data_buffer
                if body is not None:
                    args.extend(['--data-binary','@-'])
                response=subprocess.run(args,input=body,capture_output=True,check=True).stdout
                header,payload=response.split(b'\r\n\r\n',1)
                lines=header.decode().split('\r\n')
                headers={}
                for line in lines[1:]:
                    name,value=line.split(':',1)
                    if name.lower() not in ('transfer-encoding','connection','content-length'):
                        headers[name]=value.strip()
                route.fulfill(status=int(lines[0].split()[1]),headers=headers,body=payload)

            page.route(ORIGIN+'/**',relay)
            page.goto(ORIGIN,wait_until='networkidle')
            yield page
            browser.close()
    finally:
        subprocess.run(['docker', 'rm', '-f', container], check=True, capture_output=True)


def test_browser_loads_saved_queries_and_current_results(browser_page, saved_queries, database):
    page=browser_page
    expect(page.locator('#load-local-query')).to_be_enabled()
    loaded=page.evaluate("""async () => await (await fetch('/api/local_queries')).json()""")
    assert {item['id'] for item in loaded}==set(saved_queries)
    observed={}
    # Load each actual local-query menu item into the native editor and execute it.
    for name in saved_queries:
        page.locator('#load-local-query').click()
        with page.expect_response(lambda response, query_id=name: urlsplit(response.url).path == '/api/local_queries/'+query_id) as loaded:
            page.locator(f'a.load-local-query[data-id="{name}"]').click()
        page.wait_for_function('(query) => window.editor && editor.getValue() === query',
                               arg=loaded.value.json()['query'])
        with page.expect_response(lambda response: response.url.endswith('/api/query')) as pending:
            page.locator('#run').click()
        result=pending.value.json()
        assert 'error' not in result, (name,result)
        assert result['columns']
        observed[name]=[dict(zip(result['columns'],row)) for row in result['rows']]
        expect(page.locator('#run')).to_be_enabled()
        if name == '12-storage-totals':
            expect(page.locator('#results_body tr')).to_have_count(6)
            expect(page.locator('#results')).to_contain_text('retention_class')
            expect(page.locator('#results')).to_contain_text('removed')
            evidence_dir=os.environ.get('RAIL_AD_BROWSER_EVIDENCE_DIR')
            if evidence_dir:
                evidence=Path(evidence_dir)
                evidence.mkdir(parents=True,exist_ok=True)
                page.screenshot(path=str(evidence/'storage-totals.png'),full_page=True)
    attempts=observed['03-attempts']
    assert sorted(row['status'] for row in attempts)==['cancelled','failed','failed','held','queued','running','succeeded']
    storage=observed['12-storage-totals']
    assert sum(int(row['byte_count']) for row in storage)==444
    assert sum(int(row['byte_count']) for row in storage if row['state']=='present')==384
    assert sum(int(row['byte_count']) for row in storage if row['state']=='removed')==60
    assert observed['09-spending-totals'][0]['liability_micro_usd'] in (2550,'2550')
    # The browser's own connection is really the unprivileged login.
    role=page.evaluate("""async () => await (await fetch('/api/query', {method:'POST',
        headers:{'Content-Type':'application/x-www-form-urlencoded'},
        body:new URLSearchParams({query:'SELECT current_user AS role'})})).json()""")
    assert role['rows']==[['admin_ro']]
    page.evaluate("editor.setValue(\"DELETE FROM raw.artifact WHERE false\"); editor.clearSelection()")
    with page.expect_response(lambda response: response.url.endswith('/api/query')) as pending:
        page.locator('#run').click()
    denied=pending.value.json()
    assert 'error' in denied
    assert any(word in denied['error'].lower() for word in ('read-only','readonly','permission denied','not allowed'))
    expect(page.locator('#results')).to_contain_text(denied['error'])
    print('Browser connection: admin_ro. Write denial: '+denied['error'])
    print('Native pgweb: all queries loaded/executed; 7 attempts, 444 registered bytes, '
          '384 present / 60 removed, liability 2550 micro USD; admin_ro write denied.')


def test_query_exports_are_current(saved_queries):
    completed=subprocess.run([sys.executable,str(ROOT/'infra/admin/export_queries.py'),'--check'],
                             capture_output=True,text=True,check=False)
    assert completed.returncode==0, completed.stdout+completed.stderr
    assert len(list((ROOT/'infra/admin/queries').glob('*.sql')))==len(saved_queries)

"""Publish one original PDF page as an explicitly bounded scripted UI fixture.

This uses the existing operator intake page-range contract, never edits product
code or original bytes, and never qualifies the eleven-PDF release bundle.
Run only in a fresh, isolated scripted lane. See README.md.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))

CHILD='''
import json,os,threading,time
from pathlib import Path
import psycopg
from railway_engine.documents.load.service import load
from railway_engine.storage import Storage
root=Path(os.environ['RAIL_DATA_ROOT'])
manifest=root/'fixture-manifest.json'
with psycopg.connect(os.environ['RAIL_DOCUMENT_LOAD_DATABASE_URL'],autocommit=True) as db:
    store=Storage(root/'raw',db,mount_marker=root/'README.md')
    result=load(dict(capture_manifest=str(manifest),source_root=str(root/'eng-b/raw'),raw_root=str(root/'raw'),capture_ids=[json.loads(manifest.read_text())['items'][0]['id']],output_dir=str(root/'fixture-intake')),
        connection=db,storage=store,cancel=threading.Event(),deadline=time.monotonic()+900)
    out=root/'quickstart';out.mkdir(exist_ok=True)
    (out/'documents.json').write_text(json.dumps(result,indent=2)+'\\n')
    print(json.dumps(dict(fixture=True,published=result['items'][0]['published'],pages=result['items'][0]['page_count'],passages=result['items'][0]['passages'])),flush=True)
'''


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--lane',default='d-verify');p.add_argument('--capture-id',default='koralm-audit-baseline');p.add_argument('--page',type=int,required=True);a=p.parse_args()
    if os.environ.get('RAIL_MODEL_PROFILE')!='scripted':raise SystemExit('Fixture seeding requires scripted; no paid calls are allowed')
    if not a.lane.startswith('d-'):raise SystemExit('Use an isolated d- lane')
    from infra.containers.quickstart import prepare
    from railway_engine.api.stream.bootstrap import local_environment
    data=Path(os.environ['RAIL_DATA_ROOT']).expanduser().resolve()
    manifest=json.loads((ROOT/'src/railway_engine/bootstrap/quickstart-documents.json').read_text())
    item=next(i for i in manifest['items'] if i['id']==a.capture_id)
    sha=item['sha256'];files=list(data.glob('**/'+sha))
    if not files or hashlib.sha256(files[0].read_bytes()).hexdigest()!=sha:raise SystemExit('Fixture original missing or changed')
    import pypdfium2 as pdfium
    with pdfium.PdfDocument(files[0]) as pdf:
        if not 1<=a.page<=len(pdf):raise SystemExit('Original page out of range')
        with closing(pdf[a.page-1]) as page, closing(page.get_textpage()) as text:
            if 'Kostensteigerungen' not in text.get_text_range():raise SystemExit('Selected original page lacks the fixed smoke search term')
    item['handoff']['pages']=[a.page]
    target=data/'fixture-manifest.json'
    if target.exists():raise SystemExit('Use a fresh fixture data root')
    target.write_text(json.dumps(dict(schema_version=1,items=[item]),indent=2)+'\n')
    env=local_environment(dict(os.environ,**prepare(ROOT,a.lane)))
    env.update(RAIL_LANE=a.lane,RAIL_LIFECYCLE='lane')
    command=['docker','compose','--env-file',os.devnull,'-p',a.lane,'--profile','system','-f',str(ROOT/'compose.yaml'),'-f',str(ROOT/'infra/containers/quickstart.compose.yaml'),
             'run','--rm','--no-deps','--pull','never','keyword-loader','python','-c',CHILD]
    subprocess.run(command,env=env,cwd=ROOT,check=True)


if __name__=='__main__':main()

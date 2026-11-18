"""Small current-head test image over a verified, dependency-identical runtime."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
BASE='b-demo-runtime:inputs-d81dd553b71a8e0b543f211e67f725bc73d9dc4da18c99c338cdd36d95d11eb6'
INPUTS=('src/railway_engine','tests','contracts','config','db','infra','scripts','pyproject.toml','uv.lock')


def committed_head():
    head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    assert not subprocess.check_output(['git','diff','HEAD','--name-only','--',*INPUTS],cwd=ROOT,text=True).strip(), 'Commit image inputs before building'
    assert not subprocess.check_output(['git','ls-files','--others','--exclude-standard','--',*INPUTS],cwd=ROOT,text=True).strip(), 'Untracked image inputs are not a head proof'
    return head


def build(out):
    from infra.containers.image_sets import inspect_image, _verify
    base=inspect_image(BASE)
    assert base is not None, 'The verified dependency image is required'
    labels=base['labels']
    _verify(base,'runtime',labels['io.railway.input-sha256'],labels['io.railway.platform'])
    head=committed_head()
    pins={name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in ('uv.lock','pyproject.toml')}
    code='import pathlib,hashlib,json;print(json.dumps({n:hashlib.sha256(pathlib.Path("/app",n).read_bytes()).hexdigest() for n in ("uv.lock","pyproject.toml")}))'
    actual=subprocess.check_output(['docker','run','--rm','--network','none','--entrypoint','python',base['id'],'-c',code],text=True)
    assert json.loads(actual)==pins, 'Dependency bytes differ from the verified base'
    identity=hashlib.sha256(json.dumps(dict(head=head,base=base['id'],dependencies=pins),sort_keys=True).encode()).hexdigest()
    tag='b-ag3-route-runtime:git-'+head
    command=['docker','build','--pull=false','--build-arg','ROUTE_RUNTIME_BASE='+BASE,
        '--build-arg','ROUTE_CODE_REVISION='+head,
        '--tag',tag,'--file',str(ROOT/'tests/engine/RL/Dockerfile.route')]
    for key,value in {'repo':'railway-bigdata','lifecycle':'lane','lane':'b-ag3-route','kind':'runtime',
                      'input-sha256':identity,'platform':labels['io.railway.platform'],'code':head}.items():
        command.extend(['--label','io.railway.'+key+'='+value])
    out.mkdir(parents=True,exist_ok=True)
    with (out/'image-build.txt').open('w') as log:
        subprocess.run([*command,str(ROOT)],stdout=log,stderr=subprocess.STDOUT,check=True)
    assert committed_head()==head, 'Image inputs changed during the build'
    built=_verify(inspect_image(tag),'runtime',identity,labels['io.railway.platform'])
    record=dict(head=head,image=built['id'],tag=tag,base_image=base['id'],dependency_sha256=pins,
                build='Small current-head code image; bulk dependencies reused read-only')
    (out/'images.json').write_text(json.dumps(record,indent=2)+'\n')
    print(json.dumps(record))
    return record


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--evidence',required=True,type=Path)
    build(parser.parse_args().evidence.resolve())

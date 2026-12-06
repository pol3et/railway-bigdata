"""D1/D2/D3: isolated Compose storage proof, always cleaned in finally."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))


def command(args,*,env=None):
    return subprocess.run(args,cwd=ROOT,env=env,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,check=True).stdout


@contextmanager
def stack(out):
    from infra.containers.image_sets import _verify, fingerprints, host_platform
    if not (Path.home()/'railway-data/README.md').is_file(): raise RuntimeError('External drive marker is required')
    out.mkdir(parents=True,exist_ok=True)
    platform=host_platform();digest=fingerprints(ROOT,platform,None,kinds=('runtime',))['runtime']
    # Reuse only a locally verified dependency image. Current source/config are
    # mounted read-only below; this is not a claim that the image bakes this head.
    # Do not build/download images on the owner's capacity-limited workstation.
    candidates=[os.environ['RAIL_ASK_RUNTIME_IMAGE']] if os.environ.get('RAIL_ASK_RUNTIME_IMAGE') else command([
        'docker','image','ls','--no-trunc','--filter','label=io.railway.kind=runtime','--format','{{.ID}}']).splitlines()
    image=None
    expected={p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in ['pyproject.toml','uv.lock']}
    for candidate in candidates:
        info=json.loads(command(['docker','image','inspect','--format','{"id":{{json .Id}},"labels":{{json .Config.Labels}}}',candidate]))
        original=info['labels']['io.railway.input-sha256']
        _verify(info,'runtime',original,platform,expected_id=info['id'])
        verify="import hashlib,json,pathlib; print(json.dumps({p:hashlib.sha256(pathlib.Path('/app',p).read_bytes()).hexdigest() for p in ['pyproject.toml','uv.lock']}))"
        installed=json.loads(command(['docker','run','--rm','--read-only','--network','none','--name','b-ag2-store-image-check',
            '--label','com.docker.compose.project=b-ag2-store','--entrypoint','python',info['id'],'-c',verify]))
        if installed==expected:
            image=dict(ref=info['id'],id=info['id'],dependency_files=installed,base_input_sha256=original,mounted_input_sha256=digest)
            break
    if image is None:raise RuntimeError('No local runtime image matches the pinned dependencies; no build was started')
    (out/'runtime-image.json').write_text(json.dumps(image,indent=2)+'\n')
    # Explicit empty env-file prevents discovery of any .env. No credential
    # variables are copied into this isolated Compose model.
    env={k:v for k,v in os.environ.items() if k in {'PATH','HOME','TMPDIR','DOCKER_HOST','DOCKER_CONTEXT'}}
    env.update(RAIL_ASK_RUNTIME_IMAGE=image['ref'],ASK_ATTEMPT=str(out))
    compose=['docker','compose','--env-file','/dev/null','-f',str(ROOT/'compose.asks.yaml'),'-p','b-ag2-store']
    try:
        (out/'docker-start.txt').write_text(command(compose+['up','-d','--wait','database'],env=env))
        yield compose,env
    finally:
        cleanup=command(compose+['down','--volumes','--remove-orphans'],env=env)
        containers=command(['docker','ps','-a','-q','--filter','label=com.docker.compose.project=b-ag2-store']).strip()
        networks=command(['docker','network','ls','-q','--filter','label=com.docker.compose.project=b-ag2-store']).strip()
        volumes=command(['docker','volume','ls','-q','--filter','label=com.docker.compose.project=b-ag2-store']).strip()
        assert not (containers or networks or volumes)
        (out/'cleanup.txt').write_text(cleanup+'Verified: no b-ag2-store containers, networks or volumes remain.\n')


def migration(out):
    import psycopg
    from psycopg import sql
    from infra.containers.platform_ops import migrate
    from infra.containers.test_support import migrate_test_prefix
    from contextlib import redirect_stdout
    import io
    log=io.StringIO();base='postgresql://postgres@127.0.0.1:55496/postgres'
    with psycopg.connect(base,autocommit=True) as db,redirect_stdout(log):
        assert 180000<=db.info.server_version<190000
        for name,prefix in [('ask_fresh',None),('ask_upgrade','0047a_skill_selection.sql')]:
            db.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
            url=base.rsplit('/',1)[0]+'/'+name
            try:
                old=[]
                if prefix:
                    migrate_test_prefix(url,prefix)
                    with psycopg.connect(url,autocommit=True) as connection:
                        old=connection.execute('SELECT file,position,sha256 FROM rail_migrations.applied ORDER BY position').fetchall()
                migrate(ROOT,url)
                with psycopg.connect(url,autocommit=True) as connection:
                    after=connection.execute('SELECT file,position,sha256 FROM rail_migrations.applied ORDER BY position').fetchall()
                    assert after[:len(old)]==old
                    assert connection.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='conv' AND table_name LIKE 'ask_%'").fetchone()[0]==4
                print(name+': PASS; '+str(len(after))+' migrations; locked prefix unchanged')
            finally: db.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(name)))
    (out/'smoke-migration.txt').write_text(log.getvalue())
    print('D1 PASS: fresh PostgreSQL 18 and upgrade from base; prefix unchanged')


def races(out):
    env=os.environ.copy()
    # Smoke uses the owned PostgreSQL; scope gates use the shared test service.
    env.update(PYTHONPATH=str(ROOT/'src'),RAIL_TEST_DATABASE_URL='postgresql://postgres@127.0.0.1:55496/postgres',RAIL_TEST_LANE='b-ag2-store')
    result=command([sys.executable,'-m','pytest','db/tests/ST/test_asks.py','-q'],env=env)
    (out/'smoke-races.txt').write_text(result);print(result.strip())


def model_absent(out,compose,env):
    from infra.containers.platform_ops import migrate
    migrate(ROOT,'postgresql://postgres@127.0.0.1:55496/postgres')
    try:result=command(compose+['run','--rm','--no-deps','proof'],env=env)
    except subprocess.CalledProcessError as exc:
        (out/'smoke-model-absent-failed.txt').write_text(exc.stdout)
        raise
    (out/'smoke-model-absent.txt').write_text(result);print(result.strip())


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case',choices=['migration','races','model-absent','all'],required=True)
    parser.add_argument('--out',type=Path,required=True);args=parser.parse_args()
    with stack(args.out.resolve()) as (compose,env):
        if args.case in ('migration','all'):migration(args.out)
        if args.case in ('races','all'):races(args.out)
        if args.case in ('model-absent','all'):model_absent(args.out,compose,env)


if __name__=='__main__':main()

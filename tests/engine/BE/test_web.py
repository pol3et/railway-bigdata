"""BE's component/strict typing checks; reuse the qualified image if needed."""
import subprocess
from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]


def web_check(name, host, container):
    if (ROOT/'web/node_modules/tsx/dist/loader.mjs').is_file():
        command=host
    else:
        command=['docker','run','--rm','--network','none','--read-only','--tmpfs','/tmp:rw,size=64m',
            '--label','com.docker.compose.project=rail-b-truth-tf','--name','rail-b-truth-tf-be-'+name,
            '-e','NODE_ENV=test','-v',str(ROOT/'web/src')+':/app/src:ro',
            '-v',str(ROOT/'tests/fixtures')+':/tests/fixtures:ro',
            'railway-engine-web:local',*container]
    subprocess.run(command,cwd=ROOT,check=True)


def test_editing_browser_components():
    web_check('components',
        ['node','--import','./web/node_modules/tsx/dist/loader.mjs','--test','web/src/widgets/__tests__/editing.test.tsx'],
        ['node','--import','tsx','--test','src/widgets/__tests__/editing.test.tsx'])


def test_strict_web_types():
    web_check('types',['npm','--prefix','web','run','typecheck'],
        ['npm','run','typecheck','--','--incremental','false'])

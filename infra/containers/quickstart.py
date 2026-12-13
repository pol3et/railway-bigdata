"""Build and verify the small browser stack; never load model credential files."""
import argparse
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from infra.containers import image_sets
from infra.containers.environment import validate_lane

SERVICES = ('rail-evidence', 'rail-workspace', 'rail-web', 'api', 'web')
KINDS = ('keyword', 'web')


def manifest_path(root):
    return Path(os.environ.get('RAIL_OUTPUT_ROOT', root/'output'))/'quickstart/images.json'


def image_environment(root, manifest):
    data = json.loads(Path(manifest).read_text())
    platform = image_sets.host_platform()
    inputs = image_sets.fingerprints(root, platform, None, kinds=KINDS)
    if data['platform'] != platform or set(data['images']) != set(KINDS):
        raise ValueError('Quickstart image platform changed; run scripts/quickstart build')
    for kind in KINDS:
        record = data['images'][kind]
        if record['input_sha256'] != inputs[kind]:
            raise ValueError('Quickstart image inputs changed; run scripts/quickstart build')
        image_sets._verify(image_sets.inspect_image(record['ref']), kind, inputs[kind], platform,
                           expected_id=record['id'])
    return {'RAIL_RUNTIME_IMAGE': data['images']['keyword']['id'],
            'RAIL_WEB_IMAGE': data['images']['web']['id']}


def prepare(root, lane):
    validate_lane(lane)
    data = Path(os.environ['RAIL_DATA_ROOT']).expanduser().resolve()
    if not (data/'README.md').is_file():
        raise ValueError('Bundle marker missing: unpack the bundle into RAIL_DATA_ROOT first')
    result = image_environment(root, manifest_path(root))
    result.update(RAIL_DATA_ROOT=str(data), RAIL_RAW_ROOT=str(data/'raw'),
        RAIL_EXTERNAL_DRIVE_MARKER=str(data/'README.md'),
        RAIL_POSTGRES_PORT=os.environ.get('RAIL_POSTGRES_PORT', '55601'),
        RAIL_WEB_PORT=os.environ.get('RAIL_WEB_PORT', '3201'),
        RAIL_QUICKSTART_API_MODULE=('railway_engine.bootstrap.smoke'
            if os.environ.get('RAIL_MODEL_PROFILE', 'scripted') == 'scripted' else 'railway_engine'),
        RAIL_FIXTURE_LANE=os.environ.get('RAIL_FIXTURE_LANE', lane),
        RAIL_FIXTURE_ATTEMPT=os.environ.get('RAIL_FIXTURE_ATTEMPT', 'manual'),
        RAIL_FIXTURE_EXPIRES_AT=os.environ.get('RAIL_FIXTURE_EXPIRES_AT',
            (datetime.now(UTC)+timedelta(days=1)).strftime('%Y-%m-%dT%H:%M:%SZ')))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('build','load-documents','stop'))
    parser.add_argument('--lane', default='d-quick')
    args = parser.parse_args()
    validate_lane(args.lane)
    if args.action == 'build':
        platform = image_sets.host_platform()
        inputs = image_sets.fingerprints(ROOT, platform, None, kinds=KINDS)
        images = {kind: image_sets._ensure(ROOT, kind, inputs[kind], platform, None, lane=args.lane) for kind in KINDS}
        if inputs != image_sets.fingerprints(ROOT, platform, None, kinds=KINDS):
            raise ValueError('Build inputs changed; build again')
        path = manifest_path(ROOT)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(platform=platform, images=images),indent=2)+'\n')
        print('Verified keyword and web image IDs saved to '+str(path))
        return
    command = ['docker','compose','--env-file',os.devnull,'-p',args.lane,'--profile','system',
               '-f',str(ROOT/'compose.yaml'),'-f',str(ROOT/'infra/containers/quickstart.compose.yaml')]
    if args.action == 'stop':
        # Stop by project with the base recipe; no image-manifest or key access.
        subprocess.run(command[:-2]+['stop'],check=True)
        return
    from railway_engine.api.stream.bootstrap import local_environment
    env = local_environment(dict(os.environ, **prepare(ROOT,args.lane)))
    env.update(RAIL_LANE=args.lane, RAIL_LIFECYCLE='lane')
    subprocess.run(command+['run','--rm','--no-deps','--pull','never','keyword-loader'],env=env,check=True)


if __name__ == '__main__':
    main()

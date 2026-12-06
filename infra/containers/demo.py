"""Hosted laptop demo. Credential paths are passed only to the existing launcher."""
import argparse
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from infra.containers.environment import docker, lock, project_containers

PROJECT = 'b-demo'


def configuration(source):
    env = dict(source)
    if not env.get('RAIL_HOSTED_ENV_FILE'):
        raise ValueError('Set RAIL_HOSTED_ENV_FILE to your owner-managed key file path before running scripts/demo')
    env.update(RAIL_MODEL_PROFILE='hosted', RAIL_HOSTED_MODEL='gpt-6-luna',
               RAIL_HOSTED_REASONING_EFFORT='low',
               RAIL_WEB_PORT='3000', RAIL_POSTGRES_PORT='55411',
               RAIL_PUBLIC_ORIGIN='http://localhost:3000')
    # A new demo session may open a new budget scope; the ledger still enforces both caps.
    for key, value in (('RAIL_MODEL_BUDGET_SCOPE', 'demo-2026-11-16'),
                       ('RAIL_MODEL_SCOPE_CAP_MICRO_USD', '500000'),
                       ('RAIL_MODEL_RUN_CAP_MICRO_USD', '40000')):
        env.setdefault(key, value)
    data = Path(env.get('RAIL_DATA_ROOT') or '~/railway-data').expanduser()
    for key, relative in (
        ('RAIL_RAW_ROOT', 'raw'),
        ('RAIL_MODEL_CACHE_ROOT', 'models/railway-17nov'),
        ('RAIL_OUTPUT_ROOT', 'b-demo/output'),
    ):
        env.setdefault(key, str(data / relative))
    return env


def verified_images(env):
    from infra.containers.image_sets import KINDS, _load_manifest, _verify, fingerprints, host_platform, inspect_image
    path = Path(env.get('RAIL_IMAGES_MANIFEST', ROOT / 'output/demo-images.json'))
    if not path.is_file():
        raise ValueError('Prepared images missing: run scripts/images build --lane b-demo --output output/demo-images.json with the external raw/model roots configured')
    data = _load_manifest(path)
    platform = host_platform()
    inputs = fingerprints(ROOT, platform, Path(env['RAIL_MODEL_CACHE_ROOT']), kinds=KINDS)
    selected = {}
    for kind in KINDS:
        image = data['images'].get(kind)
        if image is None:
            raise ValueError('Demo images are stale; rebuild with scripts/images before starting')
        if data['platform'] != platform or image['input_sha256'] != inputs.get(kind):
            raise ValueError('Demo images are stale; rebuild with scripts/images before starting')
        _verify(inspect_image(image['ref']), kind, inputs[kind], platform, expected_id=image['id'])
        selected['RAIL_' + kind.upper() + '_IMAGE'] = image['ref']
    return selected


def stop():
    expected = {'com.docker.compose.project': PROJECT, 'io.railway.repo': 'railway-bigdata',
                'io.railway.lifecycle': 'lane', 'io.railway.lane': PROJECT}
    with lock('project-' + PROJECT):
        containers = project_containers(PROJECT)
        if any(any((c.get('labels') or {}).get(k) != v for k, v in expected.items()) for c in containers):
            raise ValueError('Demo container ownership does not match; nothing stopped')
        if containers:
            docker('stop', *(c['id'] for c in containers))
    print('Demo stopped; saved reports retained.')


def main(argv=None):
    parser = argparse.ArgumentParser(description='Start or stop the prepared hosted railway demo')
    parser.add_argument('action', nargs='?', choices=['start', 'stop'], default='start')
    args = parser.parse_args(argv)
    try:
        if args.action == 'stop':
            stop()
        else:
            env = configuration(os.environ)
            env.update(verified_images(env))
            os.environ.update(env)
            from infra.containers.platform_ops import dev
            dev(lane=PROJECT)
            print('Demo: http://localhost:3000 — stop with ./scripts/demo stop')
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception:
        print('Demo startup failed; inspect sanitized platform evidence.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""Deployment commands: data import, qualification and public identity checks."""
import argparse
import json
import os
from pathlib import Path

from railway_engine.models.composition import (resolve_profile, identity_sha256, record_matches,
                                               selected_profile_name)


def profile_check(path, *, environ=None):
    profile=resolve_profile(environ)
    try:
        record=json.loads(Path(path).read_text())
    except (OSError,ValueError):
        record={}
    return dict(profile=profile.name,model_id=profile.model_id,identity_sha256=identity_sha256(profile),
                record_matches=record_matches(profile,record,startup=True))


def main(argv=None):
    parser=argparse.ArgumentParser(prog='railway_engine bootstrap')
    sub=parser.add_subparsers(dest='command',required=True)
    sub.add_parser('load')
    news = sub.add_parser('load-news', help='explicitly import retained opening news into keyword search')
    news.add_argument('--lane', help='already-started quickstart lane')
    check=sub.add_parser('profile-check');check.add_argument('--record',required=True,type=Path)
    qualification=sub.add_parser('qualify');qualification.add_argument('--profile',required=True,choices=('hosted','course'))
    args=parser.parse_args(argv)
    if args.command=='load-news':
        from .quickstart_news import main as load_news
        return load_news(['--lane', args.lane] if args.lane else [])
    if args.command=='profile-check':
        print(json.dumps(profile_check(args.record)));return 0
    if args.command=='qualify':
        if selected_profile_name()!=args.profile: parser.error('Selected profile and qualification profile disagree')
        from railway_engine.api.stream.bootstrap import qualify_model
        qualify_model();return 0
    from .retained import default_manifest,load_retained
    import psycopg
    manifest=json.loads(Path(os.environ['RAIL_CAPTURE_MANIFEST']).read_text()) if os.environ.get('RAIL_CAPTURE_MANIFEST') else default_manifest()
    with psycopg.connect(os.environ['RAIL_MIGRATOR_DATABASE_URL'],autocommit=True) as admin, \
         psycopg.connect(os.environ['RAIL_DEMO_ACQ_DATABASE_URL'],autocommit=True) as acq:
        result=load_retained(admin,acq,raw_root=Path(os.environ['RAIL_RAW_ROOT']),
            mount_marker=Path(os.environ['RAIL_EXTERNAL_DRIVE_MARKER']),manifest=manifest)
    target=Path(os.environ['RAIL_DEMO_RESULT']);target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(result,indent=2,default=str)+'\n')
    print(json.dumps(dict(ok=True,network_calls=0,**result['counts'])))
    return 0

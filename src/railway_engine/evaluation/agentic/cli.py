"""Pinned baseline or real runtime evaluation; expected labels stay in scoring."""
import argparse
from contextlib import nullcontext
import json
from pathlib import Path
from uuid import uuid4

from .bank import DEFAULT_BANK, load_bank, issue, import_return, save_bank
from .page import build_page
from .runner import BaselineArm, run, write_report


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bank',type=Path,default=DEFAULT_BANK)
    sub=parser.add_subparsers(dest='command',required=True)
    sub.add_parser('validate')
    page=sub.add_parser('page')
    page.add_argument('--output',type=Path,required=True)
    page.add_argument('--bundle',type=Path,required=True)
    page.add_argument('--assignee',required=True)
    page.add_argument('--synthetic',action='store_true')
    intake=sub.add_parser('import-labels')
    intake.add_argument('--bundle',type=Path,required=True)
    intake.add_argument('--return-file',type=Path,required=True)
    intake.add_argument('--output',type=Path,required=True)
    evaluate=sub.add_parser('run')
    evaluate.add_argument('--arm',choices=['scripted','baseline','hosted'],default='scripted')
    evaluate.add_argument('--subset',choices=['pr','full'],default='full')
    evaluate.add_argument('--repeats',type=int)
    evaluate.add_argument('--output',type=Path,required=True)
    evaluate.add_argument('--enable-hosted',action='store_true')
    evaluate.add_argument('--fixture-bindings',type=Path,help='workspace/user, frozen corpus hash and retained document bindings')
    evaluate.add_argument('--script-file',type=Path,help='scripted provider tool transcript (never labels or observations)')
    evaluate.add_argument('--qualification',type=Path,help='ledgered hosted qualification')
    evaluate.add_argument('--campaign',default='agentic-'+uuid4().hex)
    replay_parser=sub.add_parser('replay',help='rescore saved observations offline')
    replay_parser.add_argument('--report',type=Path,required=True)
    replay_parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(argv)
    bank=load_bank(args.bank)
    if args.command=='validate':
        print(json.dumps(dict(cases=len(bank),human_confirmed=sum(c['provenance']['label']=='human-confirmed' for c in bank))))
    elif args.command=='page':
        bundle=issue(bank,assignee=args.assignee,synthetic=args.synthetic)
        build_page(bundle,args.output)
        args.bundle.parent.mkdir(parents=True,exist_ok=True)
        args.bundle.write_text(json.dumps(bundle,ensure_ascii=False,indent=2)+'\n')
    elif args.command=='import-labels':
        result=import_return(bank,json.loads(args.bundle.read_text()),json.loads(args.return_file.read_text()))
        save_bank(result,args.output)
    elif args.command=='replay':
        from .runner import replay
        report=replay(json.loads(args.report.read_text()),bank)
        write_report(report,args.output)
        print(json.dumps(dict(arm=report['arm'],cases=report['case_count'],replayed=True)))
    elif args.command=='run':
        repeats=args.repeats if args.repeats is not None else (1 if args.subset=='pr' else 3)
        if args.arm=='baseline':
            report=run(bank,BaselineArm(),subset=args.subset,repeats=repeats)
        else:
            if args.arm=='hosted' and not args.enable_hosted:parser.error('hosted evaluation must be explicitly enabled')
            if not args.fixture_bindings:parser.error('runtime evaluation requires --fixture-bindings')
            from .adapter import RuntimeArm
            from .store import open_store
            from .hosted import model_options
            from .transport import scripted_transport
            options=None;transport=nullcontext()
            if args.arm=='hosted':
                if not args.qualification:parser.error('hosted requires --qualification')
                options=model_options(subset=args.subset,campaign=args.campaign,qualification=args.qualification)
            else:
                if not args.script_file:parser.error('scripted runtime requires --script-file')
                import os
                if os.environ.get('RAIL_MODEL_PROFILE')!='scripted':parser.error('scripted arm requires RAIL_MODEL_PROFILE=scripted')
                transport=scripted_transport(json.loads(args.script_file.read_text()),subset=args.subset,campaign=args.campaign)
            with open_store(campaign=args.campaign,output=args.output.parent/(args.output.name+'-evidence'),
                    bindings=json.loads(args.fixture_bindings.read_text())) as store,transport:
                arm=RuntimeArm(store,model_options=options,name='hosted' if args.arm=='hosted' else 'scripted-runtime')
                report=run(bank,arm,subset=args.subset,repeats=repeats)
        write_report(report,args.output)
        print(json.dumps({k:report[k] for k in ('arm','case_count','repeat_count','metrics')},ensure_ascii=False))
    return 0

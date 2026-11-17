"""C1 command line. Hosted factory is deliberately a wave-2 integration seam."""
import argparse
import importlib
import json
from pathlib import Path

from .bank import DEFAULT_BANK, load_bank, issue, import_return, save_bank
from .page import build_page
from .runner import BaselineArm, ScriptedArm, run, write_report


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
    evaluate.add_argument('--hosted-factory',help='trusted module:function returning gateway, skill, read_ledger')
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
    elif args.command=='run':
        if args.arm=='hosted':
            if not args.enable_hosted or not args.hosted_factory:
                parser.error('hosted requires --enable-hosted and --hosted-factory; wave 2 supplies the skill')
            from .hosted import HostedArm
            module, name=args.hosted_factory.split(':',1)
            arm=HostedArm(*getattr(importlib.import_module(module),name)(),enabled=True)
        else:
            arm=ScriptedArm() if args.arm=='scripted' else BaselineArm()
        report=run(bank,arm,subset=args.subset,repeats=args.repeats if args.repeats is not None else (1 if args.subset=='pr' else 3))
        write_report(report,args.output)
        print(json.dumps({k:report[k] for k in ('arm','case_count','repeat_count','metrics')},ensure_ascii=False))
    return 0

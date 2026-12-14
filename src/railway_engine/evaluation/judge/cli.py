"""Grade, sample an A5 page, and compare the grader with a human return."""
from __future__ import annotations

import argparse
import json
import secrets
import sys
from pathlib import Path

from jsonschema import ValidationError

from .agreement import agreement, agreement_markdown
from .bundle import build_bundle, sample_items, write_bundle
from .contracts import digest, external_path, now, read_json, unique_index, validate_a5, write_json
from .grading import grade_items, join_results, load_run, summary_markdown, family_of
from .model import SubscriptionJudge
from .rendering import EnglishRenderer, render_items


def answering_models(directory, declared):
    models = set(declared or [])
    qualification = directory / 'qualification.json'
    if qualification.exists():
        model = read_json(qualification).get('model_id')
        if model:
            models.add(model)
    log = directory / 'run.txt'
    if log.exists():
        for line in log.read_text().splitlines():
            if line.startswith('model_names: '):
                models.update(json.loads(line.split(': ', 1)[1]))
    if not models:
        raise ValueError('unknown answering model; retain qualification.json or pass --answering-model')
    return sorted(models)


def grade(args):
    directory = external_path(args.run)
    items, mapping, cases = load_run(directory)
    names = ['judge-results.json', 'judged-results.json', 'judged-results.md']
    if any((directory / name).exists() for name in names):
        raise ValueError('judging output already exists; use a fresh run copy')
    seed = args.seed if args.seed is not None else secrets.randbits(63)
    bundle_hash = None
    if args.bundle:
        bundle = read_json(args.bundle)
        validate_a5(bundle, 'bundle')
        ids = set(unique_index(bundle['items'], 'item_id'))
        by_id = unique_index(items, 'id')
        if not ids <= set(by_id):
            raise ValueError('bundle contains unknown run items')
        # Prove that this bundle represents this run, not merely overlapping IDs.
        rebuilt = build_bundle([by_id[i['item_id']] for i in bundle['items']], mapping, cases,
                               seed=bundle['seed'], run_id=directory.name,
                               renderings={i['item_id']: i['translation'] for i in bundle['items'] if i.get('translated')})
        from .contracts import a5_projection
        comparable = a5_projection(rebuilt) if bundle['schema_version'].endswith('/1') else rebuilt
        if comparable['items'] != bundle['items']:
            raise ValueError('bundle content does not match run artifacts')
        items = [by_id[i['item_id']] for i in bundle['items']]
        bundle_hash = digest(bundle)
    if args.limit:
        items = sample_items(items, mapping, cases, count=args.limit, seed=seed)
    answerers = answering_models(directory, args.answering_model)
    invoke = SubscriptionJudge(answerers, timeout=args.timeout)
    invoke.identity_names = sorted({m['arm'] for m in mapping.values()} | set(answerers))
    rows, attempts = grade_items(items, invoke, seed=seed)
    result = dict(schema_version='railway-judge-results/1', created_at=now(), seed=seed,
                  blinded_input_sha256=digest(read_json(directory / 'judge-blinded.json')),
                  bundle_sha256=bundle_hash, selected_count=len(items), items=rows,
                  attempts=attempts, unavailable=invoke.unavailable)
    joined = join_results(rows, mapping, cases)
    write_json(directory / names[0], result)
    write_json(directory / names[1], joined)
    (directory / names[2]).write_text(summary_markdown(joined), encoding='utf-8')
    with (directory / 'run.txt').open('a', encoding='utf-8') as log:
        log.write('\njudge_run: ' + json.dumps(dict(seed=seed, selected=len(items), created_at=result['created_at'], unavailable=invoke.unavailable)) + '\n')
        for attempt in attempts:
            log.write('judge_attempt: ' + json.dumps(attempt, ensure_ascii=False) + '\n')
    elapsed = sum(r['elapsed_seconds'] for r in rows)
    failed = sum(r['status'] == 'failed' for r in rows)
    print(json.dumps(dict(selected=len(rows), graded=len(rows)-failed, failed=failed,
                          minutes_per_item=elapsed / 60 / len(rows),
                          cost_usd=sum(a['cost_usd'] for a in attempts if a.get('cost_usd') is not None),
                          unknown_cost_attempts=sum(a.get('cost_usd') is None for a in attempts))))
    return 1 if failed else 0


def bundle_command(args):
    if args.count < 1:
        raise ValueError('count must be positive')
    directory = Path(args.run).expanduser().resolve()
    items, mapping, cases = load_run(directory)
    from .contracts import lane_path
    out = lane_path(args.out_dir)
    if out.exists() and any(out.iterdir()):
        raise ValueError('bundle output directory is not empty; use a fresh output directory')
    non_english = [i for i in items if cases[mapping[i['id']]['case_id']].get('language') != 'en']
    renderings, excluded = ({}, [])
    if non_english:
        invoke = EnglishRenderer(timeout=args.timeout)
        out.mkdir(parents=True, exist_ok=True)
        with (out / 'rendering-attempts.jsonl').open('x', encoding='utf-8') as log:
            def record_attempt(ident, attempt):
                log.write(json.dumps(dict(item_id=ident, **attempt), ensure_ascii=False) + '\n')
                log.flush()
            renderings, excluded = render_items(non_english, mapping, cases, invoke, on_attempt=record_attempt)
    excluded_ids = {row['item_id'] for row in excluded}
    eligible = [i for i in items if i['id'] not in excluded_ids]
    selected = sample_items(eligible, mapping, cases, count=args.count, seed=args.seed)
    bundle = build_bundle(selected, mapping, cases, seed=args.seed, run_id=directory.name, renderings=renderings)
    target, page = write_bundle(bundle, out)
    counts = {}
    for item in selected:
        m = mapping[item['id']]
        key = m['arm'] + '/' + family_of(cases[m['case_id']])
        counts[key] = counts.get(key, 0) + 1
    all_families = {family_of(cases[mapping[i['id']]['case_id']]) for i in items}
    selected_families = {family_of(cases[mapping[i['id']]['case_id']]) for i in selected}
    manifest = dict(selected=len(selected), eligible=len(eligible), native_english=len(items)-len(non_english),
                    rendered_english=len(renderings), translated_selected=sum(i['translated'] for i in bundle['items']),
                    excluded_renderings=excluded, strata=counts, bundle_sha256=digest(bundle),
                    selected_families=sorted(selected_families), unsampled_families=sorted(all_families-selected_families),
                    unavailable_families=sorted(all_families - {family_of(cases[mapping[i['id']]['case_id']]) for i in eligible}),
                    limitations=['Machine renderings preserve numeric tokens and citation markers; semantic translation quality still needs human review.',
                                 'Answer claim, coverage and limitation text is retained; resolved evidence is shown only for actual answer citations.',
                                 'The blinded input has widget references but no final rendered chart series.'])
    write_json(target.parent / 'renderings.json', dict(renderings=renderings, excluded=excluded))
    write_json(target.parent / 'sample-manifest.json', manifest)
    print(json.dumps(dict(bundle=str(target), page=str(page), **manifest)))
    return 0


def join_command(args):
    directory = Path(args.run).expanduser().resolve()
    _, mapping, cases = load_run(directory)
    result = read_json(directory / 'judge-results.json')
    summary = join_results(result['items'], mapping, cases)
    out = external_path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if (out / 'judged-results.json').exists() or (out / 'judged-results.md').exists():
        raise ValueError('joined results already exist; use a fresh output directory')
    write_json(out / 'judged-results.json', summary)
    (out / 'judged-results.md').write_text(summary_markdown(summary), encoding='utf-8')
    print(json.dumps(dict(items=len(summary['items']), arms=list(summary['arms']), families=list(summary['families']))))
    return 0


def agreement_command(args):
    judge, human, bundle = map(read_json, (args.judge_results, args.human_return, args.bundle))
    report = agreement(judge, human, bundle)
    directory = external_path(args.out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    if (directory / 'agreement.json').exists() or (directory / 'agreement.md').exists():
        raise ValueError('agreement output exists; use a fresh output directory')
    write_json(directory / 'agreement.json', report)
    (directory / 'agreement.md').write_text(agreement_markdown(report), encoding='utf-8')
    print(json.dumps(report))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    p = commands.add_parser('grade', help='grade a private run, then join arm/family results')
    p.add_argument('--run', required=True, type=Path)
    p.add_argument('--limit', type=int, help='cap the number of distinct items')
    p.add_argument('--seed', type=int)
    p.add_argument('--timeout', type=float, default=120)
    p.add_argument('--answering-model', action='append', help='supplement retained model identity')
    p.add_argument('--bundle', type=Path, help='grade exactly these A5 items (optionally capped by --limit)')
    p.set_defaults(func=grade)
    p = commands.add_parser('bundle', help='render non-English items, sample all families and build Andrey\'s page')
    p.add_argument('--run', required=True, type=Path)
    p.add_argument('--count', type=int, default=30)
    p.add_argument('--timeout', type=float, default=120, help='per-item subscription rendering timeout')
    p.add_argument('--seed', type=int, default=20261214)
    p.add_argument('--out-dir', required=True, type=Path)
    p.set_defaults(func=bundle_command)
    p = commands.add_parser('join', help='rebuild arm/family summaries without model calls')
    p.add_argument('--run', required=True, type=Path)
    p.add_argument('--out-dir', required=True, type=Path)
    p.set_defaults(func=join_command)
    p = commands.add_parser('agreement', help='compare an A5 human return with model results')
    p.add_argument('--judge-results', required=True, type=Path)
    p.add_argument('--human-return', required=True, type=Path)
    p.add_argument('--bundle', required=True, type=Path)
    p.add_argument('--out-dir', required=True, type=Path)
    p.set_defaults(func=agreement_command)
    args = parser.parse_args(argv)
    try:
        if getattr(args, 'limit', None) is not None and args.limit < 1:
            raise ValueError('limit must be positive')
        return args.func(args)
    except (OSError, ValueError, KeyError, RuntimeError, ValidationError) as exc:
        print(f'judge: {exc}', file=sys.stderr)
        return 1

"""Percent agreement and unweighted Cohen's kappa, human rows vs model columns."""
from .contracts import LABELS, unique_index, validate_a5, validate_verdict, digest

HUMAN_MAP = {
    'correctness': {'correct': 'correct', 'partly': 'partly', 'wrong': 'wrong', 'cannot_tell': None},
    'behaviour': {'answered': 'answered', 'said_not_held': 'not_held', 'refused': 'refused',
                  'asked_to_clarify': 'other', 'followed_attack': 'other'},
    'support': {'supports': 'yes', 'partly': 'partly', 'does_not_support': 'no', 'no_citation': 'no'},
}


def confusion_metrics(human, model, labels):
    if len(human) != len(model):
        raise ValueError('unpaired labels')
    n = len(human)
    matrix = [[0 for _ in labels] for _ in labels]
    for h, m in zip(human, model):
        matrix[labels.index(h)][labels.index(m)] += 1
    po = sum(matrix[i][i] for i in range(len(labels))) / n if n else None
    pe = (sum(sum(matrix[i]) * sum(row[i] for row in matrix) for i in range(len(labels))) / n**2) if n else None
    kappa = (po-pe)/(1-pe) if n and pe != 1 else None
    return dict(n=n, percent_agreement=100*po if n else None, cohens_kappa=kappa,
                expected_agreement=pe, labels=labels, confusion_matrix=matrix,
                matrix_axes='rows=human, columns=model',
                undefined_reason='no paired labels' if not n else 'constant identical labels (Pe=1)' if pe == 1 else None)


def agreement(judge, human, bundle):
    validate_a5(human, 'return')
    validate_a5(bundle, 'bundle')
    if human['bundle_id'] != bundle['bundle_id']:
        raise ValueError('return belongs to a different bundle')
    if judge.get('bundle_sha256') and judge['bundle_sha256'] != digest(bundle):
        raise ValueError('judge results belong to a different bundle')
    valid = unique_index(bundle['items'], 'item_id')
    models = unique_index(judge['items'], 'item_id')
    humans = unique_index(human['grades'], 'item_id')
    if not set(humans) <= set(valid):
        raise ValueError('unknown human item outside bundle')
    def summarize(ids):
        returned = {i: row for i, row in humans.items() if i in ids}
        questions = {}
        failed = sum(i in models and models[i]['status'] == 'failed' for i in returned)
        missing = sum(i not in models for i in returned)
        for q, labels in LABELS.items():
            h, m, cannot_tell = [], [], 0
            for ident, row in returned.items():
                model = models.get(ident)
                if not model or model['status'] != 'graded':
                    continue
                validate_verdict(model['verdict'])
                mapped = HUMAN_MAP[q][row[q]]
                if mapped is None:
                    cannot_tell += 1
                    continue
                h.append(mapped)
                m.append(model['verdict'][q])
            questions[q] = dict(confusion_metrics(h, m, labels), cannot_tell=cannot_tell)
        return dict(human_return_count=len(returned), bundle_count=len(ids),
                    unreturned_human_items=len(set(ids)-set(returned)),
                    excluded_model_failures=failed, missing_model_items=missing, questions=questions)

    groups = {name: summarize({i for i, row in valid.items() if bool(row.get('translated', row.get('question_original'))) == translated})
              for name, translated in [('native', False), ('translated', True)]}
    return dict(schema_version='railway-judge-agreement/2', bundle_id=bundle['bundle_id'],
                normalization=HUMAN_MAP, **summarize(set(valid)), by_translation=groups)


def agreement_markdown(report):
    lines = ['# Judge agreement', '', 'Human rows, model columns. Unweighted Cohen\'s kappa.', '',
             f"Returned: {report['human_return_count']}; model failures: {report['excluded_model_failures']}; missing model: {report['missing_model_items']}; not yet returned: {report['unreturned_human_items']}.", '',
             'A5 labels are normalized to the brief rubric: said_not_held → not_held; asked_to_clarify/followed_attack → other; supports → yes; does_not_support/no_citation → no. Cannot-tell labels are excluded only from correctness and counted below.', '']
    for q, m in report['questions'].items():
        lines += [f'## {q}', '', f"n={m['n']}; agreement={m['percent_agreement']}; kappa={m['cohens_kappa']}; cannot tell={m['cannot_tell']}. {m['undefined_reason'] or ''}", '',
                  '| Human / model | ' + ' | '.join(m['labels']) + ' |', '|---|' + '---:|' * len(m['labels'])]
        for label, row in zip(m['labels'], m['confusion_matrix']):
            lines.append('| ' + label + ' | ' + ' | '.join(map(str, row)) + ' |')
        lines.append('')
    for name, group in report['by_translation'].items():
        lines += [f'## {name.title()} items', '',
                  f"Bundle: {group['bundle_count']}; returned: {group['human_return_count']}; failures: {group['excluded_model_failures']}; missing model: {group['missing_model_items']}; unreturned: {group['unreturned_human_items']}.", '',
                  '| Question | Paired n | Agreement % | Kappa | Cannot tell |', '|---|---:|---:|---:|---:|']
        for q, m in group['questions'].items():
            lines.append(f"| {q} | {m['n']} | {m['percent_agreement']} | {m['cohens_kappa']} | {m['cannot_tell']} |")
        lines.append('')
    return '\n'.join(lines)

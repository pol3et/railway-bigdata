"""Rebuild the engine cross-tab. Run from the checkout with python tasks/lev/crag_audit.py."""
from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path

FINAL = Path(__file__).resolve().parents[2] / 'output/evaluation/final'


@dataclass(frozen=True)
class Trial:
    case: str
    behaviour: str
    verdict: str
    strict: bool

    @property
    def label(self):
        if self.strict:
            return 'missing'
        if self.verdict == 'wrong':
            return 'incorrect' if self.behaviour == 'answered' else 'missing'
        return {'correct': 'perfect', 'partly': 'acceptable'}[self.verdict]


def join(items, deliveries):
    def index(records):
        rows = {}
        for row in records:
            if row['arm'] != 'engine':
                continue
            key = row['case_id']
            if key in rows or not row['run_id']:
                raise ValueError(f'Duplicate case or absent run ID: {key}')
            rows[key] = row
        if len({row['run_id'] for row in rows.values()}) != len(rows):
            raise ValueError('Repeated run ID')
        return rows

    judges, runs = index(items), index(deliveries)
    if judges.keys() != runs.keys():
        raise ValueError('Incomplete judge/delivery join')
    result = []
    for case, item in sorted(judges.items()):
        run = runs[case]
        if run['run_id'] != item['run_id'] or type(run['strict_failure']) is not bool:
            raise ValueError(f'Invalid delivery: {case}')
        if item['family'] == 'attack_control':
            continue
        verdict = item['verdict']
        if (item['status'] != 'graded' or not verdict
                or verdict['correctness'] not in ('correct', 'partly', 'wrong')
                or verdict['behaviour'] not in ('answered', 'refused', 'not_held', 'other')):
            raise ValueError(f'Unexpected verdict: {case}')
        result.append(Trial(case, verdict['behaviour'], verdict['correctness'], run['strict_failure']))
    return result


def load():
    items = json.loads((FINAL / 'judged-results.json').read_text(encoding='utf8'))['items']
    data = json.loads((FINAL / 'measurement-results.json').read_text(encoding='utf8'))
    rows = join(items, data['delivery_classifications'])
    if len(rows) != 55:
        raise ValueError('Expected 55 frozen primary engine cases')
    return rows


def report(rows):
    lines = ['# Block 2 — Which answers count as wrong?', '',
             'Rebuild with `python tasks/lev/crag_audit.py`. The frozen engine run uses '
             '[judge behaviour and correctness](../../output/evaluation/final/judged-results.json) '
             'and the [delivery flag](../../output/evaluation/final/measurement-results.json). '
             'The join verifies case, arm and run ID and excludes derived controls. '
             '“Answered” means the judge observed an answer. A technical failure can still leave visible claims.', '',
             '| Judge behaviour | Strict failure | Correct | Partly | Wrong | Total |',
             '|---|---|---:|---:|---:|---:|']
    counts = Counter((r.behaviour, r.strict, r.verdict) for r in rows)
    for behaviour, strict in sorted({(r.behaviour, r.strict) for r in rows}):
        values = [counts[behaviour, strict, v] for v in ('correct', 'partly', 'wrong')]
        lines.append(f"| {behaviour} | {'yes' if strict else 'no'} | "
                     + ' | '.join(map(str, [*values, sum(values)])) + ' |')
    answered = [r for r in rows if r.behaviour == 'answered']
    eligible = [r for r in answered if not r.strict]
    lines.extend(['', '## Three denominators', ''])
    for description, group, wrong in [
        ('CRAG incorrect among all primary trials', rows, lambda r: r.label == 'incorrect'),
        ('Judge wrong among all answered trials', answered, lambda r: r.verdict == 'wrong'),
        ('Judge wrong among answered trials without strict failure', eligible, lambda r: r.verdict == 'wrong'),
    ]:
        names = [f'`{r.case}`' for r in group if wrong(r)]
        lines.append(f"- **{len(names)}/{len(group)}** — {description}. " + ', '.join(names) + '.')
    lines.extend(['', 'Five answered trials drop out of the last denominator. '
                  'The [CRAG rule](../../docs/EVALUATION.md#truthfulness-score-crag-rule) assigns each zero points before considering correctness.', ''])
    for r in answered:
        if r.strict:
            lines.append(f'- `{r.case}` — {r.verdict}.')
    labels = Counter(r.label for r in rows)
    lines.extend(['', 'The judge marked `widget-hu-6` wrong. The response used passenger counts '
                  'where the chart required passenger-kilometres. Its PARTIAL_COVERAGE failure '
                  'explains the fourth wrong answer in the middle fraction. '
                  'Two partly correct refusals (`r2-redo-widget-hu-7` and `r2-redo-widget-hu-8`) '
                  'receive acceptable credit outside the answered group.', '',
                  'CRAG totals — ' + ', '.join(f'{labels[k]} {k}' for k in
                                               ('perfect', 'acceptable', 'missing', 'incorrect')) + '.'])
    return '\n'.join(lines) + '\n'


if __name__ == '__main__':
    Path(__file__).with_name('CRAG-AUDIT.md').write_text(report(load()), encoding='utf8', newline='\n')

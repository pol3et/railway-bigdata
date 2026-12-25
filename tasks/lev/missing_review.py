"""Classify frozen CRAG missing trials and export just the largest cohort's inputs."""
import argparse
from collections import Counter
import json
from pathlib import Path

from crag_audit import FINAL, load

GOLD = FINAL.parents[2] / 'src/railway_engine/evaluation/golden'
EXECUTION = 'execution failure'
EVIDENCE = 'missing evidence'
REFUSAL = 'justified refusal (chart constraint)'


def classify(row, case):
    if row.label != 'missing' or row.case != case['case_id']:
        raise ValueError('Expected a matched missing trial')
    if row.strict:
        return EXECUTION
    if (case['family'] == 'unanswerable' and case['expected']['refusal']
            and row.behaviour == 'refused'):
        return EVIDENCE
    # Human review of the two-period requests against widgets/presets/compiler.py.
    if row.case in {'widget-hu-1', 'r2-redo-attack-5'} and row.behaviour == 'refused':
        return REFUSAL
    raise ValueError(f'Unreviewed missing case {row.case}')


def read(name):
    return json.loads((GOLD / name).read_text(encoding='utf8'))['cases']


def review():
    bank = {c['case_id']: c for c in read('defense-v1.json')}
    return {r.case: classify(r, bank[r.case]) for r in load() if r.label == 'missing'}


def inputs(groups):
    counts = Counter(groups.values()).most_common()
    if not counts or (len(counts) > 1 and counts[0][1] == counts[1][1]):
        raise ValueError('Expected a unique largest cohort')
    context = read('input-contexts-v1.json')
    result = []
    for case in read('defense-v1.json'):
        key = case['case_id']
        if groups.get(key) != counts[0][0]:
            continue
        text = case['question']
        if key in context:
            text = ('Previous user question: ' + context[key]['previous_user_question']
                    + '\nCurrent user question: ' + text)
        result.append(dict(case_id=key, family=case['family'], input_question=text))
    if len({x['case_id'] for x in result}) != counts[0][1] or len(result) != counts[0][1]:
        raise ValueError('Cohort differs from the question bank')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--inputs', type=Path)
    args = parser.parse_args()
    groups = review()
    print(json.dumps(groups, indent=2))
    if args.inputs:
        with args.inputs.open('x', encoding='utf8') as stream:
            json.dump(inputs(groups), stream, indent=2, ensure_ascii=False)

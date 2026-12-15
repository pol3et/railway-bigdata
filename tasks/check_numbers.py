#!/usr/bin/env python3
"""Validate final-run headlines against committed evidence (stdlib only)."""
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]


def expected_headlines(data):
    quality = data['quality_by_arm']['value']
    arms = []
    for arm in ('lexical', 'bounded', 'engine'):
        row = quality[arm]
        n = row['n']
        correct = round(row['accuracy_pct'] * n / 100)
        lo, hi = row['wilson95']
        arms.append(f'{arm} {correct}/{n} ({row["accuracy_pct"]:.1f}%; '
                    f'Wilson 95% {lo*100:.1f}–{hi*100:.1f}%; '
                    f'{n-correct} non-successes)')
    fail = data['failure_analysis']['value']
    calls = data['call_reconciliation']['value']
    return ('Final measured headlines: ' + '; '.join(arms) + '. '
            f'Strict technical failures {fail["strict_technical_failures"]}/'
            f'{fail["dispatched"]} ({fail["strict_failure_share"]*100:.1f}%; '
            'interval not reported by producer). '
            f'Hosted spend including smoke/qualification '
            f'${calls["scope_total_micro_usd"]/1e6:.6f}. '
            '189/189 trials finished; 55 primary cases and eight derived clean '
            'controls per arm; zero pending/failed judges.')


def validate(path, text, data):
    errors = []
    blocks = re.findall(r'<!-- measured-headlines -->\s*(.*?)\s*'
                        r'<!-- /measured-headlines -->', text, re.S)
    if blocks != [expected_headlines(data)]:
        errors.append(f'{path}: missing, duplicate or mismatched headline block')
    # Also inspect repeated prose outside the canonical block: a change to a
    # filled accuracy slot must fail even if the summary block was left intact.
    for arm, correct, n, pct, lo, hi in re.findall(
            r'\b(lexical|bounded|engine) (\d+)/(\d+) '
            r'\(([\d.]+)%; Wilson 95% ([\d.]+)–([\d.]+)%;', text):
        row = data['quality_by_arm']['value'][arm]
        want = (str(round(row['accuracy_pct']*row['n']/100)), str(row['n']),
                f'{row["accuracy_pct"]:.1f}',
                f'{row["wilson95"][0]*100:.1f}', f'{row["wilson95"][1]*100:.1f}')
        # Validity/retrieval have other denominators and are not accuracies.
        if n == '55' and (correct, n, pct, lo, hi) != want:
            errors.append(f'{path}: {arm} accuracy disagrees with RESULTS.json')
    failure = data['failure_analysis']['value']
    for count, n, pct in re.findall(
            r'(\d+)/(\d+) (?:strict technical failures )?\(([\d.]+)%; '
            r'(?:no interval supplied|interval not reported by producer)', text):
        if (int(count), int(n), pct) != (
                failure['strict_technical_failures'], failure['dispatched'],
                f'{failure["strict_failure_share"]*100:.1f}'):
            errors.append(f'{path}: strict failure headline disagrees')
    for spend in re.findall(r'(?:Combined hosted spend|Hosted spend including '
                            r'smoke/qualification) \$([\d.]+)', text):
        if spend.rstrip('.') != f'{data["call_reconciliation"]["value"]["scope_total_micro_usd"]/1e6:.6f}':
            errors.append(f'{path}: hosted spend disagrees')
    return errors


def main():
    data = json.loads((ROOT/'output/evaluation/final/RESULTS.json').read_text())
    paths = [ROOT/'README.md', ROOT/'docs/defense/REPORT.md',
             *sorted((ROOT/'tasks/team/defense-kit').glob('*.md'))]
    errors = [error for path in paths
              for error in validate(path.relative_to(ROOT), path.read_text(), data)]
    for error in errors:
        print(error, file=sys.stderr)
    print(f'Final measured headlines: {len(paths)} documents; '
          f'{len(errors)} mismatches')
    return bool(errors)


if __name__ == '__main__':
    sys.exit(main())

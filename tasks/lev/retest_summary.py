"""Summarize local application receipts. Require one matching receipt per input."""
from collections import Counter
import json
from pathlib import Path
from statistics import median
import sys

from missing_review import inputs, review


def summarize(batch, receipts):
    expected = {item['case_id']: item['input_question'] for item in batch}
    if not expected or len(expected) != len(batch) or len(batch) != len(receipts):
        raise ValueError('Incomplete or repeated cohort')
    results, runs = {}, set()
    for record in receipts:
        key = record['case_id']
        if key in results or key not in expected or expected[key] != record['question']:
            raise ValueError('Duplicate, unknown or altered question')
        if record['model'] != 'qwen3.8-27b':
            raise ValueError('Mixed model configuration')
        run = record.get('run_id')
        if run and run in runs:
            raise ValueError('Duplicate application run')
        runs.add(run)
        terminal = record.get('terminal') or {}
        if terminal and not run:
            raise ValueError('Terminal without run')
        results[key] = (terminal.get('status', 'no_terminal'),
                        terminal.get('finishReason') or 'missing receipt',
                        terminal.get('latencyMs'))
    return results


def render(results):
    times = [t for _, _, t in results.values() if t is not None]
    counts = Counter(s for s, _, _ in results.values())
    lines = [', '.join(f'{n} {s}' for s, n in sorted(counts.items())) + '.']
    if times:
        lines.append(f'Median terminal latency {median(times)/1000:.2f} s across {len(times)} recorded latencies.')
    lines += ['', '| Case | Terminal | Reason | Time (ms) |', '|---|---|---|---:|']
    for key, (status, reason, ms) in sorted(results.items()):
        code = reason.split(':', 1)[0].replace('|', '/')
        lines.append(f'| `{key}` | {status} | {code} | {ms if ms is not None else "—"} |')
    return '\n'.join(lines)


if __name__ == '__main__':
    batch = inputs(review())
    receipts = [json.loads((Path(sys.argv[1]) / (x['case_id'] + '.json')).read_text(encoding='utf8'))
                for x in batch]
    print(render(summarize(batch, receipts)))

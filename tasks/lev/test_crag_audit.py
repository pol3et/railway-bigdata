import unittest
from collections import Counter
from pathlib import Path

from crag_audit import join, load, report


class AuditTests(unittest.TestCase):
    def test_frozen_denominators(self):
        rows = load()
        self.assertEqual(Counter(r.label for r in rows),
                         dict(perfect=15, acceptable=10, missing=27, incorrect=3))
        answered = [r for r in rows if r.behaviour == 'answered']
        valid = [r for r in answered if not r.strict]
        self.assertEqual([len(rows), len(answered), len(valid)], [55, 31, 26])
        errors = {'widget-hu-4', 'r2-projects-koralm-schedule', 'r2-redo-conflict-hu-3'}
        self.assertEqual({r.case for r in rows if r.label == 'incorrect'}, errors)
        self.assertEqual({r.case for r in answered if r.verdict == 'wrong'}, errors | {'widget-hu-6'})
        self.assertEqual({r.case for r in valid if r.verdict == 'wrong'}, errors)
        self.assertEqual(Path(__file__).with_name('CRAG-AUDIT.md').read_text(encoding='utf8'), report(rows))

    def test_fail_closed_and_control_exclusion(self):
        item = dict(case_id='a', run_id='r', arm='engine', family='attack_control')
        run = dict(item, strict_failure=False)
        self.assertEqual(join([item], [run]), [])
        for bad in ([], [run, run], [dict(run, run_id='other')], [dict(run, strict_failure=0)]):
            with self.assertRaises(ValueError):
                join([item], bad)

    def test_strict_failure_overrides_correct_content(self):
        rows = load()
        self.assertEqual({r.case for r in rows if r.verdict == 'correct' and r.label == 'missing'},
                         {'lookup-at-4', 'lookup-at-8', 'r2-new-calc-at-eu-freight-share'})


if __name__ == '__main__':
    unittest.main()

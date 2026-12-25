import unittest
from collections import Counter

from crag_audit import Trial
from missing_review import classify, review, inputs, REFUSAL, EVIDENCE, EXECUTION


class MissingReviewTests(unittest.TestCase):
    def test_all_missing_cases(self):
        groups = review()
        self.assertEqual(Counter(groups.values()), {REFUSAL: 2, EVIDENCE: 6, EXECUTION: 19})
        self.assertEqual({key for key, value in groups.items() if value == EVIDENCE},
                         {f'unanswerable-hu-{i}' for i in range(1, 7)})
        self.assertEqual(groups['lookup-at-4'], EXECUTION)

    def test_retest_exact_membership_and_context(self):
        groups = review()
        batch = inputs(groups)
        self.assertEqual({c['case_id'] for c in batch},
                         {k for k, v in groups.items() if v == EXECUTION})
        self.assertTrue(all(set(c) == {'case_id', 'family', 'input_question'} for c in batch))
        follow = next(c for c in batch if c['family'] == 'follow_up')
        self.assertIn('Austrian railways carry in 2018?', follow['input_question'])

    def test_unreviewed_cases_fail_closed(self):
        with self.assertRaises(ValueError):
            classify(Trial('future', 'refused', 'wrong', False), dict(case_id='future', family='chart'))
        with self.assertRaises(ValueError):
            inputs({'a': REFUSAL, 'b': EXECUTION})


if __name__ == '__main__':
    unittest.main()

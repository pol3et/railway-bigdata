import unittest

from retest_summary import summarize, render


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.batch = [dict(case_id='one', input_question='First'), dict(case_id='two', input_question='Second')]
        self.first = dict(case_id='one', question='First', model='qwen3.8-27b', run_id='a',
                          terminal=dict(status='completed', finishReason='answered', latencyMs=1500))
        self.second = dict(case_id='two', question='Second', model='qwen3.8-27b', error='timeout')

    def test_preserves_missing_terminal(self):
        text = render(summarize(self.batch, [self.second, self.first]))
        self.assertIn('1 no_terminal', text)
        self.assertIn('1.50 s across 1 recorded', text)

    def test_rejects_misaligned_receipts(self):
        for second in [self.first, dict(self.second, question='different'), dict(self.second, run_id='a'),
                       dict(self.second, model='different'), dict(self.second, terminal={'status': 'completed'})]:
            with self.assertRaises(ValueError):
                summarize(self.batch, [self.first, second])
        with self.assertRaises(ValueError):
            summarize(self.batch, [self.first])


if __name__ == '__main__':
    unittest.main()

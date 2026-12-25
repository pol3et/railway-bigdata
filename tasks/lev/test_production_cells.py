import unittest
from unittest.mock import patch
from pathlib import Path
import tempfile

import production_cells as cells


class CellTests(unittest.TestCase):
    def setUp(self):
        self.row = dict(bbox_norm=[0, 0, .5, .5], text='1,20', value_num='1.20')

    def test_decimal_and_printed_equality_differ(self):
        result = cells.score([self.row], [dict(self.row, text='1.2', value_num='1.2')])
        self.assertEqual((result['exact'], result['numeric']), (0, 1))
        blank = cells.score([self.row], [dict(self.row, value_num=None)])
        self.assertEqual((blank['exact'], blank['numeric']), (1, 0))

    def test_one_to_one_and_empty_output(self):
        self.assertEqual(cells.score([self.row] * 2, [self.row])['numeric'], 1)
        far = dict(self.row, bbox_norm=[.6, .6, .9, .9])
        for guesses in [[], [far]]:
            result = cells.score([self.row], guesses)
            self.assertEqual((result['labels'], result['matched'], result['exact'], result['numeric']),
                             (1, 0, 0, 0))

    def test_missing_source_fails_instead_of_shrinking_sample(self):
        with tempfile.TemporaryDirectory() as root, self.assertRaisesRegex(ValueError, 'source_missing'):
            cells.evaluate(Path(root))

    def test_no_annotation_input(self):
        seen = []
        def observe(data, page):
            seen.append(set(page))
            return dict(cells=[])
        with patch.object(cells, 'production', observe), patch.object(cells.a1, 'load_source', return_value=b'x'), \
                patch.object(cells.TextLayerReader, 'read', return_value=dict(cells=[])):
            rows = cells.evaluate('.')["pages"]
        self.assertEqual(seen, [{'language', 'page_no'}] * 4)
        self.assertEqual(sum(r['production']['labels'] for r in rows), 17)


if __name__ == '__main__':
    unittest.main()

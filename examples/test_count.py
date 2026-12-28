import json
import os
from pathlib import Path
import unittest

import sys


class Count(unittest.TestCase):
    def test_size(self):
        from count import count
        self.assertEqual(count([]), 0)
        items = [1, 2]
        self.assertEqual(count(items), 2)
        self.assertEqual(items, [1, 2])


if __name__ == '__main__':
    if sys.argv[1:]==['--dev']:
        from developer import measure
        def check():
            from count import count
            if count([0])!=1:
                raise RuntimeError('数量自查失败')
        measure(Path(__file__).with_name('count.py'),Count,check)
        raise SystemExit(0)
    result = unittest.main(exit=False).result
    ok = result.testsRun == 1 and result.wasSuccessful() and not result.skipped
    Path(os.environ['MS_QA_RESULT']).write_text(json.dumps({'empty':'pass' if ok else 'fail'}))
    raise SystemExit(0 if ok else 1)

import json
import os
from pathlib import Path
import unittest

from count import count


class Count(unittest.TestCase):
    def test_size(self):
        self.assertEqual(count([]), 0)
        items = [1, 2]
        self.assertEqual(count(items), 2)
        self.assertEqual(items, [1, 2])


if __name__ == '__main__':
    result = unittest.main(exit=False).result
    ok = result.testsRun == 1 and result.wasSuccessful() and not result.skipped
    Path(os.environ['MS_QA_RESULT']).write_text(json.dumps({'empty':'pass' if ok else 'fail'}))
    raise SystemExit(0 if ok else 1)

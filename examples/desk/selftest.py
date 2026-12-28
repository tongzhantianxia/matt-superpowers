"""Developer unit checks. No browser, HTTP listener, QA runner or load generator."""
from contextlib import closing
import sqlite3
import tempfile
from pathlib import Path
import unittest
from service import create


class Storage(unittest.TestCase):
    def test_insert_and_invalid_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/'dev.db'
            with closing(sqlite3.connect(db)) as conn:
                conn.execute('create table tickets(bucket text,id text,title text,primary key(bucket,id))')
                create(db,'team','one',' sample ')
                with self.assertRaises(ValueError):
                    create(db,'team','two','   ')
                self.assertEqual(conn.execute('select title from tickets').fetchall(),[('sample',)])


if __name__=='__main__':
    unittest.main()

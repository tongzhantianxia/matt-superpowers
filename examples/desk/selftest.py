"""Separate unit coverage, functional self-check and developer browser smoke."""
from contextlib import closing
import sqlite3
import tempfile
from pathlib import Path
import unittest
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from developer import measure


class Storage(unittest.TestCase):
    def test_insert_and_invalid_input(self):
        from storage import create
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/'dev.db'
            with closing(sqlite3.connect(db)) as conn:
                conn.execute('create table tickets(bucket text,id text,title text,primary key(bucket,id))')
                create(db,'team','one',' sample ')
                with self.assertRaises(ValueError):
                    create(db,'team','two','   ')
                self.assertEqual(conn.execute('select title from tickets').fetchall(),[('sample',)])


    def test_retry(self):
        from storage import create
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/'dev.db'
            with closing(sqlite3.connect(db)) as conn:
                conn.execute('create table tickets(bucket text,id text,title text,primary key(bucket,id))')
                create(db,'team','1','a'*40)
                create(db,'team','1','duplicate')
                self.assertEqual(conn.execute('select title from tickets').fetchall(),[('a'*40,)])
                with self.assertRaises(ValueError):
                    create(db,'team','2','a'*41)


def inspect_sample():
    from storage import create
    # Out-of-band functional check, deliberately outside the coverage window.
    with tempfile.TemporaryDirectory() as tmp:
        target=Path(tmp)/'sample.db'
        with closing(sqlite3.connect(target)) as conn:
            conn.execute('create table tickets(bucket text,id text,title text,primary key(bucket,id))')
            create(target,'agent','sample',' 工单 ')
            if conn.execute('select * from tickets').fetchall()!=[('agent','sample','工单')]:
                raise RuntimeError('存储自查失败')


if __name__=='__main__':
    measure(Path(__file__).with_name('storage.py'),Storage,inspect_sample,'dev-smoke.mjs',storage_scenario=True)

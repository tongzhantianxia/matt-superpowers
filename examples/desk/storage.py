from contextlib import closing
import sqlite3


def create(db, bucket, ident, title):
    title=title.strip()
    if not 1 <= len(title) <= 40:
        raise ValueError('title')
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute('insert or ignore into tickets values (?,?,?)',(bucket,ident,title))

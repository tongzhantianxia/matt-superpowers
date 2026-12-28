"""Ephemeral synthetic demo. Never bind externally or accept real user data."""
from contextlib import contextmanager, closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import threading


def create(db, bucket, ident, title):
    title=title.strip()
    if not 1 <= len(title) <= 40:
        raise ValueError('title')
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute('insert or ignore into tickets values (?,?,?)',(bucket,ident,title))


@contextmanager
def fixture(db):
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute('create table tickets(bucket text,id text,title text,primary key(bucket,id))')

    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def reply(self, value, status=200):
            html=isinstance(value,bytes)
            data=value if html else json.dumps(value).encode()
            self.send_response(status)
            self.send_header('Content-Type',('text/html' if html else 'application/json')+'; charset=utf-8')
            self.send_header('Content-Length',str(len(data)))
            self.send_header('Cache-Control','no-store')
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path=='/':
                return self.reply(Path(__file__).with_name('index.html').read_bytes())
            if self.path!='/tickets':
                return self.reply({},404)
            with closing(sqlite3.connect(db)) as conn:
                rows=conn.execute('select title from tickets where bucket=? order by rowid',
                                  (self.headers.get('X-Fixture','default'),))
                self.reply([r[0] for r in rows])

        def do_POST(self):
            if self.path!='/tickets' or self.headers.get('Content-Type')!='application/json':
                return self.reply({},400)
            bucket=self.headers.get('X-Fixture','default')
            try:
                data=json.loads(self.rfile.read(min(int(self.headers['Content-Length']),4096)))
                create(db,bucket,data['id'],data['title'])
            except (ValueError,KeyError,TypeError,AttributeError):
                return self.reply({},400)
            # Simulate an ambiguous acknowledgement after a committed write.
            if bucket=='retry' and not self.server.lost:
                self.server.lost=True
                return self.reply({'accepted':False})
            self.reply({'accepted':True})

    with ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
        server.lost=False
        thread=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':0.05},daemon=True)
        thread.start()
        try:
            yield 'http://127.0.0.1:%d/'%server.server_port
        finally:
            server.shutdown()
            thread.join()

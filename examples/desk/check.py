"""Independent checks against an ephemeral local fixture only."""
import concurrent.futures
import json
import math
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.request import build_opener, ProxyHandler

from service import fixture, create

out = Path(os.environ['MS_QA_DIR'])
results = {}


def storage(db):
    create(db, 'unit', '1', '巡检')
    create(db, 'unit', '1', '重复')
    with sqlite3.connect(db) as conn:
        results['unit'] = 'pass' if conn.execute('select title from tickets').fetchall()==[('巡检',)] else 'fail'
    for bad in ('   ', 'x'*41):
        try:
            create(db, 'reject', '2', bad)
        except ValueError:
            continue
        raise AssertionError('invalid title accepted')
    with sqlite3.connect(db) as conn:
        results['reject']='pass' if conn.execute('select count(*) from tickets').fetchone()==(1,) else 'fail'


def page(db, url):
    p=subprocess.run(['node','examples/desk/page.mjs'],env=dict(os.environ,DESK_URL=url))
    results.update(json.loads(Path(os.environ['MS_QA_RESULT']).read_text()))
    with sqlite3.connect(db) as conn:
        for case, expected in [('persist','例行巡检'),('retry','安全重试'),('explore','X'*40)]:
            rows=conn.execute('select title from tickets where bucket=?',(case,)).fetchall()
            if rows!=[(expected,)]:
                results[case]='fail'
    if p.returncode and 'fail' not in results.values():
        raise RuntimeError('browser did not finish')


def load(db,url):
    create(db,'default','1','巡检')
    def read(_):
        start=time.perf_counter()
        with build_opener(ProxyHandler({})).open(url+'tickets',timeout=5) as response:
            valid=response.status==200 and json.load(response)==['巡检']
        return (time.perf_counter()-start)*1000, valid
    results['read']='pass' if read(0)[1] else 'fail'
    n=60
    before=time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        data=list(pool.map(read,range(n)))
    seconds=time.perf_counter()-before
    latencies=sorted(ms for ms,ok in data)
    failed=sum(not ok for ms,ok in data)
    stats=dict(planned=n, completed=len(data), errors=failed, workers=4, seconds=round(seconds,5),
               rps=round(len(data)/seconds,2), **{'p%d_ms'%p:round(latencies[math.ceil(n*p/100)-1],3)
                                                  for p in (50,95,99)})
    (out/'performance.json').write_text(json.dumps({'sample':stats}))
    results['sample']='pass' if not failed and len(data)==n else 'fail'


with tempfile.TemporaryDirectory() as temp:
    db=Path(temp)/'fixture.db'
    with fixture(db) as url:
        if sys.argv[1]=='service':
            storage(db)
        else:
            {'page':page, 'load':load}[sys.argv[1]](db,url)
Path(os.environ['MS_QA_RESULT']).write_text(json.dumps(results))
sys.exit(int(not results or set(results.values())!={'pass'}))

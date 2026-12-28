"""Verify the toolkit and its local sample, without contacting external services."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'tools'))
from compat import require_generic

PY=[sys.executable,'-B']
TASK=PY+[str(ROOT/'tools/task.py')]


def task(cwd,*args,expected=0):
    done=subprocess.run([*TASK,*args],cwd=cwd,stdout=subprocess.PIPE,text=True)
    if done.returncode!=expected:
        raise RuntimeError(f'QA {args[:3]} exited {done.returncode} · {done.stdout}')
    return json.loads(done.stdout)


def demo(cwd):
    task(cwd,'init','examples/desk/qa.json')
    for group in ('service','load','page'):
        task(cwd,'run','desk',group,'--',*PY,'examples/desk/check.py',group)
    result=task(cwd,'gate','desk')
    print('Accepted',result['cases'],result['directory'],flush=True)
    return result


def faults():
    # Inject faults only into a disposable copy. Never rewrite project tests or baselines.
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp).resolve()
        shutil.copytree(ROOT/'examples/desk',root/'examples/desk')
        web=root/'browser'
        web.mkdir()
        shutil.copyfile(ROOT/'browser/qa.mjs',web/'qa.mjs')
        (web/'node_modules').symlink_to(ROOT/'browser/node_modules',target_is_directory=True)
        for args in [('init','-q'),('add','--','examples','browser'),('commit','-qm','fixture')]:
            subprocess.run(['git','-c','user.name=Test','-c','user.email=test@example.invalid',
                            '-c','core.hooksPath=/dev/null','-c','commit.gpgsign=false',*args],
                           check=True,cwd=root,env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')})
        task(root,'init','examples/desk/qa.json')
        page=root/'examples/desk/index.html'
        good=page.read_text()
        page.write_text(good.replace('pending ||=','pending =').replace('grid-template-columns:100%',
                                                                       'grid-template-columns:900px'))
        bad=task(root,'run','desk','page','--',*PY,'examples/desk/check.py','page',expected=1)
        if bad['cases']['persist']!='pass':
            raise RuntimeError('Unaffected persistence check must still pass')
        if any(bad['cases'][c]!='fail' for c in ('retry','layout')):
            raise RuntimeError('Expected both regressions to be detected')
        task(root,'gate','desk',expected=1)
        print('Detected duplicate write and narrow-screen overflow',flush=True)
        page.write_text(good)
        result=demo(root)
        if result['attempts']!=4 or 'retry' not in (Path(result['directory'])/'defects.md').read_text():
            raise RuntimeError('Missing original failure or retest')


if __name__=='__main__':
    if Path.cwd().resolve()!=ROOT:
        sys.exit('Run from the toolkit repository root')
    require_generic(ROOT)
    for cmd in (PY+['tools/test_22.py'],PY+['-m','unittest','discover','-s','tests'],
                ['node','--test','browser/visual.test.mjs']):
        subprocess.run(cmd,check=True)
    faults()
    demo(ROOT)

"""Exercise QA in isolated repositories with independent acceptance cases."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

TOOL = Path(__file__).resolve().parents[1] / 'tools/task.py'


class QA(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.repo = self.home / 'app'
        self.repo.mkdir()
        self.env = dict(HOME=str(self.home), PATH=os.environ['PATH'], GIT_CONFIG_GLOBAL=os.devnull)
        self.config = self.home / '.config/matt-superpowers'
        self.config.mkdir(parents=True)
        (self.config / 'managed-root.txt').write_text('-')
        self.git('init', '-q')
        (self.repo / 'a.py').write_text('a=1')
        self.git('add', 'a.py')
        self.git('commit', '-qm', 'base')
        self.spec = dict(id='demo', goal='count', delta={'keep':['old format']},
                         design='sum counts', operations='rollback to last build',
                         requirements=[dict(id='R1', expect='zero on empty', risk='normal',
                                            implementation=['a.py'])],
                         cases=[dict(id='C1', requirement='R1', kind='positive', steps='clear',
                                     expected='zero', check='unit', test='a.py')])

    def git(self,*args):
        subprocess.run(['git','-c','user.name=Test','-c','user.email=test@example.invalid',
                        '-c','core.hooksPath=/dev/null',*args],cwd=self.repo,env=self.env,check=True,capture_output=True)

    def cli(self, *args, code=0):
        p = subprocess.run([sys.executable, '-B', str(TOOL), *args], cwd=self.repo,
                           env=self.env, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode,code,p.stderr or p.stdout)
        return json.loads(p.stdout) if code != 2 else p.stderr

    def init(self, code=0):
        (self.repo/'qa.json').write_text(json.dumps(self.spec))
        result=self.cli('init','qa.json',code=code)
        return self.handoff() if code==0 else result

    def test_manual_transfer_is_local_and_invalidated(self):
        (self.repo/'qa.json').write_text(json.dumps(self.spec))
        self.cli('init','qa.json')
        def transfer(*args,note=''):
            result=subprocess.run([sys.executable,'-B',str(TOOL.with_name('hybrid.py')),*args],
                                  cwd=self.repo,env=self.env,input=note,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            return json.loads(result.stdout)
        transfer('save','demo','--mode','gpt',note='add a failing case')
        self.assertEqual(transfer('resume')['transfer']['source'],'gpt')
        (self.repo/'a.py').write_text('a=2')
        self.assertEqual(transfer('resume','demo')['transfer'],{'stale':True})
        (self.repo/'.project-managed').touch()
        with self.assertRaises(AssertionError):
            transfer('resume','demo')

    def test_evaluator_packet_is_scoped_and_revoked(self):
        (self.repo/'qa.json').write_text(json.dumps(self.spec))
        self.cli('init','qa.json')
        self.cli('packet','demo',code=2)
        self.handoff()
        packet=self.cli('packet','demo')
        self.assertEqual(packet['role'],'Evaluator')
        self.assertEqual(packet['cases'][0]['expected'],'zero')
        self.assertFalse({'history','developer','command','directory'} & packet.keys())
        self.assertNotIn('test',packet['cases'][0])
        self.assertNotIn('implementation',packet['requirements'][0])
        self.assertEqual(packet['fingerprint'],self.cli('resume')['fingerprint'])
        self.cli('rework','demo')
        self.cli('packet','demo',code=2)
        self.handoff()
        (self.repo/'a.py').write_text('a=2')
        self.cli('packet','demo',code=2)
        self.record(code=2)

    def test_development_blocks_qa_until_successful_handoff(self):
        self.spec.update(id='demo')
        (self.repo/'qa.json').write_text(json.dumps(self.spec))
        first=self.cli('init','qa.json')
        marker=self.home/'qa-ran'
        run=('run','demo','unit','--',sys.executable,'-c',f'open({str(marker)!r},"w").close()')
        self.cli(*run,code=2)
        self.assertFalse(marker.exists())
        self.assertEqual(first['phase'],'development')
        self.assertFalse((Path(first['directory'])/'quality.md').exists())
        self.cli('handoff','demo','--',sys.executable,'-c','raise SystemExit(1)',code=1)
        self.cli(*run,code=2)
        self.assertFalse(marker.exists())
        self.assertEqual(self.handoff()['phase'],'qa')
        self.record()
        self.cli('rework','demo')
        self.cli(*run,code=2)
        self.assertFalse(marker.exists())
        self.handoff()
        self.cli('gate','demo',code=1)

    def test_drift_blocks_execution_and_cannot_revive_an_old_handoff(self):
        self.init()
        self.record()
        path=self.repo/'a.py'
        path.write_text('changed')
        self.record(code=2)
        self.assertEqual(self.cli('resume')['phase'],'development')
        path.write_text('a=1')
        self.record(code=2)
        self.cli('gate','demo',code=1)

    def test_missing_inputs_or_changing_self_test_cannot_handoff(self):
        (self.repo/'qa.json').write_text(json.dumps(self.spec))
        self.cli('init','qa.json')
        self.cli('handoff','demo','--',sys.executable,'-c','open("a.py","w").write("b")',code=1)
        self.record(code=2)
        (self.repo/'a.py').unlink()
        self.handoff(code=2)

    def handoff(self,code=0,ident='demo',**changes):
        evidence=dict(unit=1,selfcheck='pass',lines=[100,100],branches=[10,10],playwright=1,
                      skipped=0,failed=0,scope='changed')
        evidence.update(changes)
        script=('import json,os;d=dict(base=os.environ.get("MS_BASE_HEAD"),candidate=os.environ.get("MS_CANDIDATE"));'
                'd.update('+repr(evidence)+');json.dump(d,open(os.environ["MS_DEV_RESULT"],"w"))')
        return self.cli('handoff',ident,'--',sys.executable,'-c',script,code=code)

    def test_new_and_modified_cannot_use_full_coverage_or_replay(self):
        self.spec['delta']={'add':['new'], 'change':['existing']}
        self.init()
        for invalid in (dict(scope='full'),dict(base='0'*40),dict(candidate='old'),
                        dict(lines=[89999,100000]),dict(branches=[79999,100000])):
            result=self.handoff(1,**invalid)
            self.assertEqual(result['phase'],'development')
            self.record(code=2)
            self.cli('gate','demo',code=1)
        self.handoff(lines=[90,100],branches=[80,100])

    def test_keep_cannot_hide_modified_or_untracked_implementation(self):
        self.init()
        self.handoff(lines=[80,100],branches=[70,100],scope='full')
        self.handoff(1,branches=[69,100],scope='full')
        (self.repo/'a.py').write_text('a=2')
        self.handoff(1,scope='full')
        self.git('add','a.py')
        self.git('commit','-qm','changed')
        self.handoff(1,scope='full')
        self.handoff()
        (self.repo/'new.py').write_text('a=3')
        self.spec['requirements'][0]['implementation'].append('new.py')
        self.spec['id']='other'
        (self.repo/'next.json').write_text(json.dumps(self.spec))
        self.cli('init','next.json')
        self.assertEqual(self.cli('resume','other')['phase'],'development')
        self.handoff(1,ident='other',scope='full')

    def test_all_critical_scenarios_and_lines_required_before_qa(self):
        self.spec['delta']={'change':['new logic']}
        self.spec['cases'][0]['critical']=True
        self.spec['cases'].append(dict(self.spec['cases'][0],id='C2'))
        (self.repo/'qa.json').write_text(json.dumps(self.spec))
        self.cli('init','qa.json')
        good=dict(status='pass',lines=[7,7])
        for bad in ({},dict(C1=good),dict(C1=good,C2=dict(good,lines=[99999,100000])),
                    dict(C1=good,C2=dict(good,status='skip')),dict(C1=good,C2=dict(good,lines=[0,0])),
                    dict(C1=good,C2=good,extra=good)):
            self.handoff(1,critical=bad)
            self.record(code=2)
        self.assertEqual(self.handoff(critical=dict(C1=good,C2=good))['attempts'],0)
        self.assertIn('用例结果不完整',self.record(code=2))
        self.cli('gate','demo',code=1)

    def test_core_risk_cannot_be_diluted_by_normal_counts(self):
        self.spec['delta']={'add':['core']}
        self.spec['requirements'].append(dict(self.spec['requirements'][0],id='core',risk='core'))
        for name in ('positive','negative','recovery'):
            self.spec['cases'].append(dict(self.spec['cases'][0],requirement='core',id=name,kind=name))
        (self.repo/'qa.json').write_text(json.dumps(self.spec))
        self.cli('init','qa.json')
        self.handoff(1)
        for lines,branches in ((94,100),(100,89)):
            self.handoff(1,protected={'core':dict(lines=[lines,100],branches=[branches,100])})
        self.handoff(lines=[90,100],branches=[80,100],
                     protected={'core':dict(lines=[95,100],branches=[90,100])})

    def test_developer_evidence_and_thresholds(self):
        self.init()
        for value in [dict(unit=0),dict(selfcheck='fail'),dict(lines=[89,100]),
                      dict(branches=[79,100]),dict(lines=[11,10]),dict(skipped=1),
                      dict(failed=1),dict(branches=[True,1]),dict(scope='unknown')]:
            with self.subTest(value=value):
                self.assertEqual(self.handoff(1,**value)['phase'],'development')
        self.handoff(playwright=0,lines=[90,100],branches=[80,100])
        self.cli('handoff','demo','--',sys.executable,'-c','pass',code=1)
        self.record(code=2)
        self.handoff(lines=[80,100],branches=[70,100],scope='full')
        self.handoff(1,lines=[79,100],scope='full')
        self.handoff(branches=[0,0])

    def test_high_risk_ui_needs_developer_smoke_and_stricter_coverage(self):
        self.spec['requirements'][0].update(ui=True,risk='high')
        self.spec['prototype']='a.py'
        for name in ('negative','recovery','browser','visual'):
            self.spec['cases'].append(dict(self.spec['cases'][0],id=name,kind=name))
        self.init()
        self.handoff(1,playwright=0)
        self.handoff(1,lines=[94,100])
        self.handoff(1,branches=[89,100])
        self.handoff(1,lines=[80,100],scope='full')
        self.assertEqual(self.handoff(lines=[95,100],branches=[90,100])['attempts'],0)

    def record(self, result='pass', code=0, extra=''):
        script = ('import os,json;json.dump({"C1":'+repr(result)+'},'
                  'open(os.environ["MS_QA_RESULT"],"w"));'+extra)
        return self.cli('run','demo','unit','--',sys.executable,'-c',script,code=code)

    def test_reports_and_stale_candidate(self):
        first=self.init()
        self.assertEqual(first['status'],'pending')
        self.cli('gate','demo',code=1)
        self.assertEqual(self.record()['status'],'pass')
        status=self.cli('gate','demo')
        for name in ('PRD.md','design.md','cases.md','quality.md','operations.md','performance.md'):
            self.assertTrue((Path(status['directory'])/name).stat().st_size)
        self.assertIn('未执行',(Path(status['directory'])/'performance.md').read_text())
        self.env['MS_QA_ENV']='new-db'
        self.assertEqual(self.cli('gate','demo',code=1)['cases']['C1'],'stale')
        self.env.pop('MS_QA_ENV')
        (self.repo/'a.py').write_text('a=2')
        self.assertEqual(self.cli('resume')['cases']['C1'],'stale')
        self.cli('gate','demo',code=1)

    def test_no_false_green_and_retest_history(self):
        self.init()
        self.cli('run','demo','unit','--',sys.executable,'-c','pass',code=1)
        for value in ('skip','fail','blocked'):
            self.record(value,1)
            self.cli('gate','demo',code=1)
        self.record('pass',1,'raise SystemExit(3)')
        self.assertEqual(self.record()['attempts'],6)
        self.assertEqual(self.cli('resume')['status'],'pass')

    def test_plan_gaps_and_scope(self):
        self.spec['requirements'][0]['risk']='high'
        self.init(2)
        self.spec['requirements'][0]['risk']='normal'
        self.spec['cases'][0]['requirement']='missing'
        self.init(2)
        self.spec['cases'][0]['requirement']='R1'
        self.spec['cases'][0]['test']='../outside'
        self.init(2)
        self.spec['cases'][0]['test']='a.py'
        self.init()
        self.spec['goal']='other'
        self.init(2)

    def test_worktree_and_protection(self):
        self.init()
        linked=self.home/'linked'
        self.git('worktree','add','--detach','-q',str(linked))
        main=self.repo
        self.repo=linked
        self.cli('resume',code=2)
        (self.config/'managed-root.txt').write_text(str(main))
        for root in (main,linked):
            self.repo=root
            self.assertIn('禁止',self.cli('resume',code=2))

    def test_input_changes_and_artifact_tampering(self):
        self.init()
        self.record('pass',1,'open("a.py","w").write("changed")')
        self.handoff()
        status=self.record()
        folder=Path(status['directory'])
        for path in folder.glob('run-*/result.json'):
            path.write_text('{}')
        self.cli('gate','demo',code=1)
        (self.repo/'qa.json').write_text('{}')
        self.cli('gate','demo',code=2)

    def test_ui_cannot_pass_without_real_browser_artifacts(self):
        self.spec['requirements'][0]['ui']=True
        self.spec['prototype']='a.py'
        self.init(2)
        for name in ('browser','visual'):
            self.spec['cases'].append(dict(self.spec['cases'][0],id=name,kind=name))
        self.init()
        result='{"browser":"pass","visual":"pass","C1":"pass"}'
        self.cli('run','demo','unit','--',sys.executable,'-c',
                 'import os;open(os.environ["MS_QA_RESULT"],"w").write('+repr(result)+')',code=1)
        self.cli('gate','demo',code=1)

    def test_performance_needs_numeric_observations(self):
        self.spec['cases'].append(dict(self.spec['cases'][0],id='latency',kind='performance'))
        self.init()
        self.cli('run','demo','unit','--',sys.executable,'-c',
                 'import os;open(os.environ["MS_QA_RESULT"],"w").write(\'{"C1":"pass","latency":"pass"}\')',code=1)
        self.cli('gate','demo',code=1)


    def test_underloaded_run_and_missing_requirement_evidence(self):
        self.spec['cases'].append(dict(self.spec['cases'][0],id='p',kind='performance',
                                       planned=60,workers=4))
        self.init()
        command="""import os,json
from pathlib import Path
p=Path(os.environ['MS_QA_DIR'])
(p/'result.json').write_text(json.dumps(dict(C1='pass',p='pass')))
(p/'performance.json').write_text(json.dumps({'p':dict(planned=1,completed=1,workers=1,
    seconds=1,errors=0,rps=1,p50_ms=1,p95_ms=1,p99_ms=1)}))
"""
        self.cli('run','demo','unit','--',sys.executable,'-c',command,code=1)
        self.assertEqual(self.cli('gate','demo',code=1)['cases']['p'],'blocked')

    def test_failed_group_preserves_individual_pass_and_skip(self):
        for ident in ('problem','unavailable'):
            self.spec['cases'].append(dict(self.spec['cases'][0],id=ident))
        self.init()
        expected={'C1':'pass','problem':'fail','unavailable':'skip'}
        script=('import os;open(os.environ["MS_QA_RESULT"],"w").write('+
                repr(json.dumps(expected))+');raise SystemExit(1)')
        actual=self.cli('run','demo','unit','--',sys.executable,'-c',script,code=1)
        self.assertEqual(actual['cases'],expected)
        self.assertEqual(self.cli('gate','demo',code=1)['cases'],expected)

    def test_case_named_fail_cannot_mask_runner_error(self):
        self.spec['cases'][0]['id']='fail'
        self.init()
        script='import os;open(os.environ["MS_QA_RESULT"],"w").write(\'{"fail":"pass"}\');raise SystemExit(1)'
        self.cli('run','demo','unit','--',sys.executable,'-c',script,code=1)
        self.cli('gate','demo',code=1)

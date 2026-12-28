import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))
import hybrid as h

SCHEMA = dict(type='object', required=['status'], additionalProperties=False,
              properties={'status':dict(type='string',enum=['pass','fail'])})

class Hybrid(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d=Path(t.name).resolve()
        self.state=self.d/'private'

    def session(self,mode='cc', identity='a'):
        return h.Session(self.state,identity,mode,lambda:(['claude','--tools',''],{},'deepseek-test'))

    def test_manual_only(self):
        for mode in ('cc','gpt'):
            with self.session(mode) as s, mock.patch.object(h,'invoke',side_effect=ValueError('usage_limit_reached')) as call:
                self.assertIsNone(s.ask('review','ok',SCHEMA,self.d)[0])
                self.assertEqual(call.call_count,1)
                self.assertEqual(call.call_args.args[0],mode)
        with self.assertRaises(ValueError):self.session('auto')
        with self.assertRaises(ValueError):
            with self.session(identity='b'):pass

    def test_detect_stall(self):
        g=h.Progress(0)
        for i in range(5):
            g.tool('Read',dict(file_path='x',offset=0),i)
        self.assertEqual(g.stop(10),'repeat')
        g.tool('Edit',dict(file_path='x'),11)
        self.assertFalse(g.stop(15))
        self.assertEqual(g.stop(800),'idle')
        self.assertEqual(g.stop(5000),'timeout')

    def test_mode_change_no_duplicate(self):
        p=self.d/'patch'
        p.write_text('approved later')
        with self.session() as s, mock.patch.object(h,'generate',return_value=(p,{'total':40})) as gen:
            self.assertTrue(s.dispatch(self.d,['cc','--id','test'],'x','fp')['ok'])
        with self.session('gpt') as s, mock.patch.object(h,'generate') as gen:
            self.assertTrue(s.dispatch(self.d,['cc','--id','test'],'x','fp')['reused'])
            self.assertFalse(gen.called)
            p.write_text('tampered')
            with self.assertRaises(ValueError):s.dispatch(self.d,['cc','--id','test'],'x','fp')
            with self.assertRaises(ValueError):s.dispatch(self.d,['cc','--id','test'],'x','different')

    def test_boundaries(self):
        with self.session() as s:
            with self.assertRaises(BlockingIOError):
                with self.session():pass
            with mock.patch.object(h,'invoke') as call:
                self.assertIsNone(s.ask('review','password="sensitive-example"',SCHEMA,self.d)[0])
                call.assert_not_called()
        (self.d/'link').symlink_to(self.state)
        with self.assertRaises(ValueError):h.snapshot(self.d/'link')

    def test_usage(self):
        self.assertEqual(h.usage('cc',dict(input_tokens=10,cache_read_input_tokens=20,output_tokens=5))['total'],35)
        self.assertEqual(h.usage('gpt',dict(input_tokens=30,cached_input_tokens=20,output_tokens=5))['total'],35)
        self.assertEqual(h.usage('cc',{}),None)

    def test_choice(self):
        root=self.d/'.verify/tasks'
        for i in ('one','two'):
            p=root/i
            p.mkdir(parents=True)
            (p/'state.json').write_text(json.dumps(dict(id=i,state='READY_FOR_DEV')))
            if i=='one':self.assertEqual(h.latest(self.d),'one')
        with self.assertRaises(ValueError):h.latest(self.d)

    def test_bad_schema(self):
        for obj in ({'status':'ok'}, {'status':'pass','more':0},[],None,{}):
            with self.assertRaises(ValueError):
                h.validate(obj,SCHEMA)
        h.validate(["value"],dict(type='array',items=dict(type='string')))
        with self.assertRaises(ValueError):h.validate([' '],dict(type='array',items=dict(type='string')))

    def test_real_child_no_tools(self):
        code = """import sys,json
sys.stdin.read()
print(json.dumps(dict(type='result',subtype='success',modelUsage={sys.argv[1]:{}},
    result=json.dumps({'status':'pass'}),usage=dict(input_tokens=12,output_tokens=13))))
"""
        for model in ('deepseek-test','another'):
            with self.session() as s:
                s.factory=lambda:([sys.executable,'-c',code,model,'--tools',''],{},'deepseek-test')
                result,_=s.ask('review','brief',SCHEMA,self.d)
                self.assertEqual(result is None, model=='another')
        self.assertEqual(h.snapshot(self.state)['tokens']['cc/review']['total'],25)
        self.assertEqual(h.snapshot(self.state)['unmetered'],1)

    def test_gpt_usage_and_failure(self):
        cmd=self.d/'codex'
        cmd.write_text("""#!/usr/bin/env python3
import sys,json
from pathlib import Path
assert 'read-only' in sys.argv and '--no-subagents' in sys.argv
if 'fail' in sys.stdin.read():sys.exit(1)
Path(sys.argv[sys.argv.index('-o')+1]).write_text('{"status":"pass"}')
print(json.dumps(dict(type='turn.completed',usage=dict(input_tokens=15,cached_input_tokens=7,output_tokens=4))))
""")
        cmd.chmod(0o700)
        with mock.patch.dict(os.environ,PATH=str(self.d)+os.pathsep+os.environ['PATH']), self.session('gpt') as s:
            s.factory=mock.Mock(side_effect=AssertionError)
            self.assertEqual(s.ask('review','pass',SCHEMA,self.d)[0],{'status':'pass'})
            self.assertIsNone(s.ask('review','fail',SCHEMA,self.d)[0])
            self.assertEqual(s.summary()['tokens']['gpt/review']['total'],19)
            s.factory.assert_not_called()

    def test_actual_dispatch_and_repeat_stop(self):
        code="""import json,hashlib,sys,time
from pathlib import Path
p=Path.cwd()
print('本地证据',p,flush=True)
(p/'changes.patch').write_text('patch')
(p/'attempt.json').write_text(json.dumps(dict(outcome='patch',patch_sha256=hashlib.sha256(b'patch').hexdigest())))
e=json.dumps(dict(type='assistant',message=dict(content=[dict(type='tool_use',name='Read',input={'path':'x'})])))
if sys.argv[-1]=='loop':
    (p/'events.jsonl').write_text((e+chr(10))*5)
    time.sleep(30)
else:
    (p/'events.jsonl').write_text(json.dumps(dict(type='result',usage=dict(input_tokens=12,output_tokens=9)))+chr(10))
"""
        with self.session() as s:
            self.assertTrue(s.dispatch(self.d,[sys.executable,'-c',code,'--id','x'],'task','abc')['ok'])
            with self.assertRaisesRegex(ValueError,'repeat'):
                s.dispatch(self.d,[sys.executable,'-c',code,'--id','loop'],'task','abc')
            self.assertEqual(s.summary()['last']['status'],'blocked')
            self.assertEqual(s.summary()['tokens']['cc/generator']['total'],21)
            with self.assertRaises(ValueError):
                s.dispatch(self.d,[sys.executable,'-c',code,'--id','loop'],'task','abc')

    def test_interrupted(self):
        with self.session() as s:
            s.begin('review')
        with self.session('gpt') as s:
            self.assertEqual(s.summary()['last']['status'],'interrupted')
            self.assertEqual(s.summary()['last']['mode'],'cc')

    def test_partial_line(self):
        e=h.Events()
        e.directory=self.d
        path=self.d/'events.jsonl'
        path.write_bytes(b'{"type":')
        e.consume()
        self.assertEqual(e.pos,0)
        path.write_bytes(b'{"type":"assistant"}\n')
        e.consume()
        self.assertEqual(e.pos,path.stat().st_size)

    def test_local_cli(self):
        import io
        data=dict(directory=str(self.d),phase='development',fingerprint='abc',status='pending')
        with mock.patch('compat.require_generic') as guard, mock.patch.object(
                subprocess,'check_output',side_effect=lambda *a,**kw: json.dumps(data)), mock.patch(
                'sys.stdout',new_callable=io.StringIO) as out:
            with mock.patch('sys.argv',['hybrid','save','x','--mode','cc']), mock.patch('sys.stdin',io.StringIO('test')):
                h.main()
            self.assertEqual(json.loads(out.getvalue())['transfer']['source'],'cc')
            data['phase']='qa'
            with mock.patch('sys.argv',['hybrid','resume']):
                h.main()
            self.assertTrue(json.loads(out.getvalue().splitlines()[-1])['transfer']['stale'])
            self.assertEqual(guard.call_count,2)

    def test_terminate_own_group(self):
        p=mock.Mock(pid=9876)
        with mock.patch.object(os,'killpg') as kill:
            p.wait.side_effect=[subprocess.TimeoutExpired('tool',4),-9]
            h.terminate(p)
            self.assertEqual(kill.call_args_list,[mock.call(9876,h.signal.SIGTERM),mock.call(9876,h.signal.SIGKILL)])
            kill.side_effect=ProcessLookupError
            p.wait.side_effect=None
            h.terminate(p)

    def test_no_events_and_completed_task(self):
        e=h.Events()
        e.consume()
        e.directory=self.d
        e.consume()
        self.assertIsNone(e.metrics)
        p=self.d/'.verify/tasks/done'
        p.mkdir(parents=True)
        (p/'state.json').write_text(json.dumps(dict(id='done',state='QA_PASSED')))
        with self.assertRaises(ValueError):h.latest(self.d)

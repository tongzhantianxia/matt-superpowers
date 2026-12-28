"""Manual handoff, isolated review and bounded patch jobs. No automatic routing."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time

API_VERSION = 26
ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}')
SECRET = re.compile(r'-----BEGIN [\w ]*PRIVATE KEY-----|(?:sk-|ghp_|github_pat_)[\w-]{16,}|(?:api[_-]?key|password|access[_-]?token|secret)\s*[:=]\s*["\x27][^"\x27]{6,}',re.I)


def check(condition, message):
    if not condition:
        raise ValueError(message)


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def local(path):
    path = Path(path).absolute()
    check(path.resolve() == path and not path.is_symlink(), '拒绝链接或非规范路径')
    return path


def read(path, default=None):
    p = local(path)
    if not p.exists() and default is not None:
        return default
    check(p.is_file() and p.stat().st_size <= 2**20, '本地记录丢失或过大')
    return json.loads(p.read_text(encoding='utf-8'))


def store(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write(json.dumps(value, ensure_ascii=False).encode())
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, path)


def latest(root):
    """Select only when exactly one dedicated task is unfinished."""
    ids = []
    for path in local(root/'.verify/tasks').glob('*/state.json'):
        state = read(path)
        name = path.parent.name
        check(ID.fullmatch(name) and state['id'] == name, '任务目录与编号不符')
        if state['state'] != 'QA_PASSED':
            ids.append(name)
    check(len(ids) == 1, '请明确任务 ID，未完成任务 ' + ', '.join(sorted(ids)[:20]))
    return ids[0]


def snapshot(folder):
    state = read(local(folder)/'session.json', {})
    return {k:state[k] for k in ('mode','last','pending','tokens','calls','unmetered') if k in state}


def usage(mode, data):
    if not data or not {'input_tokens','output_tokens'} <= data.keys():
        return None
    def number(k):
        n = data.get(k,0)
        check(type(n) is int and n >= 0, '用量记录无效')
        return n
    output = number('output_tokens')
    if mode == 'gpt':
        cached = number('cached_input_tokens')
        fresh = number('input_tokens') - cached
    else:
        cached = number('cache_read_input_tokens')
        fresh = number('input_tokens') + number('cache_creation_input_tokens')
    check(fresh >= 0, '缓存计数异常')
    return dict(total=fresh+cached+output, uncached=fresh, cached=cached, output=output)


def validate(value, schema):
    kind = schema['type']
    if kind == 'object':
        props = schema['properties']
        check(isinstance(value,dict) and set(schema['required']) <= set(value) <= set(props), '字段不符合预期')
        for k,v in value.items():
            validate(v, props[k])
    elif kind == 'array':
        check(isinstance(value,list), '期望数组')
        for v in value:
            validate(v, schema['items'])
    else:
        check(kind=='string' and isinstance(value,str) and value.strip() and
              ('enum' not in schema or value in schema['enum']), '无效文本或枚举值')


def terminate(proc):
    # Only the process group created below belongs to this job.
    try:
        os.killpg(proc.pid,signal.SIGTERM)
        proc.wait(timeout=4)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid,signal.SIGKILL)
        proc.wait()
    except ProcessLookupError:
        proc.wait()


def invoke(mode, factory, prompt, schema, cwd):
    """One isolated inference. Never retry via another provider."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        spec = json.dumps(schema, ensure_ascii=False, separators=(',',':'))
        if mode=='gpt':
            (base/'schema.json').write_text(spec)
            cmd = ['codex','exec','--json','--sandbox','read-only','--ephemeral',
                   '--no-subagents','--no-read-memories','--web-search','disabled',
                   '--skip-git-repo-check','--output-schema',str(base/'schema.json'),
                   '-o',str(base/'result.json'),'-']
            env = None
        else:
            cmd,env,model = factory()
            check(mode=='cc' and '--tools' in cmd and cmd[cmd.index('--tools')+1]=='' and
                  isinstance(model,str) and model.strip(), '需要无工具的独立 CC 会话')
            cwd = base
            prompt += '\n你没有工具，只依据材料审查。不得声称已亲自执行。只输出符合下列 schema 的 JSON，不带代码围栏。\n'+spec
        with subprocess.Popen(cmd,cwd=cwd,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL,start_new_session=True) as proc:
            try:
                raw,_=proc.communicate(prompt.encode(),timeout=900)
            finally:
                if proc.poll() is None:
                    terminate(proc)
        check(proc.returncode==0, '当前入口调用失败，保留检查点，请在原入口重试或手动交接')
        events = [json.loads(line) for line in raw.splitlines() if line.strip()]
        if mode=='gpt':
            turns=[e for e in events if e.get('type')=='turn.completed']
            check(len(turns)==1 and not any(e.get('type')=='turn.failed' for e in events),'GPT 未完成验收')
            return (base/'result.json').read_text(),usage(mode,turns[0].get('usage'))
        result=events[-1] if events else {}
        check(result.get('type')=='result' and result.get('subtype')=='success' and
              not result.get('is_error') and not result.get('permission_denials') and
              [m.removesuffix('[1m]') for m in result.get('modelUsage',{})]==[model.removesuffix('[1m]')],
              'CC 未完成或模型不一致')
        return result['result'],usage(mode,result.get('usage'))


class Progress:
    """Ignore token streaming and repeated lookups as progress signals."""
    def __init__(self, start):
        self.start=self.changed=start
        self.seen={}
        self.repeats=0

    def tool(self, name, args, now):
        key=digest([name,args])
        self.seen[key]=self.seen.get(key,0)+1
        if name in ('Edit','Write') and self.seen[key]==1:
            self.seen={key:1}
            self.repeats=0
        if self.seen[key]==1:
            self.changed=now
        self.repeats=max(self.repeats,self.seen[key])

    def stop(self, now):
        if now-self.start>=1800:
            return 'timeout'
        if now-self.changed>=480:
            return 'idle'
        if self.repeats>=5:
            return 'repeat'
        return None


class Events:
    """Incrementally parse completed JSONL lines, without retaining tool bodies."""
    def __init__(self):
        self.pos=0
        self.metrics=None
        self.directory=None
        self.progress=Progress(time.monotonic())

    def consume(self):
        if not self.directory:
            return
        path=local(self.directory/'events.jsonl')
        if not path.is_file():
            return
        with path.open('rb') as f:
            f.seek(self.pos)
            for row in f:
                if not row.endswith(b'\n'):
                    break
                self.pos+=len(row)
                e=json.loads(row)
                if e.get('type')=='result':
                    self.metrics=usage('cc',e.get('usage'))
                if e.get('type')=='assistant':
                    for item in e.get('message',{}).get('content',[]):
                        if isinstance(item,dict) and item.get('type')=='tool_use':
                            self.progress.tool(item.get('name'),item.get('input'),time.monotonic())


def generate(root, argv, brief, save):
    """Supervise the project's patch-only CLI. Its own preflight stays authoritative."""
    events=Events()
    with tempfile.TemporaryFile() as log, subprocess.Popen(argv,cwd=root,stdin=subprocess.PIPE,
             stdout=log,stderr=subprocess.STDOUT,start_new_session=True) as proc:
        try:
            proc.stdin.write(brief.encode())
            proc.stdin.close()
            while True:
                try:
                    rc=proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    rc=None
                if events.directory is None:
                    head=os.pread(log.fileno(),32768,0).decode(errors='replace')
                    match=re.search(r'^本地证据 (/.+)$',head,re.M)
                    if match:
                        events.directory=local(match[1])
                        save(str(events.directory))
                events.consume()
                if rc is not None:
                    break
                reason=events.progress.stop(time.monotonic())
                if reason:
                    raise ValueError('派单停滞 '+reason+'，保留本地证据，需重新定位后换单')
        finally:
            if proc.poll() is None:
                terminate(proc)
        check(not rc and events.directory, '派单未完成，请在本地检查首错')
        patch=local(events.directory/'changes.patch')
        record=read(events.directory/'attempt.json')
        check(record.get('outcome')=='patch' and patch.is_file() and
              hashlib.sha256(patch.read_bytes()).hexdigest()==record.get('patch_sha256'),
              '缺少已预检的完整补丁')
        return patch,events.metrics


class Session:
    """Local project hook. The caller supplies its existing, authorized CC configuration."""
    def __init__(self,folder,identity,mode,cc_factory):
        check(mode in ('cc','gpt'), '必须手动选择入口')
        self.folder=local(folder)
        self.key=digest(identity)
        self.mode=mode
        self.factory=cc_factory
        self.path=self.folder/'session.json'

    def __enter__(self):
        self.folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        fd=os.open(self.folder/'session.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.state=read(self.path,dict(identity=self.key,calls=0,tokens={},jobs={},unmetered=0))
            check(self.state.get('identity')==self.key, '任务、工作树或契约不符')
            if self.state.get('pending'):
                self.state['last']=dict(self.state.pop('pending'),status='interrupted')
            self.state['mode']=self.mode
            store(self.path,self.state)
        except BaseException:
            os.close(fd)
            raise
        self.fd=fd
        return self

    def __exit__(self,*exc):
        os.close(self.fd)

    def summary(self):
        return snapshot(self.folder)

    def begin(self,role,**extra):
        self.state['pending']=dict(role=role,mode=self.mode,started=int(time.time()),**extra)
        store(self.path,self.state)

    def finish(self,status,metrics):
        item=self.state.pop('pending')
        item.update(status=status,seconds=int(time.time())-item['started'],usage=metrics)
        self.state['last']=item
        self.state['calls']+=1
        if metrics is None:
            self.state['unmetered']+=1
        else:
            key=('cc' if item['role']=='generator' else self.mode)+'/'+item['role']
            counts=self.state['tokens'].setdefault(key,{})
            for k,n in metrics.items():
                counts[k]=counts.get(k,0)+n
        store(self.path,self.state)
        with os.fdopen(os.open(self.folder/'usage.jsonl',
                               os.O_CREAT|os.O_APPEND|os.O_WRONLY|os.O_NOFOLLOW,0o600),'a') as f:
            print(json.dumps(item,ensure_ascii=False),file=f)

    def ask(self,role,prompt,schema,cwd):
        check(role in ('counterexamples','review'), '仅允许独立验收')
        self.begin(role)
        metrics=None
        try:
            check(0<len(prompt)<=160000 and not SECRET.search(prompt),'请拆分任务或移除敏感字段')
            raw,metrics=invoke(self.mode,self.factory,prompt,schema,cwd)
            value=json.loads(raw)
            validate(value,schema)
        except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError,RuntimeError) as exc:
            self.finish('blocked',metrics)
            reason=str(exc) if type(exc) is ValueError else type(exc).__name__
            return None,reason
        self.finish('received',metrics)
        return value,''

    def dispatch(self,root,argv,brief,fp):
        check(argv.count('--id')==1 and argv[-1]!='--id','缺少唯一派单号')
        ticket=argv[argv.index('--id')+1]
        check(ID.fullmatch(ticket) and 0<len(brief)<=6000 and brief.strip() and not SECRET.search(brief),
              '派单号或任务单无效，检查长度及敏感内容')
        args=[str(a) for a in argv]
        signature=digest([str(root),args,brief,fp])
        jobs=self.state['jobs']
        if ticket in jobs:
            old=jobs[ticket]
            check(old['key']==signature and 'patch' in old,'单号已使用，请核对上次证据后换新单号')
            patch=local(old['patch'])
            check(patch.is_file() and digest(patch.read_text())==old['hash'], '补丁已丢失或变化')
            return dict(ok=True,reused=True,patch=str(patch),state='REVIEW_REQUIRED')
        jobs[ticket]=dict(key=signature)
        self.begin('generator',ticket=ticket)
        def save(directory):
            self.state['pending']['evidence']=directory
            store(self.path,self.state)
        try:
            patch,metrics=generate(root,args,brief,save)
            jobs[ticket].update(patch=str(patch),hash=digest(patch.read_text()))
            self.state['pending']['patch']=str(patch)
        except (OSError,ValueError,KeyError,subprocess.SubprocessError) as exc:
            self.finish('blocked',None)
            raise ValueError('派单停止，核对证据。'+(str(exc) if type(exc) is ValueError else type(exc).__name__)) from exc
        self.finish('review_required',metrics)
        return dict(ok=True,reused=False,patch=str(patch),state='REVIEW_REQUIRED')


def handoff(root, args):
    """Generic projects only. Local state, never starts either model."""
    from compat import require_generic
    require_generic(root)
    cmd=[sys.executable,'-B',str(Path(__file__).with_name('task.py')),'resume']
    if args.id:
        cmd.append(args.id)
    data=json.loads(subprocess.check_output(cmd,cwd=root))
    folder=local(data['directory'])
    path=folder/'transfer.json'
    if args.action=='save':
        note=sys.stdin.read(1001).strip()
        check(0<len(note)<=1000 and not SECRET.search(note),'交接说明须脱敏并限制在 1000 字符')
        store(path,dict(source=args.mode, note=note, candidate=data['fingerprint'],phase=data['phase']))
    transfer=read(path,{})
    if transfer and (transfer['candidate']!=data['fingerprint'] or transfer['phase']!=data['phase']):
        transfer={'stale':True}
    return dict(id=folder.name,phase=data['phase'],status=data['status'],next=data.get('next_checks',[]),
                candidate=data['fingerprint'],transfer=transfer)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='action',required=True)
    sub.add_parser('resume').add_argument('id',nargs='?')
    save=sub.add_parser('save')
    save.add_argument('id')
    save.add_argument('--mode',required=True,choices=('gpt','cc'))
    print(json.dumps(handoff(Path.cwd().resolve(),parser.parse_args()),ensure_ascii=False))


if __name__=='__main__':
    os.umask(0o077)
    try:
        main()
    except (OSError,ValueError,KeyError,subprocess.SubprocessError) as error:
        sys.exit(str(error))

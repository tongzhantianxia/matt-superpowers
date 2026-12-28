"""Local, worktree-scoped acceptance records. A plan contains no executable commands."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import platform
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import time

from baseline import digest, git, snapshot
from compat import CONFIG, require_generic


def require(ok, message):
    if not ok:
        raise ValueError(message)


def key(name):
    require(isinstance(name, str) and re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}', name), '无效编号')
    return name


def words(value):
    require(isinstance(value, str) and value.strip(), '缺少必要描述')
    return value


def file(root, name):
    p = root / words(name)
    require(not Path(name).is_absolute() and '..' not in Path(name).parts and
            p.resolve() == p and root in p.parents and '.git' not in p.parts, '文件超出范围或为链接')
    return p


def load(p):
    require(p.resolve() == p and p.is_file() and p.stat().st_size <= 2**20, '需要有效的小型 JSON 文件')
    return json.loads(p.read_text(encoding='utf8'))


def write(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(value.encode('utf8'))
    os.replace(stream.name, path)


def validate(root, plan):
    key(plan['id'])
    for name in ('goal', 'design', 'operations'):
        words(plan[name])
    require(plan['delta'] and plan['requirements'] and plan['cases'], '缺变更、需求或用例')
    for kind, items in plan['delta'].items():
        require(kind in ('add','change','remove','keep') and isinstance(items,list) and items, '无效增量')
        for item in items:
            words(item)
    coverage = {}
    for row in plan['requirements']:
        ident = key(row['id'])
        require(ident not in coverage and row['risk'] in ('normal','core','high'), '重复需求或未知风险')
        words(row['expect'])
        require(isinstance(row['implementation'],list) and row['implementation'], '缺实现范围')
        for path in row['implementation']:
            file(root,path)
        coverage[ident] = set()
    seen = set()
    for case in plan['cases']:
        ident = key(case['id'])
        require(ident not in seen and case['requirement'] in coverage, '重复或游离用例')
        require(type(case.get('critical',False)) is bool,'关键场景标识必须为布尔值')
        seen.add(ident)
        key(case['check'])
        file(root, case['test'])
        words(case['steps'])
        words(case['expected'])
        require(case['kind'] in ('positive','negative','recovery','browser','visual','performance'),
                '未知测试类型')
        coverage[case['requirement']].add(case['kind'])
    for row in plan['requirements']:
        need = {'positive'}
        if row['risk'] in ('core','high'):
            need.update(('negative','recovery'))
        if row.get('ui'):
            need.update(('browser','visual'))
            file(root,plan['prototype'])
        missing = need - coverage[row['id']]
        require(not missing, '缺用例 '+row['id']+' '+str(sorted(missing)))


def candidate(root, plan):
    tree = snapshot(root)
    paths = {c['test'] for c in plan['cases']}
    for r in plan['requirements']:
        paths.update(r['implementation'])
    if plan.get('prototype'):
        paths.add(plan['prototype'])
    missing = []
    inputs = {}
    for name in sorted(paths):
        p = file(root, name)
        if not p.is_file() or not p.stat().st_size:
            missing.append(name)
        else:
            inputs[name] = digest(p.read_bytes())
    env = words(os.environ.get('MS_QA_ENV','local'))
    data = [tree, inputs, plan, digest(Path(__file__).read_bytes()), env, platform.system(), platform.machine(), sys.version]
    return dict(head=tree['head'], environment=env, missing=missing,
                fingerprint=digest(json.dumps(data, sort_keys=True).encode()))


def artifacts(directory):
    require(directory.resolve()==directory and directory.is_dir(),'证据目录无效')
    result = {}
    for path in sorted(directory.rglob('*')):
        require(not path.is_symlink(), '证据禁止链接')
        if path.is_dir():
            continue
        require(path.is_file() and path.stat().st_nlink==1,'证据必须为普通文件')
        result[str(path.relative_to(directory))] = digest(path.read_bytes())
    return result


def verify_support(plan, run, results):
    """A passing label alone cannot substantiate a browser or load check."""
    for c in plan['cases']:
        ident=c['id']
        if results.get(ident)!='pass':
            continue
        try:
            if c['kind'] in ('browser','visual') or c.get('browser'):
                info=load(run/'browser.json')[ident]
                words(info['browser'])
                require(info['steps'] and info['screenshots'] and not info['errors'], '页面证据不完整')
                require((run/(ident+'.zip')).read_bytes().startswith(b'PK'), '缺 Trace')
                for name in info['screenshots']:
                    require(file(run,name).read_bytes().startswith(b'\x89PNG\r\n\x1a\n'), '缺截图')
            if c['kind']=='performance':
                values=load(run/'performance.json')[ident]
                for field in ('planned','completed','workers','errors'):
                    require(type(values[field]) is int and values[field]>=0, '计数无效')
                for declared in ('planned','workers'):
                    require(declared not in c or c[declared]==values[declared], '实际负载不等于计划')
                require(values['planned']==values['completed']>0 and values['workers']>0 and
                        values['errors']==0, '样本不足或有错误')
                for field in ('seconds','rps','p50_ms','p95_ms','p99_ms'):
                    require(type(values[field]) in (int,float) and 0<=values[field]<float('inf'), '指标异常')
                require(values['seconds']>0 and values['rps']>0 and
                        values['p50_ms']<=values['p95_ms']<=values['p99_ms'], '分位数或速率异常')
        except (ValueError,KeyError,TypeError,AttributeError,OSError):
            results[ident]='blocked'


def execute(root, folder, plan, state, check, command, before):
    ids = [c['id'] for c in plan['cases'] if c['check']==key(check)]
    require(ids and command, '检查未登记或命令为空')
    run = folder / ('run-'+secrets.token_hex(8))
    run.mkdir(mode=0o700)
    env = dict(os.environ, MS_QA_RESULT=str(run/'result.json'), MS_QA_DIR=str(run))
    timeout = int(env.get('MS_QA_TIMEOUT','900'))
    require(0 < timeout <= 86400,'超时时长超出范围')
    record = dict(delivery=state['delivery']['id'], check=check, run=run.name, start=int(time.time()), candidate=before['fingerprint'],
                  command=digest(json.dumps(command).encode()), results=dict.fromkeys(ids,'blocked'))
    state['history'].append(record)
    save(folder, state)  # crash or interruption never leaves the previous success active
    start = time.monotonic()
    proc = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=sys.stderr,
                            start_new_session=True)
    try:
        rc = proc.wait(timeout=timeout)
    except BaseException as exc:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
        if not isinstance(exc, subprocess.TimeoutExpired):
            raise
        rc = 124
    record.update(exit=rc, seconds=round(time.monotonic()-start,3), files=artifacts(run))
    if rc != 124 and (run/'result.json').exists():
        result = load(run/'result.json')
        require(set(result)==set(ids) and all(v in ('pass','fail','blocked','skip')
                for v in result.values()), '用例结果不完整或无效')
        if rc==0 or any(value!='pass' for value in result.values()):
            record['results']=result
        elif rc!=124:
            record['results']=dict.fromkeys(ids,'fail')
    verify_support(plan,run,record['results'])
    if candidate(root,plan)!=before:
        record['results']=dict.fromkeys(ids,'stale')
    save(folder,state)
    return rc==0 and all(v=='pass' for v in record['results'].values())


def save(folder,state):
    write(folder/'state.json',json.dumps(state,ensure_ascii=False,indent=2))


def report(folder, plan, state, current):
    history=state['history']
    delivery=state.get('delivery')
    latest={h['check']:h for h in history}
    results={}
    issues=[]
    for check,h in latest.items():
        try:
            valid=(bool(delivery) and h.get('delivery')==delivery['id'] and h['candidate']==current['fingerprint'] and
                   h.get('files',{})==artifacts(folder/h['run']))
        except (OSError,ValueError):
            valid=False
        if valid:
            verify_support(plan,folder/h['run'],h['results'])
        for ident,status in h['results'].items():
            results[ident]=status if valid else 'stale'
    for c in plan['cases']:
        results.setdefault(c['id'],'pending')
    pending=sorted({c['check'] for c in plan['cases'] if results[c['id']]!='pass'})
    status='pass' if not pending and not current['missing'] else 'pending'
    if 'fail' in results.values():
        status='fail'
    header=f"# {plan['id']} · {plan['goal']}\n\n"
    prd=[f"- {kind} · {text}" for kind,items in plan['delta'].items() for text in items]
    req=[f"- {r['id']} [{r['risk']}] {r['expect']}" for r in plan['requirements']]
    impl=[f"- {r['id']} → {', '.join(r['implementation'])}" for r in plan['requirements']]
    if plan.get('prototype'):
        prd.append('- [打开原型]('+file(Path.cwd(),plan['prototype']).as_uri()+')')
    write(folder/'PRD.md',header+'\n'.join(prd+req)+'\n\n原型 '+plan.get('prototype','不涉及页面')+'\n')
    write(folder/'design.md',header+plan['design']+'\n\n'+'\n'.join(impl)+'\n')
    if not delivery:
        write(folder/'handoff.md',header+'开发阶段 · 仅开发自测，等待交付。旧报告仅作历史记录。\n')
        if (folder/'quality.md').is_file():
            write(folder/'quality.md',header+'旧候选已失效，待开发重新提测。历史执行记录保存在 state.json。\n')
        return dict(phase='development',status='pending',directory=str(folder),cases=results,
                    next_checks=[],attempts=len(history),**current)
    write(folder/'development.md',header+'开发自测（不计独立 QA）\n\n'+
          '\n'.join(f'- {k} = {v}' for k,v in delivery['developer'].items())+'\n')
    write(folder/'operations.md',header+plan['operations']+'\n')
    cases=[]
    matrix=[]
    perf=[]
    for c in plan['cases']:
        ident=c['id']
        h=latest.get(c['check'],{})
        line=f"- {c['requirement']} / {ident} · {c['kind']} · {c['check']} · {c['test']}"
        cases.append(line+f"\n  - 操作 {c['steps']}\n  - 预期 {c['expected']}")
        entry=line+f" → {results[ident]} · {h.get('run','无证据')}"
        if h:
            entry+=f" · [逐项结果]({h['run']}/result.json)" if 'result.json' in h.get('files',{}) else ''
            entry+=''.join(f" · [{name}]({h['run']}/{name})" for name in h.get('files',{})
                           if name.startswith(ident+'-') and name.endswith('.png') or name==ident+'.zip')
        matrix.append(entry)
        if c['kind']=='performance':
            perf.append(entry)
            if results[ident]=='pass':
                values=load(folder/h['run']/'performance.json')[ident]
                perf.extend(f'  - {k} = {v}' for k,v in values.items())
    for h in history:
        issues.append(f"- {h['run']} · {h['check']} · exit={h.get('exit','中断')} · {h['results']}")
    write(folder/'cases.md',header+'\n'.join(cases)+'\n')
    write(folder/'performance.md',header+'仅对本次测量条件负责。未验证真实容量、长期稳定性或生产 SLA。\n\n'+('\n'.join(perf) or '未执行，不能据此推断容量。')+'\n')
    defects=[]
    for h in history:
        for ident,outcome in h['results'].items():
            if outcome!='fail':
                continue
            case=next(c for c in plan['cases'] if c['id']==ident)
            defects.append(f"- {ident} · {case['steps']} → 预期 {case['expected']} · 失败证据 {h['run']} · 本次 {results[ident]}")
    write(folder/'defects.md',header+('\n'.join(defects) or '尚无已记录失败。不能据此推断无缺陷。')+'\n')
    summary=dict(phase='qa',status=status, directory=str(folder), cases=results, next_checks=pending,
                 attempts=len(history), **current)
    write(folder/'handoff.md',header+'当前版本 '+current['head']+'\n\n下一步 '+
          (', '.join(pending) or ('核对缺失文件' if current['missing'] else '核对项目完整门禁及发布授权'))+
          '\n\n[验收矩阵](quality.md) · [缺陷复测](defects.md) · [运维](operations.md)\n')
    write(folder/'quality.md',header+f"登记范围 {status} · {current['environment']} · {current['head']}\n"
          +current['fingerprint']+'\n\n'+'\n'.join(matrix)+'\n\n缺失文件 '+str(current['missing'])
          +'\n\n## 执行与复测历史\n\n'+'\n'.join(issues)+'\n')
    return summary


def needs_delta(root,plan,base):
    if set(plan['delta'])-{'keep'}:
        return True
    # Guard keep-only plans against tracked, staged, committed and new implementation changes.
    paths={str(Path(p)) for r in plan['requirements'] for p in r['implementation']}
    tracked=set(os.fsdecode(git(root,'ls-files','-z')).split('\0'))
    changed=set(os.fsdecode(git(root,'diff','--no-ext-diff','--no-renames','--name-only','-z',base,'--')).split('\0'))
    return bool(paths-tracked or paths & changed)


def threshold(counts,metric,limit):
    require(isinstance(counts,list) and len(counts)==2,'需要覆盖计数对')
    covered,total=counts
    require(type(total) is int and type(covered) is int and 0<=covered<=total,'覆盖计数无效')
    require(total or metric=='branches','单测无可执行行')
    require(100*covered>=limit*total,f'{metric} 单测覆盖低于 {limit}%')


def developer_checks(path,plan,root,base,fingerprint):
    """Validate the project's fresh, unit-only counts before admitting a candidate."""
    data=load(path)
    require(type(data['unit']) is int and data['unit']>0,'缺少开发单测')
    require(all(type(data[k]) is int and data[k]==0 for k in ('skipped','failed')),
            '开发自测存在跳过或失败')
    require(data['selfcheck']=='pass','缺少功能自查')
    ui=any(r.get('ui') for r in plan['requirements'])
    require(type(data['playwright']) is int and data['playwright']>=int(ui),
            '触及页面的任务需要 Playwright 开发冒烟')
    require(data.get('base')==base and data.get('candidate')==fingerprint,
            '缺少当前 Git 基线或候选指纹，禁止复用旧覆盖报告')
    scope=data['scope']
    require(scope in ('full','changed'),'覆盖范围无效')
    require(scope=='changed' or not needs_delta(root,plan,base),'新增或变更必须单独报告增量覆盖率')
    protected={r['id'] for r in plan['requirements'] if r['risk'] in ('core','high')}
    limits=(95,90) if len(protected)==len(plan['requirements']) else (90,80) if scope=='changed' else (80,70)
    for metric,limit in zip(('lines','branches'),limits):
        threshold(data[metric],metric,limit)
    evidence={k:data[k] for k in ('base','candidate','scope','lines','branches','unit','playwright',
                                  'selfcheck','skipped','failed')}
    if protected and len(plan['requirements'])>1:
        groups=data.get('protected',{})
        require(isinstance(groups,dict) and set(groups)==protected,'缺核心或高风险需求单独覆盖率')
        for counts in groups.values():
            threshold(counts['lines'],'lines',95)
            threshold(counts['branches'],'branches',90)
        evidence['protected']=groups
    critical={c['id'] for c in plan['cases'] if c.get('critical')}
    scenarios=data.get('critical',{})
    require(isinstance(scenarios,dict) and set(scenarios)==critical,'关键场景与预登记用例不一致')
    for ident,item in scenarios.items():
        require(item['status']=='pass','关键场景未通过 '+ident)
        threshold(item['lines'],'lines',100)
    evidence['critical']=scenarios
    return evidence


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='action',required=True)
    sub.add_parser('init').add_argument('spec')
    sub.add_parser('resume').add_argument('id',nargs='?')
    sub.add_parser('packet',help='导出独立验收预期，仅写到标准输出').add_argument('id')
    sub.add_parser('gate').add_argument('id')
    sub.add_parser('rework').add_argument('id')
    submit=sub.add_parser('handoff')
    submit.add_argument('id')
    submit.add_argument('command',nargs=argparse.REMAINDER)
    run=sub.add_parser('run')
    run.add_argument('id')
    run.add_argument('check')
    run.add_argument('command',nargs=argparse.REMAINDER)
    args=parser.parse_args()
    root=Path.cwd().resolve()
    require_generic(root)
    require(Path(os.fsdecode(git(root,'rev-parse','--show-toplevel')).rstrip('\n')).resolve()==root,
            '请在工作树根目录运行')
    base=CONFIG/'state/qa'/digest(os.fsencode(root))
    require(base.resolve()==base and root not in base.parents,'状态目录必须独立于仓库')
    base.mkdir(mode=0o700,parents=True,exist_ok=True)
    lock_fd=os.open(base/'.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    with os.fdopen(lock_fd,'r+') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if args.action=='init':
            plan=load(file(root,args.spec))
            validate(root,plan)
            folder=base/plan['id']
            if not folder.exists():
                before=candidate(root,plan)
                folder.mkdir(mode=0o700)
                save(folder,dict(spec=args.spec,plan=plan,baseline=before,history=[]))
        else:
            ident=args.id or load(base/'active.json')['id']
            folder=base/key(ident)
        state=load(folder/'state.json')
        plan=state['plan']
        validate(root,plan)
        require(load(file(root,state['spec']))==plan and
                (args.action!='init' or args.spec==state['spec']), '规格已变化，需新任务编号')
        current=candidate(root,plan)
        ok=True
        delivery=state.get('delivery')
        if args.action=='rework' or (delivery and delivery['fingerprint']!=current['fingerprint']):
            state.pop('delivery',None)
            save(folder,state)
        if args.action=='packet':
            require(state.get('delivery') and not current['missing'],'需先交付完整且有效的候选')
            packet=dict(role='Evaluator',id=plan['id'],goal=plan['goal'],delta=plan['delta'],
                        fingerprint=current['fingerprint'],head=current['head'],
                        environment=current['environment'],delivery=state['delivery']['id'],
                        requirements=[{k:r[k] for k in ('id','expect','risk','ui') if k in r}
                                      for r in plan['requirements']],
                        cases=[{k:c[k] for k in ('id','requirement','kind','steps','expected','critical') if k in c}
                               for c in plan['cases']])
            print(json.dumps(packet,ensure_ascii=False))
            return 0
        if args.action=='handoff':
            require(not current['missing'] and args.command,'交付需要完整实现、测试文件和开发自测命令')
            state.pop('delivery',None)
            save(folder,state)
            evidence=None
            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                result=Path(tmp)/'dev.json'
                head=state['baseline']['head']
                env=dict(os.environ,MS_DEV_RESULT=str(result),MS_BASE_HEAD=head,
                         MS_CANDIDATE=current['fingerprint'])
                rc=subprocess.run(args.command,env=env,stdin=subprocess.DEVNULL,stdout=sys.stderr).returncode
                if rc==0:
                    try:
                        evidence=developer_checks(result,plan,root,head,current['fingerprint'])
                    except (ValueError,TypeError,KeyError,OSError) as exc:
                        print('开发证据未通过',str(exc) if type(exc) is ValueError else type(exc).__name__,
                              file=sys.stderr)
            after=candidate(root,plan)
            ok=rc==0 and evidence is not None and after==current and load(file(root,state['spec']))==plan
            receipt=dict(id=secrets.token_hex(12),fingerprint=current['fingerprint'],
                         command=digest(json.dumps(args.command).encode()),exit=rc,
                         submitted=ok,developer=evidence,time=int(time.time()))
            state.setdefault('deliveries',[]).append(receipt)
            if ok:
                state['delivery']=receipt
            save(folder,state)
            current=after
        if args.action=='run':
            require(state.get('delivery'),'开发阶段禁止独立 QA，请完成开发自测并交付当前候选')
            ok=execute(root,folder,plan,state,args.check,args.command,current)
            current=candidate(root,plan)
            if state['delivery']['fingerprint']!=current['fingerprint']:
                state.pop('delivery')
                save(folder,state)
                ok=False
            require(load(file(root,state['spec']))==plan, '运行期间规格变化')
        summary=report(folder,plan,state,current)
        write(base/'active.json',json.dumps(dict(id=folder.name)))
        print(json.dumps(summary,ensure_ascii=False))
        return int(not ok or (args.action=='gate' and summary['status']!='pass'))


if __name__=='__main__':
    os.umask(0o077)
    try:
        sys.exit(main())
    except (ValueError,KeyError,TypeError,AttributeError,OSError,subprocess.SubprocessError) as exc:
        print('QA 未完成',str(exc) if type(exc) is ValueError else type(exc).__name__,file=sys.stderr)
        sys.exit(2)

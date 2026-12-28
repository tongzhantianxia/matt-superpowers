"""Read-only task boundaries for ordinary Git worktrees. No staging or hooks."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import time
import tempfile
from dispatch import require_generic

STORE = Path(tempfile.gettempdir()).resolve() / ("matt-baselines-" + str(os.getuid()))

def git(root, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.check_output(["git", "--no-optional-locks", "-C", str(root), *args],
                                   env=env, timeout=60, stderr=subprocess.PIPE)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def fingerprint(root, name):
    p = root / name
    if p.parent.resolve() != p.parent:
        raise ValueError("路径父目录为链接，请人工核对。")
    try:
        m = p.lstat()
    except FileNotFoundError:
        return "absent"
    if stat.S_ISLNK(m.st_mode):
        return "link-" + digest(os.fsencode(os.readlink(p)))
    if not stat.S_ISREG(m.st_mode):
        return "special"
    h = hashlib.sha256()
    with p.open("rb") as f:
        for block in iter(lambda: f.read(131072), b""):
            h.update(block)
    return str(m.st_mode) + ":" + h.hexdigest()

def snapshot(root):
    status = git(root, "status", "--porcelain=v1", "-z", "--no-renames", "-uall")
    dirty = {}
    for row in status.split(b"\0"):
        if row:
            path = os.fsdecode(row[3:])
            dirty[path] = [row[:2].decode(), fingerprint(root, path)]
    return dict(root=str(root), head=git(root, "rev-parse", "HEAD").decode().strip(),
                index=digest(git(root, "ls-files", "-s", "-z")), dirty=dirty)

def compare(old, new, scope, staged=False):
    if old["root"] != new["root"]:
        raise ValueError("基线不属于当前工作树。")
    a, b = old["dirty"], new["dirty"]
    changed = {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}
    indexed = {k for k in b if b[k][0][0] not in " ?"}
    touched = sorted(scope & a.keys())
    risks = []
    if not scope:
        risks.append("未指定范围，仅展示差异")
    if old["head"] != new["head"]:
        risks.append("HEAD 已变化，请重新核对基线")
    if touched:
        risks.append("范围内有原有改动，须分块核对")
    if (changed | indexed) - scope:
        risks.append("有范围外变化或暂存内容，保持隔离")
    if any(b[k][1] == "special" or "U" in b[k][0] for k in scope & b.keys()):
        risks.append("存在特殊文件或未解决冲突")
    if staged:
        if not indexed or indexed != scope or any(b[k][0][1] != " " for k in indexed):
            risks.append("暂存集合与预期不一致或仍有未暂存差异")
    elif old["index"] != new["index"]:
        risks.append("暂存区已变化，需核对差异")
    return dict(changed=sorted(changed), overlap=touched, staged=sorted(indexed),
                outside=sorted((changed | indexed) - scope), review=risks)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("start")
    check = sub.add_parser("check")
    check.add_argument("id")
    check.add_argument("--file", action="append", default=[])
    check.add_argument("--staged", action="store_true")
    args = parser.parse_args()
    cwd = Path.cwd().resolve()
    require_generic(cwd)
    root = Path(os.fsdecode(git(cwd, "rev-parse", "--show-toplevel")).rstrip("\n")).resolve()
    require_generic(root)
    if STORE.resolve() != STORE or root == STORE or root in STORE.parents:
        raise ValueError("基线目录必须独立于项目且不能经由链接。")
    if args.cmd == "start":
        STORE.mkdir(mode=0o700, exist_ok=True)
    meta = STORE.lstat()
    if not stat.S_ISDIR(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
        raise ValueError("基线目录权限不安全。")
    current = snapshot(root)
    if args.cmd == "start":
        ident = secrets.token_hex(12)
        with (STORE / (ident + ".json")).open("x") as f:
            json.dump(dict(current, created=int(time.time())), f)
        print(json.dumps(dict(id=ident, head=current["head"], prior=len(current["dirty"]))))
        return 0
    if not re.fullmatch("[a-f0-9]{24}", args.id):
        raise ValueError("无效基线编号。")
    path = STORE / (args.id + ".json")
    if path.is_symlink() or not path.is_file():
        raise ValueError("基线不可用。")
    result = compare(json.loads(path.read_text()), current, set(args.file), args.staged)
    print(json.dumps(result, ensure_ascii=False))
    return 1 if result["review"] else 0

if __name__ == "__main__":
    os.umask(0o077)
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print("不能确认 Git 范围，保留现有改动并人工核对。", str(exc) if type(exc) is ValueError else type(exc).__name__, file=sys.stderr)
        sys.exit(2)

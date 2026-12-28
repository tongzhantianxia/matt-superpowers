#!/usr/bin/env python3
"""Offline, opt-in installation. Existing local policy and credentials stay private."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

HERE = Path(__file__).resolve().parent
HOME = Path.home().resolve()
BASE = HOME / ".config/matt-superpowers"
BACKUPS = BASE / "backups"
TOOLS = ("compat.py", "dispatch.py", "baseline.py", "worktrees.py", "test_22.py", "task.py", "hybrid.py")
GUIDES = tuple("engineering/" + name + ".md" for name in
               ("agent-roles", "lifecycle", "quality-policy", "evidence-policy"))
RULES = {"codex": HOME / ".codex/AGENTS.md", "claude": HOME / ".claude/CLAUDE.md"}
BEGIN = "<!-- matt-superpowers:begin -->"
END = "<!-- matt-superpowers:end -->"


def digest(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def read(path):
    if path.resolve() != path or path.is_symlink():
        raise ValueError(f"拒绝链接路径 {path}")
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError(f"要求普通文件 {path}")
    return path.read_bytes()


def rules(old, source):
    original = (old or b"").decode("utf-8")
    block = BEGIN + "\n" + source.strip() + "\n" + END
    if BEGIN not in original and END not in original:
        return (original + ("\n\n" if original else "") + block + "\n").encode()
    if original.count(BEGIN) != 1 or original.count(END) != 1 or original.index(BEGIN) > original.index(END):
        raise ValueError("配置标记不完整或重复，请先核对。")
    return (original.split(BEGIN)[0] + block + original.split(END)[1]).encode()


def targets():
    files = {BASE / name for name in (*TOOLS, *GUIDES, "GUIDE.md", "VERSION", "local.json", "managed-root.txt")}
    return files | set(RULES.values())


def prepare(selected, upgrade=False):
    previous = {}
    if upgrade:
        version = (read(BASE / 'VERSION') or b'').decode().strip()
        previous = json.loads((HERE / 'upgrades.json').read_text()).get(version, {})
    items = {}
    for name in (*TOOLS, *GUIDES, "VERSION", "GUIDE.md"):
        parent = HERE / "tools" if name in TOOLS else HERE
        path = BASE / name
        current = read(path)
        wanted = (parent / name).read_bytes()
        if current is not None and current != wanted and digest(current) != previous.get(name):
            raise ValueError(f"保留现有不同版本 {path}，请对比后再更新。")
        items[path] = (current, wanted)
    for name, default in (("local.json", b'{"projects":[]}\n'), ("managed-root.txt", b"-\n")):
        path = BASE / name
        if read(path) is None:
            items[path] = (None, default)
    for key in selected:
        path = RULES[key]
        current = read(path)
        source = (HERE / "templates/user" / path.name).read_text(encoding="utf-8")
        items[path] = (current, rules(current, source))
    return {p: pair for p, pair in items.items() if pair[0] != pair[1]}


def restore(version):
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9]{6}", version):
        raise ValueError("无效备份编号。")
    folder = BACKUPS / version
    manifest = json.loads(read(folder / "manifest.json") or b"[]")
    if not manifest:
        raise ValueError("找不到备份。")
    items = {}
    for i, entry in enumerate(manifest):
        path = HOME / entry["path"]
        if path not in targets() or path in items:
            raise ValueError("清单目标异常。")
        current = read(path)
        prior = None if entry["before"] is None else read(folder / str(i))
        if digest(current) != entry["after"] or digest(prior) != entry["before"]:
            raise ValueError(f"文件已变化，停止自动恢复 {path}")
        items[path] = (current, prior)
    return items


def put(path, data):
    if data is None:
        path.unlink()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o600
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write(data)
    tmp = Path(out.name)
    try:
        tmp.chmod(mode & 0o777)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def apply(items):
    folder = BACKUPS / datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    if folder.resolve() != folder:
        raise ValueError("备份目录不可为链接。")
    folder.mkdir(parents=True, mode=0o700, exist_ok=False)
    manifest = []
    for i, (path, (before, after)) in enumerate(items.items()):
        if before is not None:
            (folder / str(i)).write_bytes(before)
        manifest.append(dict(path=str(path.relative_to(HOME)), before=digest(before), after=digest(after)))
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2))
    changed = []
    try:
        for path, (before, after) in items.items():
            if read(path) != before:
                raise ValueError(f"检测到并发修改 {path}")
            put(path, after)
            changed.append(path)
    except BaseException:
        for path in reversed(changed):
            before, after = items[path]
            if read(path) == after:
                put(path, before)
        raise
    print("backup", folder.name)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true", help="确认执行，默认只预览")
    ap.add_argument("--rules", choices=("codex", "claude", "both"), help="可选的用户规则片段")
    ap.add_argument("--restore", metavar="ID", help="按备份编号恢复，默认只预览")
    ap.add_argument("--upgrade", action="store_true", help="仅允许升级摘要匹配的已发布工具")
    args = ap.parse_args()
    if args.restore and args.upgrade:
        ap.error("升级与恢复不可合用。")
    if args.restore and args.rules:
        ap.error("恢复时请勿指定 --rules。")
    choice = list(RULES) if args.rules == "both" else [args.rules] if args.rules else []
    items = restore(args.restore) if args.restore else prepare(choice, args.upgrade)
    for path, (old, new) in items.items():
        print("remove" if new is None else "add" if old is None else "update", path.relative_to(HOME))
    print("pending", len(items))
    if not args.apply:
        print("预览结束，未写入。")
    elif items:
        apply(items)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        sys.exit(f"安装或恢复已停止：{exc}")

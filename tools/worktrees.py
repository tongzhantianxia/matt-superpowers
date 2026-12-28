"""Audit the protected repository without installing files or changing Git state."""
import json
import os
from pathlib import Path
import subprocess
import sys
from compat import common, git, protected_root, require_generic


def audit():
    root = protected_root()
    if root is None:
        return {"configured": False, "worktrees": []}
    entries = []
    for part in git(root, "worktree", "list", "--porcelain", "-z").split(b"\0"):
        if not part.startswith(b"worktree "):
            continue
        path = Path(os.fsdecode(part[9:]))
        item = {"path": str(path), "available": path.is_dir()}
        entries.append(item)
        if not path.is_dir():
            continue
        if common(path) != common(root):
            raise ValueError("工作树归属异常。")
        try:
            require_generic(path)
        except ValueError as exc:
            if "禁止通用分流" not in str(exc):
                raise
            item["blocked"] = True
        else:
            raise ValueError("关联工作树未隔离。")
        item["rules"] = [n for n in ("AGENTS.md", "CLAUDE.md") if (path/n).is_file()]
    return {"configured": True, "worktrees": entries}


if __name__ == "__main__":
    try:
        print(json.dumps(audit(), ensure_ascii=False, indent=2))
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit("工作树核对失败：" + str(exc))

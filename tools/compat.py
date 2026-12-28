"""Read-only detection of dedicated projects and their linked worktrees."""
import os
from pathlib import Path
import subprocess

CONFIG = Path.home() / ".config/matt-superpowers"
MARKER = "scripts/cc_task.py"


def git(root, *args):
    return subprocess.check_output(
        ["git", "--no-optional-locks", "-C", str(root), *args],
        env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
        stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15)


def common(root):
    return Path(os.fsdecode(git(root, "rev-parse", "--path-format=absolute",
                               "--git-common-dir")).rstrip("\n")).resolve(strict=True)


def protected_root(config=CONFIG):
    marker = config / "managed-root.txt"
    if marker.is_symlink() or not marker.is_file():
        raise ValueError("缺少兼容配置，请先按 README 安装。")
    raw = marker.read_text(encoding="utf-8").strip()
    if raw == "-":
        return None
    if not Path(raw).is_absolute() or "\n" in raw:
        raise ValueError("保护路径须为单个 Git 仓库的绝对路径。")
    path = Path(raw).resolve(strict=True)
    actual = os.fsdecode(git(path, "rev-parse", "--show-toplevel")).rstrip("\n")
    if Path(actual).resolve() != path:
        raise ValueError("保护路径必须是工作树根目录。")
    return path


def require_generic(root, config=CONFIG):
    """Check protection before reading any grants, keys or project material."""
    root = Path(root).resolve(strict=True)
    for directory in (root, *root.parents):
        if os.path.lexists(directory / MARKER) or os.path.lexists(directory / ".project-managed"):
            raise ValueError("项目有专用流程，禁止通用分流。")
    locked = protected_root(config)
    if locked is None:
        return
    if root == locked or locked in root.parents:
        raise ValueError("登记仓库禁止通用分流。")
    identity = common(locked)
    for directory in (root, *root.parents):
        if os.path.lexists(directory / ".git") and common(directory) == identity:
            raise ValueError("登记仓库的关联工作树禁止通用分流。")

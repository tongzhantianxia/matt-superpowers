"""Exercise the public installer in a disposable home directory."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class InstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.base = self.home / ".config/matt-superpowers"
        self.user = self.home / ".codex/AGENTS.md"
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("GIT_", "DEEPSEEK_", "ANTHROPIC_", "PYTHON"))}
        self.env.update(HOME=str(self.home), GIT_CONFIG_GLOBAL=os.devnull)

    def cli(self, script, *args, ok=True, cwd=None, text=""):
        p = subprocess.run([sys.executable, "-B", str(script), *args], cwd=cwd or self.home,
                           env=self.env, input=text, text=True, capture_output=True, timeout=20)
        self.assertEqual(p.returncode == 0, ok, p.stderr or p.stdout)
        return p.stdout

    def install(self, *args, **opts):
        return self.cli(ROOT / "install.py", *args, **opts)

    def test_preview_idempotence_and_recovery(self):
        self.user.parent.mkdir()
        before = "## Existing rules\n"
        self.user.write_text(before)
        self.install("--rules", "both")
        self.assertFalse(self.base.exists())
        output = self.install("--rules", "both", "--apply")
        backup = output.split("backup ")[1].strip()
        self.assertTrue(self.user.read_text().startswith(before))
        self.assertTrue((self.base/'engineering/agent-roles.md').is_file())
        self.assertIn('Evaluator', self.user.read_text())
        self.assertEqual(json.loads((self.base / "local.json").read_text()), {"projects": []})
        self.assertIn("pending 0", self.install("--rules", "both", "--apply"))
        self.install("--restore", backup)
        self.assertTrue((self.base / "dispatch.py").exists())
        self.install("--restore", backup, "--apply")
        self.assertEqual(self.user.read_text(), before)
        self.assertFalse((self.base / "dispatch.py").exists())
        self.assertFalse((self.home / ".claude/CLAUDE.md").exists())

    def test_upgrade_retains_private_files_and_rejects_drift(self):
        self.install("--apply")
        grants=self.base/"local.json"
        grants.write_text('{"projects": []}')
        self.assertIn('pending 0', self.install('--upgrade','--apply'))
        self.assertTrue((self.base/'task.py').is_file())
        tool=self.base/'dispatch.py'
        tool.write_text('# edited')
        self.install('--upgrade','--apply',ok=False)
        self.assertEqual(tool.read_text(),'# edited')
        self.assertEqual(grants.read_text(),'{"projects": []}')

    def test_preserve_edits(self):
        output = self.install("--apply")
        self.assertFalse(self.user.exists())
        marker = self.base / "managed-root.txt"
        marker.write_text(str(self.home))
        backup = output.split("backup ")[1].strip()
        self.install("--restore", backup, "--apply", ok=False)
        self.assertEqual(marker.read_text(), str(self.home))
        self.assertTrue((self.base / "baseline.py").is_file())
        (self.base / "dispatch.py").write_text("# customized")
        self.install("--apply", ok=False)
        self.assertEqual((self.base / "dispatch.py").read_text(), "# customized")

    def test_no_write_through_links(self):
        self.user.parent.mkdir()
        target = self.home / "unchanged"
        target.write_text("untouched")
        self.user.symlink_to(target)
        self.install("--rules", "both", "--apply", ok=False)
        self.assertEqual(target.read_text(), "untouched")
        self.assertFalse(self.base.exists())

    def test_cli_no_grants_and_protected_worktrees(self):
        self.install("--apply")
        repo = self.home / "fixture"
        repo.mkdir()
        def git(*args):
            subprocess.run(["git","-c","core.hooksPath=/dev/null","-c","user.name=Test",
                            "-c","user.email=tests@example.invalid","-c","commit.gpgsign=false",*args],
                           env=self.env,cwd=repo,check=True,capture_output=True)
        git("init","-q")
        (repo / "sample.py").write_text("count = 1\n")
        git("add","--","sample.py")
        git("commit","-qm","initial")
        sibling = self.home / "linked"
        git("worktree","add","-q","--detach",str(sibling))
        planner = self.base / "dispatch.py"
        before = self.cli(self.base / "baseline.py","start",cwd=repo)
        self.assertIn("id",json.loads(before))
        cmd = ("--file","sample.py")
        planned = self.cli(planner,*cmd,"--plan",cwd=repo,text="计算合计")
        self.assertEqual(json.loads(planned)["level"],"L2")
        self.cli(planner,*cmd,cwd=repo,text="计算合计",ok=False)
        (self.base / "managed-root.txt").write_text(str(repo))
        info = json.loads(self.cli(self.base / "worktrees.py"))
        self.assertEqual(len(info["worktrees"]),2)
        self.assertTrue(all(item["blocked"] for item in info["worktrees"]))
        for root in (repo,sibling):
            self.cli(planner,*cmd,"--plan",cwd=root,text="计算合计",ok=False)
            self.cli(self.base / "baseline.py","start",cwd=root,ok=False)

if __name__ == "__main__":
    unittest.main()

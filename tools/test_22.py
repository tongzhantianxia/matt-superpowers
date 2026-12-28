"""Synthetic, offline tests. No real model traffic or real repository writes."""
from contextlib import redirect_stdout,redirect_stderr
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import dispatch as d
import baseline as b

def git(root,*args):
    return subprocess.check_output(["git","-C",str(root),"-c","core.hooksPath=/dev/null",
        "-c","user.name=Fixture","-c","user.email=test@example.invalid","-c","commit.gpgsign=false",*args])

class Offline(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp=Path(tmp.name).resolve()
        self.root=self.temp/"fixture"
        self.root.mkdir()
        for k in list(os.environ):
            if k.startswith("GIT_"):
                self.enter(patch.dict(os.environ,{x:y for x,y in os.environ.items() if not x.startswith("GIT_")},clear=True))
                break
        self.enter(patch.dict(os.environ,{"GIT_CONFIG_GLOBAL":os.devnull,"DEEPSEEK_API_KEY":"dummy"}))
        self.enter(patch.object(d,"LOCAL",self.temp/"local.json"))
        self.enter(patch.object(d,"STATE",self.temp/"receipts"))
        self.enter(patch.object(b,"STORE",self.temp/"snapshots"))
        self.enter(patch.object(d.urllib.request,"build_opener",side_effect=AssertionError("network forbidden")))
        self.grant=dict(root=str(self.root),allow=["calc.py","lib"],models=[d.FLASH,d.PRO],max_bytes=10000,max_output_tokens=8192)
        self.allow()
        (self.temp/"managed-root.txt").write_text("-\n")
        git(self.root,"init","-q")
        (self.root/"calc.py").write_text("value=1\n")
        git(self.root,"add","--","calc.py")
        git(self.root,"commit","-qm","base")
        self.addCleanup(os.chdir,Path.cwd())
        os.chdir(self.root)
        self.files=["--file","calc.py"]
        self.brief="实现数值汇总"

    def enter(self,ctx):
        value=ctx.__enter__()
        self.addCleanup(ctx.__exit__,None,None,None)
        return value

    def allow(self):
        d.LOCAL.write_text(json.dumps(dict(projects=[self.grant])))

    def call(self,module,*args):
        out=io.StringIO()
        with patch.object(sys,"argv",["check",*args]), patch.object(sys,"stdin",io.StringIO(self.brief)),redirect_stdout(out),redirect_stderr(io.StringIO()):
            code=module.main()
        return code,json.loads(out.getvalue())

    def preview(self,*args):
        return self.call(d,*self.files,*args)[1]

    def test_planner_and_supported_effort(self):
        for task,level in [("只改文案","L1"),("求和","L2"),("跨模块重构","L3"),("新增租户","L4")]:
            self.brief=task
            self.assertEqual(self.preview("--plan")["level"],level)
        self.brief="跨模块解析器"
        plan=self.preview("--units","2")
        self.assertEqual((plan["model"],plan["effort"]),(d.PRO,"max"))
        self.assertEqual(self.preview("--level","L1")["route"],"local")
        self.assertEqual(self.preview("--level","L4")["route"],"local")

    def test_risk_overrides_explicit_send(self):
        self.brief="变更权限"
        self.assertEqual(self.preview("--level","L2")["route"],"local")
        with self.assertRaises(ValueError): self.preview("--level","L2","--send")

    def test_implicit_visibility_never_goes_to_a_model(self):
        for brief in ("订单列表只能看到自己创建的记录", "订单列表只展示当前账号创建的订单",
                      "让不同公司的员工看不到彼此的记录", "限制客户可见范围", "仅限本人",
                      "Users may only see their own orders", "prevent cross-organization reads",
                      "isolate records between companies", "hide other users' invoices",
                      "only show records created by the current user", "只改文案，另加行级过滤"):
            with self.subTest(brief=brief):
                self.brief=brief
                self.assertEqual(self.preview("--plan")["level"],"L4")
                self.assertEqual(self.preview("--level","L2")["route"],"local")
                with self.assertRaises(ValueError):
                    self.preview("--level","L3","--send")

    def test_context_and_uncertainty_stay_local(self):
        for path in ("lib/row_level_filter.py","src/AccessControl.java","lib/ownerOnly.py"):
            with self.subTest(path=path):
                self.assertEqual(self.preview("--plan","--context",path)["level"],"L4")
        for brief in ("", "  ", "待确认数据范围", "unclear access scope"):
            self.brief=brief
            self.assertEqual(self.preview("--plan")["route"],"local")

    def test_simple_copy_and_ordinary_work(self):
        for brief in ("更新按钮上的提示文字","调整按钮文案","Update the button label","fix typo"):
            self.brief=brief
            self.assertEqual(self.preview("--plan")["level"],"L1")
        for brief in ("添加列表分页","show the order count","更新按钮点击逻辑"):
            self.brief=brief
            self.assertEqual(self.preview("--plan")["level"],"L2")

    def test_workspace_module_detection(self):
        plan=self.call(d,"--plan","--file","apps/a/source.py","--file","apps/b/source.py")[1]
        self.assertEqual((plan["level"],plan["units"]),("L3",2))
        plan=self.call(d,"--plan","--file","src/a.py","--file","tests/a.py")[1]
        self.assertEqual(plan["level"],"L2")

    def test_budget_split(self):
        self.assertEqual(self.preview("--lines","900")["route"],"split")
        self.assertEqual(self.preview("--units","3")["route"],"split")
        self.grant["max_output_tokens"]=1024
        self.allow()
        self.assertEqual(self.preview()["route"],"split")
        with self.assertRaises(ValueError): self.preview("--send")

    def test_authorization_and_missing_grant(self):
        self.grant["models"]=[d.PRO]
        self.allow()
        with self.assertRaises(ValueError): self.preview()
        d.LOCAL.write_text('{"projects":[]}')
        with self.assertRaises(ValueError): self.preview()
        self.assertFalse(self.preview("--plan")["authorized"])

    def test_protected_project_before_material(self):
        (self.root/"scripts").mkdir()
        (self.root/"scripts/cc_task.py").touch()
        d.LOCAL.unlink()
        with self.assertRaisesRegex(ValueError,"专用"): self.preview("--send")
        with self.assertRaisesRegex(ValueError,"专用"): self.call(b,"start")

    def test_registered_common_directory(self):
        (self.temp/"managed-root.txt").write_text(str(self.root))
        sibling=self.temp/"sibling"
        git(self.root,"worktree","add","--detach","-q",str(sibling))
        with self.assertRaisesRegex(ValueError,"工作树"):
            d.require_generic(sibling)
        with self.assertRaisesRegex(ValueError,"登记"):
            d.require_generic(self.root)

    def test_sensitive_and_links(self):
        f=self.root/"calc.py"
        f.write_text('password = "invalid-test-string"')
        with self.assertRaises(ValueError): self.preview()
        f.unlink()
        f.symlink_to(self.temp/"local.json")
        with self.assertRaises(ValueError): self.preview()
        for name in ["../calc.py","lib/secrets.py","lib/.env","other.py","/outside"]:
            with self.assertRaises(ValueError): self.call(d,"--file",name,"--send")
            with self.assertRaises(ValueError): d.material(self.root,self.grant,[name],[],self.brief)

    def test_content_and_grant_bound(self):
        token=self.preview()["preview_id"]
        (self.root/"calc.py").write_text("value=2")
        with self.assertRaisesRegex(ValueError,"预览"): self.preview("--send","--preview-id",token)
        token=self.preview()["preview_id"]
        self.grant["max_bytes"]=9000
        self.allow()
        with self.assertRaisesRegex(ValueError,"预览"): self.preview("--send","--preview-id",token)

    def test_technical_repair_once_and_stats(self):
        sample={"status":"untrusted_proposal","model":d.FLASH,"usage":{"total_tokens":23},"content":"+value=2"}
        with patch.object(d,"send",return_value=sample) as send:
            first=self.preview("--send","--preview-id",self.preview()["preview_id"])
            self.assertEqual(send.call_args.args[0]["model"],d.FLASH)
            retry=["--level","L2","--retry","--repair-of",first["request_id"]]
            token=self.preview(*retry)["preview_id"]
            self.preview(*retry,"--send","--preview-id",token)
            self.assertEqual(send.call_args.args[0]["model"],d.PRO)
            self.assertEqual(send.call_args.args[0]["reasoning_effort"],"max")
            with self.assertRaises(ValueError): self.preview(*retry)
            self.assertEqual(send.call_count,2)
        info=self.call(d,"--stats")[1]
        self.assertEqual((info["attempts"],info["tokens"],info["retries"]),(2,46,1))
        self.assertTrue(all("value=" not in p.read_text() and "calc.py" not in p.read_text() for p in d.STATE.iterdir()))

    def test_timeout_no_auto_retry(self):
        with patch.object(d,"send",side_effect=TimeoutError) as send:
            with self.assertRaises(TimeoutError): self.preview("--send","--preview-id",self.preview()["preview_id"])
            self.assertEqual(send.call_count,1)
        self.assertEqual(self.call(d,"--stats")[1]["failed"],1)

    def test_reject_truncation_wrong_model_and_redirect(self):
        with self.assertRaises(ValueError): d.response(dict(model=d.PRO),d.FLASH)
        with self.assertRaises(ValueError): d.response(dict(model=d.FLASH,choices=[{"finish_reason":"length"}]),d.FLASH)
        with self.assertRaises(ValueError): d.NoRedirect().redirect_request(None,None,None,None,None,None)

    def test_insecure_baseline_directory_rejected(self):
        b.STORE.mkdir()
        b.STORE.chmod(0o755)
        with self.assertRaises(ValueError): self.call(b,"start")

    def test_git_scope_and_overlap(self):
        f=self.root/"calc.py"
        f.write_text("mine=1")
        start=self.call(b,"start")[1]
        f.write_text("mine=1\nother=2")
        status,result=self.call(b,"check",start["id"],*self.files)
        self.assertEqual(status,1)
        self.assertEqual(result["overlap"],["calc.py"])
        self.assertEqual(git(self.root,"diff","--cached"),b"")
        self.assertNotIn("mine",next(b.STORE.iterdir()).read_text())

    def test_staging_and_head_change(self):
        start=self.call(b,"start")[1]["id"]
        f=self.root/"calc.py"
        f.write_text("value=2")
        self.assertEqual(self.call(b,"check",start,*self.files)[0],0)
        git(self.root,"add","--","calc.py")
        self.assertEqual(self.call(b,"check",start,*self.files,"--staged")[0],0)
        (self.root/"extra.txt").write_text("unrelated")
        git(self.root,"add","--","extra.txt")
        self.assertEqual(self.call(b,"check",start,*self.files,"--staged")[0],1)
        git(self.root,"commit","-qm","next")
        self.assertEqual(self.call(b,"check",start,*self.files)[0],1)

if __name__=="__main__":
    unittest.main()

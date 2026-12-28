# Matt + Superpowers

**2.6.0 · 中文工作流 · 核心使用 Python 标准库 · 默认离线**

把需求澄清、编码、验证和交付串成一套可复用的个人开发流程。面向 Codex 和 Claude Code，适合同时维护多个仓库和 Git 工作树的开发者。

| 想解决的问题 | 入口 |
|---|---|
| 在两个 CLI 之间手动接续，避免重复派单 | [手动交接](GUIDE.md#手动交接) · [模式与停滞处理](engineering/agent-roles.md#双模式) |
| 三个角色怎样隔离与交接 | [角色分工](engineering/agent-roles.md) · [阶段和恢复](engineering/lifecycle.md) · [本机验收预期](GUIDE.md#阶段边界) |
| 产品、开发、测试和运维怎样交接 | [完整示例、原型、持续验证](docs/delivery.md) |
| 页面确实运行了吗，重试是否重复写入 | [浏览器场景](examples/desk/page.mjs) · [验收计划](examples/desk/qa.json) |
| 小改动反复规划、多个技能抢着调度 | [技能分工与工作流](docs/workflow.md) |
| 新项目需要两份开箱可改的约定 | [AGENTS.md](templates/project/AGENTS.md) · [CLAUDE.md](templates/project/CLAUDE.md) |
| 补丁过大、模型调用超预算 | [分流与预算](GUIDE.md#分流与预算) |
| 同一文件有人正在开发，怕误提交 | [Git 改动边界](GUIDE.md#git-改动边界) |
| 现有项目已有模型、派单和验收流程 | [兼容模式](GUIDE.md#兼容模式) |

## 分阶段执行

产品阶段仅编写 [需求和无代码线框图](examples/desk/product.md)。技术设计交付方案，开发阶段完成实现和单测。默认 verify.py 执行单测、样例覆盖率、功能自查和 Playwright 开发冒烟。候选交付与独立 QA 分开执行，见 [交付说明](docs/delivery.md)。从 2.5.0 以前的版本升级后需按 [覆盖率门禁](GUIDE.md#开发自测与覆盖率) 提供增量和关键场景证据并重新交付旧任务，原报告仅保留历史参考。

## 先体验，再安装

需要 Python 3.9+、Git 2.31+，面向 macOS / Linux。不需要 API Key。以下两组测试只使用本地合成数据和临时 Git 仓库。

```bash
git clone https://github.com/tongzhantianxia/matt-superpowers.git
cd matt-superpowers
python3 -B tools/test_22.py
python3 -B -m unittest discover -s tests -v
python3 -B install.py --rules both
```

最后一条只显示待变更文件。确认预览后，选一种安装方式。

```bash
python3 -B install.py --apply                 # 只装工具
python3 -B install.py --rules codex --apply   # 工具与 Codex 偏好
python3 -B install.py --rules claude --apply  # 工具与 Claude Code 偏好
python3 -B install.py --rules both --apply    # 工具与两份偏好
```

安装器把工具放在 `~/.config/matt-superpowers/`。可选规则写入 `~/.codex/AGENTS.md` 和 `~/.claude/CLAUDE.md` 的独立标记区。先合并已有专用流程的冲突，再开启新会话。不同版本的工具文件不会被静默覆盖。安装不修改模型、仓库、Git 钩子或第三方技能。

**项目模板不会自动写进仓库。** 新项目可按需拷贝 [templates/project](templates/project)，已有项目逐条合并。团队必须执行的验收条件应进入版本库和实际检查脚本。

## 一个普通任务

在准备修改的普通 Git 仓库根目录中，让协调者先记下基线，再做离线评估。

```bash
D="$HOME/.config/matt-superpowers"
python3 -B "$D/baseline.py" start
printf '%s\n' '汇总订单数量，空集合返回 0，补边界测试' |
  python3 -B "$D/dispatch.py" --plan --file src/count.py --lines 60
```

`--plan` 只做估算。默认授权为空，不向外部发送任何项目材料。发现专用流程后，工具会拒绝接管。即使选择可选的 DeepSeek 服务，也只返回待审候选，不应用补丁、不运行返回命令、不替你提交。

## 组成与边界

- **用户层**保存跨项目偏好。**项目层**定义技术选型、协作分工、风险边界和验收门禁。**本机私有层**保存绝对路径与外发授权。
- 协调者按任务选择方法，通常是当前 GPT 会话。已有项目采用自身分工。规则文件给出行为指引，脚本只在被调用时执行，不是后台调度器。
- [Matt Skills](https://github.com/mattpocock/skills) 和 [Superpowers](https://github.com/obra/superpowers) 是独立上游项目。按各自说明选择所需技能。本仓库不捆绑上游源码，也不代表上游官方发行。

详见 [操作与回退指南](GUIDE.md)、[工作流与技能选择](docs/workflow.md)、[版本记录](CHANGELOG.md)。

## 从需求到验收

在本仓库根目录按 [独立 QA 指南](GUIDE.md#独立-qa-与交付物) 运行 [示例计划](examples/qa.json)。工具为每个工作树记录需求与用例、生成交付文档并核对候选和证据。升级已有的公开安装时先用 `python3 -B install.py --upgrade` 预览。

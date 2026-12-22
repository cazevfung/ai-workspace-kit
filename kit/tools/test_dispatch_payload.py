#!/usr/bin/env python
"""`tools/dispatch_payload.py` 的用例：骨架段由库算、现场段由人写、缺了就一条都不打印。

判据只看三样东西：stdout（骨架五行 + 分隔线 + 现场段原文）、退出码、stderr 里那句
原因。**不看实现细节**（查了哪张表、拆成几个函数）——「骨架取对了」「现场段被原样
接上」「缺一节时 stdout 为空」才是这个工具存在的全部理由。

覆盖的几类：

- `Prints`：正常单输出骨架五块（协调会话 id 等于该单 `owner_session_id`）、回执那行
  给出 `receipt_payload.py --ticket <单号>`、现场段原文一字不改地跟在分隔线后面。
- `ContextChecks`：`--context` 缺失 / 文件不存在 / 空文件 / 缺一圈 / 某圈正文为空 /
  Why 只写「见 PRD」，每种都非零退出、stdout 为空、stderr 点名缺哪一节。
- `Refusals`：缺 owner、没有尝试、状态不对、项目没登记，同样非零且 stdout 为空。
- `NonGit`：项目根不是 git 仓库时出现 `repo_kind=non_git`，且不出现 `git worktree add`。

跑法：

    python tools/test_dispatch_payload.py     # 单独跑，用例名逐条打印
    python tools/run_tests.py                 # 随主线套件跑
"""
import contextlib
import io
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
if str(TOOLS.parent) not in sys.path:
    sys.path.insert(0, str(TOOLS.parent))

import dispatch_payload

from task_center.db import SCHEMA_VERSION

GOOD_PACK = """# 测试上下文包

## 1. 当前任务与用户要求

用户原话：不要搞怪，按 v1/v2 改过的地方重做。目标：一次改对。

## 2. 历史时间线与已否方向

- 2026-12-20 v1：风格花哨，用户反馈「不要搞怪」→ 已否。

## 3. 正例参考

- 旧稿 v0：结构清晰，可取整体骨架。

## 4. 反例与禁止重复的坑

- 反例：只复制用户原话就派单，新会话不知道 v1/v2 被否原因。

## 5. 权威事实与素材索引

- PRD-001 v0.24 §21（2026-12-21）为准。

## 6. 参考会话索引

| 会话 / 文件 | 看什么（值得借鉴） | 别学什么（已否做法） |
| --- | --- | --- |
| 旧会话 s-1 | 看什么：用户反馈原话 | 别学什么：把四件事塞进一个会话 |

## 7. 边界与不做

- 不做：不改 task_center schema 与状态机。

## 8. 开工前复述要求

- 复述会避开的旧坑与要借鉴的正例，再动笔。
"""

ORCH_TABLE = """# 任务编排表（测试）

| 任务编号 | 结果包与目标 | 输入 / 上下文包或无历史声明 | 产物落点与写域 / 冲突范围 | 依赖 | 并行组 | 执行设备与会话 | 回执收件人 | 验收标准 | 停止 / 失败条件 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| T1 | 制作 A 镜头字幕 | context-pack.md | `out/A/` | 无 | P1 | 本机 + 新建执行会话 | coord-1 | 逐句核对字幕与时间轴 | 素材缺失即停并报回 | 待派发 |
| T2 | 制作 B 镜头字幕 | context-pack.md | `out/B/` | 无 | P1 | 本机 + 新建执行会话 | coord-1 | 逐句核对字幕与时间轴 | 素材缺失即停并报回 | 待派发 |
| J1 | 合并 A/B 字幕并出终版清单 | 汇合 T1、T2 产物 | `out/final/` | T1、T2 | 串行 | 本机 + 新建执行会话 | coord-1 | 两轨时间轴一致且清单齐全 | 任一路未验收不开始 | 待派发 |
"""

PROJECT = "ai-workspace"
TICKET = "AW-111"
OWNER = "7dd5ec21-cd63-417f-90f5-74a41f1dc895"
ATTEMPT = "bb3d335c-03c5-4000-8f50-c78f91eeba51"

SKELETON_LABELS = ("工单：", "协调会话 id：", "开工第一步：", "开工方式：", "回执怎么发：")
SEPARATOR = "--- 现场段（派单人写的，不是库里的字段） ---"
AUTO_SEPARATOR = "--- 自动生成：PRD 引用与相关单（不是协调会话手写） ---"
PRD_PATH = "PRD/PRD-001-Cindy会话工作体系.md"

PRD_CONTENT = """# PRD-001：测试用需求文档

- 状态：测试
版本：0.13
日期：2026-12-16

## 12. 验收标准

| AC17 | 工单 `prd_refs` 校验可判 | 待验证 | 反例：非法引用被收下 |
| AC18 | 自动装配与失败闸门可判 | 待验证 | 反例：解析失败仍打印半条消息 |

### R01 某项需求
这是 R01 的正文第一行。
这是 R01 的正文第二行。

正文里顺带提到 PRD-001#AC99 不算定义行。
"""

BRIEF_CONTENT = """# 方案简报：派单注入测试

## 1. 用户原话与真实目标

目标句子：派单消息自动注入简报的成功判据，不再只留聊天里。

## 2. 现状事实与证据

现状句子：dispatch_payload 目前只装配 PRD 引用与现场段。

## 3. 备选方案与取舍

选方案 A：注入原文，不选只给路径。

## 4. 边界与不做什么、风险

边界句子：不改文档与任务中心，风险是注入内容过长。

## 5. 执行包与顺序

### 本轮承诺包

| 包名 | 对应结果与成功判据 | 写域 | 依赖 | 为什么不并入现有包 / 为什么现在做 |
| --- | --- | --- | --- | --- |
| E1 | 注入段含路径与三节原文 | tools/dispatch_payload.py | 无 | 无同写域包可并入，规则前提必须现在做 |

### 候选（不建单）

- 候选：以后扩展注入到其它项目｜等本轮承诺包完成后再对账

## 6. 未决与默认值

默认句子：未传 --brief 时保持旧输出。
"""

BRIEF_COMMIT_BLOCK = """### 本轮承诺包

| 包名 | 对应结果与成功判据 | 写域 | 依赖 | 为什么不并入现有包 / 为什么现在做 |
| --- | --- | --- | --- | --- |
| E1 | 注入段含路径与三节原文 | tools/dispatch_payload.py | 无 | 无同写域包可并入，规则前提必须现在做 |

### 候选（不建单）

- 候选：以后扩展注入到其它项目｜等本轮承诺包完成后再对账
"""

GOOD_CONTEXT = """# AW-111 派单现场

Why：上一轮把 icon 的位置改了又改，这一单要在动代码之前先把落点定死，否则返工三次仍会撞同一个位置。

How：只改 `tools/dispatch_payload.py` 与三处文档；`receipt_payload` 与 `record_notice` 的参数与语义一个字不动。

What：骨架段五行 + 现场段文件校验，以及三处文档指向同一条命令。

最容易做歪的地方：
1. 又抄一遍散文——三处各写一份新的模板。
2. 打印到一半再报错——半条消息被贴出去。
"""


def create_db(path):
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE projects (
            id TEXT PRIMARY KEY, name TEXT, root TEXT, next_number INTEGER
        );
        CREATE TABLE tickets (
            id TEXT PRIMARY KEY, project_id TEXT, title TEXT, deliverable TEXT,
            prd_path TEXT, prd_sha256 TEXT, criteria TEXT, revision INTEGER,
            criteria_version INTEGER, state TEXT, current_attempt TEXT,
            created_at TEXT, batch_id TEXT, owner_session_id TEXT, prd_refs TEXT
        );
        CREATE TABLE ticket_links (
            from_ticket TEXT, kind TEXT, to_ticket TEXT, created_at TEXT,
            PRIMARY KEY (from_ticket, kind, to_ticket)
        );
        CREATE TABLE attempts (
            id TEXT PRIMARY KEY, ticket_id TEXT, revision INTEGER, prd_path TEXT,
            prd_sha256 TEXT, state TEXT, session_id TEXT, created_at TEXT,
            coordinator_session_id TEXT, coordinator_workdir TEXT,
            criteria_version INTEGER, batch_key TEXT
        );
        -- 这个工具不读提交与合并记录，但共用的那条只读读法
        -- （notice_payload.read_ticket）读，少了这两张表整条路都报 no such table。
        CREATE TABLE submissions (
            id TEXT PRIMARY KEY, attempt_id TEXT, summary TEXT, artifacts TEXT,
            evidence TEXT, risks TEXT, created_at TEXT, head_sha TEXT,
            base_sha TEXT, conflict_preview TEXT
        );
        CREATE TABLE merges (
            id TEXT PRIMARY KEY, ticket_id TEXT, commit_sha TEXT, target_branch TEXT,
            tests TEXT, created_at TEXT, reviewed_sha TEXT
        );
        """
    )
    conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    return conn


class Fixture(unittest.TestCase):
    """每个用例一条临时库、一个临时「项目根」、一份现场段。"""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        self.db_path = self.root / "task-center.sqlite3"
        self.project_root = self.root / "project"
        self.project_root.mkdir()
        prd_file = self.project_root / PRD_PATH
        prd_file.parent.mkdir(parents=True)
        prd_file.write_text(PRD_CONTENT, encoding="utf-8")
        self.context_path = self.root / "context.md"
        self.write_context(GOOD_CONTEXT)
        self.pack_path = self.root / "context-pack.md"
        self.pack_path.write_text(GOOD_PACK, encoding="utf-8")
        self.brief_path = self.root / "brief.md"
        self.brief_path.write_text(BRIEF_CONTENT, encoding="utf-8")
        self.conn = create_db(self.db_path)
        self.addCleanup(self._temp.cleanup)

    def tearDown(self):
        self.conn.close()

    # ---- 造数据

    def write_context(self, text):
        self.context_path.write_text(text, encoding="utf-8")

    def write_brief(self, text):
        self.brief_path.write_text(text, encoding="utf-8")

    def add_project(self, root=None):
        self.conn.execute(
            "INSERT INTO projects (id, name, root, next_number) VALUES (?,?,?,?)",
            (PROJECT, "AI 工作区", str(root or self.project_root), 169),
        )

    def add_ticket(self, state="running", current_attempt=ATTEMPT, owner=OWNER,
                   criteria_version=2, prd_refs='["PRD-001#AC18"]', ticket_id=TICKET):
        self.conn.execute(
            "INSERT INTO tickets (id, project_id, title, deliverable, prd_path,"
            " prd_sha256, criteria, revision, criteria_version, state,"
            " current_attempt, created_at, batch_id, owner_session_id, prd_refs)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ticket_id, PROJECT, "派单消息由工具生成", "交付物",
             PRD_PATH, "a" * 64, "[]", 1,
             criteria_version, state, current_attempt,
             "2026-11-25T00:00:00+00:00", None, owner, prd_refs),
        )

    def add_attempt(self, attempt_id=ATTEMPT, state="running", ticket_id=TICKET):
        self.conn.execute(
            "INSERT INTO attempts (id, ticket_id, revision, prd_path, prd_sha256,"
            " state, session_id, created_at, coordinator_session_id,"
            " coordinator_workdir, criteria_version, batch_key)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (attempt_id, ticket_id, 1, PRD_PATH, "a" * 64,
             state, None, "2026-11-25T00:00:00+00:00", OWNER, "{{WORKSPACE}}", 1, None),
        )

    def add_link(self, kind, to_ticket, from_ticket=TICKET):
        self.conn.execute(
            "INSERT INTO ticket_links (from_ticket, kind, to_ticket, created_at)"
            " VALUES (?,?,?,?)",
            (from_ticket, kind, to_ticket, "2026-12-16T00:00:00+00:00"),
        )

    def add_merged_ticket(self, ticket_id, summary, merged_at,
                          prd_path=PRD_PATH, attempt_id=None):
        if ticket_id == TICKET:
            attempt = ATTEMPT
        else:
            self.add_ticket(ticket_id=ticket_id, state="done", current_attempt=None,
                            prd_refs='["PRD-001#AC18"]')
            self.conn.execute("UPDATE tickets SET prd_path=? WHERE id=?",
                              (prd_path, ticket_id))
            attempt = attempt_id or f"attempt-{ticket_id}"
            self.add_attempt(attempt_id=attempt, ticket_id=ticket_id, state="done")
        self.conn.execute(
            "INSERT INTO submissions (id, attempt_id, summary, artifacts, evidence,"
            " risks, created_at, head_sha, base_sha, conflict_preview)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (f"sub-{ticket_id}", attempt, summary, "[]", "[]", "[]",
             merged_at, "b" * 40, "c" * 40, None),
        )
        self.conn.execute(
            "INSERT INTO merges (id, ticket_id, commit_sha, target_branch,"
            " tests, created_at, reviewed_sha) VALUES (?,?,?,?,?,?,?)",
            (f"merge-{ticket_id}", ticket_id, "d" * 40, "master", "pass",
             merged_at, "b" * 40),
        )

    def make_git_root(self):
        subprocess.run(["git", "init", "-q", str(self.project_root)], check=True,
                       capture_output=True)

    # ---- 跑工具

    def run_tool(self, *extra, context=True, context_pack=True):
        argv = ["--ticket", TICKET, "--db", str(self.db_path)]
        if context:
            argv += ["--context", str(self.context_path)]
        if context_pack:
            argv += ["--context-pack", str(self.pack_path)]
        argv += list(extra)
        out, err = io.StringIO(), io.StringIO()
        self.conn.commit()  # 让同进程里的只读连接看见刚造的行
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = dispatch_payload.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def shown_root(self):
        """消息里的项目根统一写成正斜杠。"""
        return str(self.project_root).replace("\\", "/")

    def lines(self, stdout):
        return [line for line in stdout.splitlines() if line.strip()]


class Prints(Fixture):
    def test_skeleton_five_lines_then_context_verbatim(self):
        """C1/C5：骨架五行、协调会话 id 就是 owner、现场段原文跟在分隔线后面。"""
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        code, out, err = self.run_tool()
        self.assertEqual(0, code, err)
        lines = self.lines(out)
        for label, line in zip(SKELETON_LABELS, lines[:5]):
            self.assertTrue(line.startswith(label), f"缺「{label}」这一行：{line}")
        self.assertIn(OWNER, lines[1])
        self.assertIn(f"python {{WORKSPACE}}/tools/receipt_payload.py --ticket {TICKET}", lines[4])
        self.assertIn(f"python {{WORKSPACE}}/tools/start_ticket.py --ticket {TICKET}", lines[2])
        self.assertIn("--session-id <自取>", lines[2])
        self.assertIn("get_current_session_id", lines[2])
        self.assertIn("自取 session id", lines[2])
        self.assertIn("幂等绑定", lines[2])
        self.assertIn("建或复用", lines[2])
        self.assertIn("criteria", lines[2])
        self.assertIn("prd_refs", lines[2])
        self.assertIn("get_ticket 读到的当前值为准", lines[2])
        self.assertNotIn("get_ticket --request-id", lines[2])
        self.assertNotIn("bind_session --request-id", lines[2])
        self.assertNotIn("git worktree add", lines[2])
        self.assertNotIn("git worktree add", lines[3])
        self.assertIn(f".worktrees/{TICKET}", lines[3])
        self.assertIn(f"ticket/{TICKET}", lines[3])
        self.assertIn("start_ticket.py", lines[3])
        self.assertIn("之后只在这棵树里改", lines[3])
        self.assertIn(TICKET, lines[0])
        self.assertIn(self.shown_root(), lines[0])

        # 回问提示：跟在原有五行之后，不改变前五行的语义与位置。
        self.assertTrue(lines[5].startswith("不确定怎么回问："), lines[5])
        self.assertIn("send_to_session", lines[5])
        self.assertIn("ask_ticket", lines[5])
        self.assertIn("answer_ticket", lines[5])
        self.assertIn("running", lines[5])

        # 分隔线之后就是现场段原文：一字不改。
        self.assertIn(SEPARATOR, lines)
        tail = out.split(SEPARATOR, 1)[1].strip("\n")
        self.assertEqual(GOOD_CONTEXT.rstrip("\n"), tail)

    def test_context_keeps_its_own_lines_and_order(self):
        """现场段不被重排、不被润色：每一节的正文都在，顺序也照文件。"""
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        _, out, _ = self.run_tool()
        for sentence in ("上一轮把 icon 的位置改了又改",
                         "`receipt_payload` 与 `record_notice` 的参数与语义一个字不动",
                         "骨架段五行 + 现场段文件校验"):
            self.assertIn(sentence, out)

    def test_brief_hint_present_and_old_five_lines_unchanged(self):
        """新增的第 6 行只加回问提示：前五行仍是骨架原样，且不含会过期的 attempt id。"""
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        _, out, _ = self.run_tool()
        lines = self.lines(out)
        for label, line in zip(SKELETON_LABELS, lines[:5]):
            self.assertTrue(line.startswith(label), f"缺「{label}」这一行：{line}")
        self.assertIn("回问", lines[5])
        self.assertIn("不确定怎么回问", lines[5])
        self.assertNotIn(ATTEMPT, lines[5])

    def test_no_expiring_values_in_the_skeleton(self):
        """骨架只写指针——attempt id 不进正文（它几小时内就会过期）。"""
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        _, out, _ = self.run_tool()
        skeleton = out.split(SEPARATOR)[0]
        self.assertNotIn(ATTEMPT, skeleton)

    def test_json_output_is_machine_readable(self):
        """`--json` 给机器读：骨架与现场段分开给，字段名与文本一致。"""
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        code, out, err = self.run_tool("--json")
        self.assertEqual(0, code, err)
        payload = json.loads(out)
        self.assertEqual(TICKET, payload["ticket"])
        self.assertEqual(OWNER, payload["owner_session_id"])
        self.assertEqual("git", payload["repo_kind"])
        self.assertEqual(2, payload["criteria_version"])
        self.assertIn(self.shown_root(), payload["skeleton"][0])
        self.assertIn("上一轮把 icon", payload["sections"]["why"])
        self.assertIn("最容易做歪", payload["lines"][-1])
        self.assertIn(AUTO_SEPARATOR, payload["auto_generated"][0])
        self.assertEqual("PRD-001#AC18", payload["prd_ref_entries"][0]["ref"])
        self.assertIn("版本：0.13", payload["prd_version_line"])


class BriefInjection(Fixture):
    def test_brief_injection_contains_path_and_three_sections_verbatim(self):
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        code, out, err = self.run_tool("--brief", str(self.brief_path))
        self.assertEqual(0, code, err)
        self.assertIn("方案简报", out)
        self.assertIn(str(self.brief_path), out)
        for heading in ("## 1. 用户原话与真实目标", "## 4. 边界与不做什么、风险",
                        "## 5. 执行包与顺序"):
            self.assertIn(heading, out)
        for sentence in ("目标句子：派单消息自动注入简报的成功判据",
                         "边界句子：不改文档与任务中心",
                         "| E1 | 注入段含路径与三节原文 | tools/dispatch_payload.py | 无 | 无同写域包可并入，规则前提必须现在做 |"):
            self.assertIn(sentence, out)
        # 严格按位置：自动生成段之后、现场段之前。
        self.assertLess(out.index(AUTO_SEPARATOR), out.index("方案简报"))
        self.assertLess(out.index("方案简报"), out.index(SEPARATOR))
        tail = out.split(SEPARATOR, 1)[1].strip("\n")
        self.assertEqual(GOOD_CONTEXT.rstrip("\n"), tail)

    def test_brief_json_exposes_path_and_sections(self):
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        code, out, err = self.run_tool("--brief", str(self.brief_path), "--json")
        self.assertEqual(0, code, err)
        payload = json.loads(out)
        self.assertEqual(str(self.brief_path), payload["brief_path"])
        self.assertEqual("用户原话与真实目标", list(payload["brief_sections"])[0])
        self.assertIn("成功判据", payload["brief_sections"]["用户原话与真实目标"]["body"])
        self.assertTrue(any("方案简报" in line for line in payload["auto_generated"]))

    def test_missing_brief_file_refuses_with_zero_stdout(self):
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        missing = self.root / "no-such-brief.md"
        code, out, err = self.run_tool("--brief", str(missing))
        self.assertEqual(2, code)
        self.assertEqual("", out, "缺 brief 时 stdout 一个字节都不许有")
        self.assertIn("no-such-brief.md", err)
        self.assertIn("不存在", err)

    def assert_brief_refused(self, text, *needles):
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        self.write_brief(text)
        code, out, err = self.run_tool("--brief", str(self.brief_path))
        self.assertEqual(2, code)
        self.assertEqual("", out, "坏 brief 时 stdout 一个字节都不许有")
        self.assertNotIn("方案简报", out)
        self.assertNotIn("target_session_id", out)
        self.assertIn("不合格", err)
        for needle in needles:
            self.assertIn(needle, err)

    def test_bad_brief_refuses_with_zero_stdout(self):
        self.assert_brief_refused(
            BRIEF_CONTENT.replace(
                BRIEF_COMMIT_BLOCK,
                "这一节只写一句说明，没有承诺包也没有候选。",
            ),
            "执行包与顺序",
        )

    def test_legacy_single_table_brief_refused(self):
        legacy = """| 包名 | 对应结果与成功判据 | 写域 | 依赖 |
| --- | --- | --- | --- |
| E1 | 注入段含路径与三节原文 | tools/dispatch_payload.py | 无 |
"""
        self.assert_brief_refused(
            BRIEF_CONTENT.replace(BRIEF_COMMIT_BLOCK, legacy),
            "本轮承诺包",
            "候选",
            "旧版单筒",
        )

    def test_missing_candidate_brief_refused(self):
        text = BRIEF_CONTENT.replace(
            "### 候选（不建单）\n\n- 候选：以后扩展注入到其它项目｜等本轮承诺包完成后再对账\n",
            "",
        )
        self.assert_brief_refused(text, "候选")

    def test_over_limit_commitment_brief_refused(self):
        text = BRIEF_CONTENT.replace(
            "| E1 | 注入段含路径与三节原文 | tools/dispatch_payload.py | 无 | 无同写域包可并入，规则前提必须现在做 |",
            "| E1 | 注入段含路径与三节原文 | tools/dispatch_payload.py | 无 | 无同写域包可并入，规则前提必须现在做 |\n"
            "| E2 | 测试全绿 | tools/test_dispatch_payload.py | E1 | 验证闸门必须现在做 |\n"
            "| E3 | 额外包 | tools/other.py | E2 | 超过上限应失败 |",
        )
        self.assert_brief_refused(text, "超限", "最多 2")

    def test_missing_why_brief_refused(self):
        text = BRIEF_CONTENT.replace(
            "| E1 | 注入段含路径与三节原文 | tools/dispatch_payload.py | 无 | 无同写域包可并入，规则前提必须现在做 |",
            "| E1 | 注入段含路径与三节原文 | tools/dispatch_payload.py | 无 |  |",
        )
        self.assert_brief_refused(text, "为什么")

    def test_without_brief_keeps_old_output_shape(self):
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        code, out, err = self.run_tool()
        self.assertEqual(0, code, err)
        self.assertNotIn("方案简报", out)
        code, out, err = self.run_tool("--json")
        self.assertEqual(0, code, err)
        self.assertNotIn("brief_path", json.loads(out))


class AutoSection(Fixture):
    def test_valid_prd_refs_assembles_version_entries_links_and_latest_merge(self):
        """AC18：自动段含版本行与条目原文、相关单摘要、最近已合并单 summary。"""
        self.add_project()
        self.make_git_root()
        self.add_ticket(prd_refs='["PRD-001#AC18", "PRD-001#R01"]')
        self.add_attempt()
        self.add_ticket(ticket_id="AW-002", state="done", current_attempt=None)
        self.add_ticket(ticket_id="AW-003", state="running", current_attempt=None)
        self.add_ticket(ticket_id="AW-004", state="running", current_attempt=None)
        self.add_link("blocked_by", "AW-002")
        self.add_link("related", "AW-003")
        self.add_link("rides_with", "AW-004")
        self.add_merged_ticket("AW-190", "旧摘要不应出现", "2026-12-01T00:00:00+00:00")
        self.add_merged_ticket("AW-194", "最近合并的摘要\n第二行", "2026-12-15T00:00:00+00:00")
        self.add_merged_ticket(TICKET, "本单摘要不应出现", "2026-12-16T00:00:00+00:00")

        code, out, err = self.run_tool()
        self.assertEqual(0, code, err)
        self.assertIn(AUTO_SEPARATOR, out)
        self.assertIn(PRD_PATH, out)
        self.assertIn("版本：0.13", out)
        self.assertIn("| AC18 |", out)
        self.assertIn("### R01 某项需求", out)
        self.assertIn("这是 R01 的正文第二行。", out)
        self.assertIn("blocked_by AW-002（state=done）", out)
        self.assertIn("related AW-003（state=running）", out)
        self.assertNotIn("AW-004", out)
        self.assertIn("AW-194", out)
        self.assertIn("最近合并的摘要 第二行", out)
        self.assertNotIn("旧摘要不应出现", out)
        self.assertNotIn("本单摘要不应出现", out)
        # 现场段原样跟在自动段后面。
        self.assertLess(out.index(AUTO_SEPARATOR), out.index(SEPARATOR))
        tail = out.split(SEPARATOR, 1)[1].strip("\n")
        self.assertEqual(GOOD_CONTEXT.rstrip("\n"), tail)

    def test_no_merged_ticket_omits_summary_without_fabricating(self):
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        code, out, err = self.run_tool()
        self.assertEqual(0, code, err)
        self.assertNotIn("最近已合并单", out)

    def test_empty_prd_refs_is_refused_with_prd_refs_missing(self):
        self.add_project()
        self.make_git_root()
        self.add_ticket(prd_refs="[]")
        self.add_attempt()
        code, out, err = self.run_tool()
        self.assertEqual(2, code)
        self.assertEqual("", out)
        self.assertIn("PRD_REFS_MISSING", err)

    def test_null_prd_refs_is_refused_with_prd_refs_missing(self):
        self.add_project()
        self.make_git_root()
        self.add_ticket(prd_refs=None)
        self.add_attempt()
        code, out, err = self.run_tool()
        self.assertEqual(2, code)
        self.assertEqual("", out)
        self.assertIn("PRD_REFS_MISSING", err)

    def test_bad_format_ref_is_refused_with_prd_ref_not_found(self):
        self.add_project()
        self.make_git_root()
        self.add_ticket(prd_refs='["PRD-001#X99"]')
        self.add_attempt()
        code, out, err = self.run_tool()
        self.assertEqual(2, code)
        self.assertEqual("", out)
        self.assertIn("PRD_REF_NOT_FOUND", err)
        self.assertIn("PRD-001#X99", err)

    def test_prd_number_mismatch_is_refused_with_prd_ref_not_found(self):
        self.add_project()
        self.make_git_root()
        self.add_ticket(prd_refs='["PRD-002#AC18"]')
        self.add_attempt()
        code, out, err = self.run_tool()
        self.assertEqual(2, code)
        self.assertEqual("", out)
        self.assertIn("PRD_REF_NOT_FOUND", err)
        self.assertIn("PRD-002#AC18", err)

    def test_body_mention_is_not_a_definition(self):
        """正文里顺带提到 PRD-001#AC99 不算定义：必须表格行或 2–4 级标题。"""
        self.add_project()
        self.make_git_root()
        self.add_ticket(prd_refs='["PRD-001#AC99"]')
        self.add_attempt()
        code, out, err = self.run_tool()
        self.assertEqual(2, code)
        self.assertEqual("", out)
        self.assertIn("PRD_REF_NOT_FOUND", err)
        self.assertIn("PRD-001#AC99", err)

    def test_unreadable_prd_file_is_refused_with_prd_ref_not_found(self):
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        (self.project_root / PRD_PATH).unlink()
        code, out, err = self.run_tool()
        self.assertEqual(2, code)
        self.assertEqual("", out)
        self.assertIn("PRD_REF_NOT_FOUND", err)


class ContextChecks(Fixture):
    """现场段有问题时：非零、stdout 为空、stderr 点名缺哪一节。"""

    def assert_refused(self, code, out, err, *needles):
        self.assertEqual(2, code, err)
        self.assertEqual("", out, "拒绝时 stdout 一个字节都不许有")
        for needle in needles:
            self.assertIn(needle, err)

    def test_missing_context_argument_is_refused(self):
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        code, out, err = self.run_tool(context=False)
        self.assert_refused(code, out, err, "--context")

    def test_missing_context_file_is_refused(self):
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        self.context_path.unlink()
        code, out, err = self.run_tool()
        self.assert_refused(code, out, err, "不存在")

    def test_empty_context_file_is_refused(self):
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        self.write_context("   \n\n")
        code, out, err = self.run_tool()
        self.assert_refused(code, out, err, "空")

    def test_missing_one_ring_is_refused_and_named(self):
        """C2：缺 How 一节就点名 How，别的字都不打。"""
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        self.write_context("Why：不这么做会漏回执。\nWhat：骨架段与校验。\n最容易做歪的地方：\n1. 又抄一遍散文。\n")
        code, out, err = self.run_tool()
        self.assert_refused(code, out, err, "How")

    def test_empty_ring_body_is_refused_and_named(self):
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        self.write_context("Why：不这么做会漏回执。\nHow：\nWhat：骨架段与校验。\n最容易做歪的地方：\n1. 又抄一遍散文。\n")
        code, out, err = self.run_tool()
        self.assert_refused(code, out, err, "How", "正文为空")

    def test_missing_pitfall_section_is_refused(self):
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        self.write_context("Why：不这么做会漏回执。\nHow：只改工具与文档。\nWhat：骨架段与校验。\n")
        code, out, err = self.run_tool()
        self.assert_refused(code, out, err, "最容易做歪的地方")

    def test_why_as_pure_pointer_is_refused(self):
        """C2：「见 PRD」这种 Why 等于没写——机器判得出「一句自己的话都没有」。"""
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        self.write_context("Why：见 PRD\nHow：只改工具与文档。\nWhat：骨架段与校验。\n最容易做歪的地方：\n1. 又抄一遍散文。\n")
        code, out, err = self.run_tool()
        self.assert_refused(code, out, err, "Why", "指针")

    def test_why_with_a_real_sentence_passes(self):
        """不是纯指针就放行：机器不判写得好不好，那是验收会话的事。"""
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        self.write_context("Why：见 PRD 之后我判断回执这条路还会漏，所以先把消息来源收成一条命令。\n"
                           "How：只改工具与文档。\nWhat：骨架段与校验。\n最容易做歪的地方：\n1. 又抄一遍散文。\n")
        code, out, err = self.run_tool()
        self.assertEqual(0, code, err)


class Refusals(Fixture):
    def test_missing_owner_refuses_and_prints_nothing(self):
        """C1：没有 owner 就非零、stdout 为空——半条消息比没有更贵。"""
        self.add_project()
        self.make_git_root()
        self.add_ticket(owner=None)
        self.add_attempt()
        code, out, err = self.run_tool()
        self.assertEqual(2, code)
        self.assertEqual("", out, "拒绝时 stdout 一个字节都不许有")
        self.assertIn("owner", err)
        self.assertIn(TICKET, err)

    def test_ticket_without_attempt_is_refused(self):
        self.add_project()
        self.make_git_root()
        self.add_ticket(current_attempt=None)
        code, out, err = self.run_tool()
        self.assertEqual(2, code)
        self.assertEqual("", out)
        self.assertIn("claim_ticket", err)

    def test_unexpected_state_is_refused(self):
        """只有 dispatching / running 是「可以派出去」的两个状态。"""
        self.add_project()
        self.make_git_root()
        self.add_ticket(state="awaiting_review")
        self.add_attempt()
        code, out, err = self.run_tool()
        self.assertEqual(2, code)
        self.assertEqual("", out)
        self.assertIn("awaiting_review", err)

    def test_unknown_project_is_refused(self):
        """项目没登记就取不到项目根——不许猜一个目录出来。"""
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()
        code, out, err = self.run_tool()
        self.assertEqual(2, code)
        self.assertEqual("", out)
        self.assertIn(PROJECT, err)


class NonGit(Fixture):
    def test_non_git_project_root_says_repo_kind(self):
        """C1：非 git 项目根要给 `repo_kind=non_git`，不能给一条会失败的工作树命令。"""
        self.add_project()
        self.add_ticket()
        self.add_attempt()
        code, out, err = self.run_tool()
        self.assertEqual(0, code, err)
        self.assertIn("repo_kind=non_git", out)
        self.assertIn(f"python {{WORKSPACE}}/tools/start_ticket.py --ticket {TICKET}", out)
        self.assertIn("--session-id <自取>", out)
        self.assertNotIn("git worktree add", out)
        self.assertNotIn(f".worktrees/{TICKET}", out.split("开工方式：", 1)[1].split("\n", 1)[0])


class ContextPackGate(Fixture):
    """上下文包闸门：缺包 / 结构不合格 / 跨机不可读都非零且 stdout 零字节；合规包与无历史声明放行并注入。"""

    def setup_ticket(self):
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()

    def write_pack(self, text):
        self.pack_path.write_text(text, encoding="utf-8")

    def test_missing_pack_and_no_history_is_refused_with_zero_stdout(self):
        self.setup_ticket()
        code, out, err = self.run_tool(context_pack=False)
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("缺上下文包", err)
        self.assertIn("无历史", err)

    def test_missing_pack_file_is_refused_with_zero_stdout(self):
        self.setup_ticket()
        missing = self.root / "missing-pack.md"
        code, out, err = self.run_tool("--context-pack", str(missing), context_pack=False)
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("context-pack", err)
        self.assertIn("不存在", err)

    def test_pack_missing_section_is_refused_and_named(self):
        self.setup_ticket()
        self.write_pack(GOOD_PACK.replace("## 4. 反例与禁止重复的坑", "## 4. 其他说明"))
        code, out, err = self.run_tool()
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("缺节", err)
        self.assertIn("反例与禁止重复的坑", err)

    def test_pack_empty_section_is_refused(self):
        self.setup_ticket()
        broken = GOOD_PACK.replace(
            "- 2026-12-20 v1：风格花哨，用户反馈「不要搞怪」→ 已否。", ""
        )
        self.write_pack(broken)
        code, out, err = self.run_tool()
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("正文为空", err)
        self.assertIn("历史时间线", err)

    def test_pack_bare_placeholder_is_refused(self):
        self.setup_ticket()
        self.write_pack(GOOD_PACK.replace(
            "- 反例：只复制用户原话就派单，新会话不知道 v1/v2 被否原因。",
            "- 反例：<填写曾做错的什么>",
        ))
        code, out, err = self.run_tool()
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("裸占位", err)

    def test_template_table_data_rows_without_repeated_header_words_are_accepted(self):
        """按模板正常填表：表头已有「看什么 / 别学什么」，数据行不必重复表头字面词。"""
        self.setup_ticket()
        self.write_pack(GOOD_PACK.replace(
            "| 旧会话 s-1 | 看什么：用户反馈原话 | 别学什么：把四件事塞进一个会话 |",
            "| 旧会话 s-1 | 用户反馈原话 | 把四件事塞进一个会话 |",
        ))
        code, out, err = self.run_tool()
        self.assertEqual(0, code, err)
        self.assertIn("context_pack_mode：完整上下文包", out)
        self.assertIn("复述", out)

    def test_pack_reference_session_table_without_data_rows_is_refused(self):
        self.setup_ticket()
        self.write_pack(GOOD_PACK.replace(
            "| 会话 / 文件 | 看什么（值得借鉴） | 别学什么（已否做法） |\n"
            "| --- | --- | --- |\n"
            "| 旧会话 s-1 | 看什么：用户反馈原话 | 别学什么：把四件事塞进一个会话 |",
            "| 会话 / 文件 | 看什么（值得借鉴） | 别学什么（已否做法） |\n"
            "| --- | --- | --- |",
        ))
        code, out, err = self.run_tool()
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("参考会话索引", err)
        self.assertIn("表头", err)

    def test_pack_reference_session_non_table_without_watch_and_avoid_is_refused(self):
        self.setup_ticket()
        self.write_pack(GOOD_PACK.replace(
            "| 会话 / 文件 | 看什么（值得借鉴） | 别学什么（已否做法） |\n"
            "| --- | --- | --- |\n"
            "| 旧会话 s-1 | 看什么：用户反馈原话 | 别学什么：把四件事塞进一个会话 |",
            "- 旧会话 s-1：只用好看的排版。",
        ))
        code, out, err = self.run_tool()
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("参考会话索引", err)
        self.assertIn("看什么", err)
        self.assertIn("别学什么", err)

    def test_pack_reference_session_plain_none_is_allowed(self):
        self.setup_ticket()
        self.write_pack(GOOD_PACK.replace(
            "| 会话 / 文件 | 看什么（值得借鉴） | 别学什么（已否做法） |\n"
            "| --- | --- | --- |\n"
            "| 旧会话 s-1 | 看什么：用户反馈原话 | 别学什么：把四件事塞进一个会话 |",
            "无",
        ))
        code, out, err = self.run_tool()
        self.assertEqual(0, code, err)

    def test_pack_negative_section_plain_none_is_refused(self):
        """第 4 节「反例与禁止重复的坑」只写「无」不能算写出来了：非零、零输出、点名。"""
        self.setup_ticket()
        self.write_pack(GOOD_PACK.replace(
            "- 反例：只复制用户原话就派单，新会话不知道 v1/v2 被否原因。", "无"
        ))
        code, out, err = self.run_tool()
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("反例与禁止重复的坑", err)
        self.assertIn("空话", err)

    def test_pack_other_required_sections_plain_none_are_refused(self):
        self.setup_ticket()
        self.write_pack(GOOD_PACK.replace(
            "- 旧稿 v0：结构清晰，可取整体骨架。", "没有"
        ))
        code, out, err = self.run_tool()
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("正例参考", err)
        self.assertIn("空话", err)

    def test_valid_pack_is_injected_with_pointer_and_restate_requirement(self):
        self.setup_ticket()
        code, out, err = self.run_tool()
        self.assertEqual(0, code, err)
        self.assertIn("--- 上下文包（自动注入，不是协调会话手写） ---", out)
        self.assertIn(f"context_pack_path：{self.pack_path}", out)
        self.assertIn("context_pack_mode：完整上下文包", out)
        self.assertIn("复述", out)
        self.assertIn("旧坑", out)
        self.assertIn("start_ticket.py", out)
        self.assertIn("--context-pack", out)
        code, out_json, err = self.run_tool("--json")
        self.assertEqual(0, code, err)
        payload = json.loads(out_json)
        self.assertEqual("full", payload["context_pack"]["mode"])
        self.assertEqual(str(self.pack_path), payload["context_pack"]["path"])
        self.assertIn("context_pack_path", "\n".join(payload["auto_generated"]))

    def test_no_history_declaration_allows_dispatch_and_injects(self):
        self.setup_ticket()
        code, out, err = self.run_tool(
            "--no-history", "--no-history-reason",
            "本单是全新实验，没有任何旧稿、旧会话或既往尝试",
            context_pack=False,
        )
        self.assertEqual(0, code, err)
        self.assertIn("本单全新、无历史", out)
        self.assertIn("本单是全新实验", out)
        self.assertIn("复述", out)
        self.assertNotIn("context_pack_path：", out)

    def test_no_history_without_reason_is_refused(self):
        self.setup_ticket()
        code, out, err = self.run_tool("--no-history", context_pack=False)
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("no-history-reason", err)

    def test_pack_and_no_history_together_are_refused(self):
        self.setup_ticket()
        code, out, err = self.run_tool(
            "--no-history", "--no-history-reason", "误传两者"
        )
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("二选一", err)

    def test_cross_machine_local_path_only_is_refused(self):
        self.setup_ticket()
        code, out, err = self.run_tool("--cross-machine")
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("跨机派单", err)
        self.assertIn("可读", err)

    def test_cross_machine_with_url_is_allowed_and_injected(self):
        self.setup_ticket()
        url = "http://192.168.1.20:8765/context-pack.md"
        code, out, err = self.run_tool(
            "--cross-machine", "--context-pack-url", url
        )
        self.assertEqual(0, code, err)
        self.assertIn(f"context_pack_url：{url}", out)
        self.assertIn("跨机说明", out)
        self.assertIn("复述", out)

    def test_cross_machine_with_summary_is_allowed_and_injected(self):
        self.setup_ticket()
        summary = "历史：v1/v2 已否（用户说不要搞怪）；正例：旧稿 v0 骨架；反例：只复制原话就派单"
        code, out, err = self.run_tool(
            "--cross-machine", "--context-pack-summary", summary
        )
        self.assertEqual(0, code, err)
        self.assertIn(summary, out)
        self.assertIn("复述", out)

    def test_mini_pack_requires_only_five_sections(self):
        self.setup_ticket()
        mini = """# 迷你上下文包

## 1. 当前任务与用户要求

目标：小改一处。

## 2. 历史时间线与已否方向

- v1 已否：颜色太亮。

## 4. 反例与禁止重复的坑

- 反例：把亮色又贴回来。

## 7. 边界与不做

- 不改 schema。

## 8. 开工前复述要求

- 复述旧坑再动笔。
"""
        self.write_pack(mini)
        code, out, err = self.run_tool("--mini-pack")
        self.assertEqual(0, code, err)
        self.assertIn("迷你上下文包", out)
        code, out, err = self.run_tool()
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("缺节", err)
        self.assertIn("正例参考", err)


class OrchestrationGate(Fixture):
    """编排表校验与派单注入：合规表注入本任务字段，重叠/同组依赖/缺 --task 等非零且 stdout 零字节。"""

    def setup_ticket(self):
        self.add_project()
        self.make_git_root()
        self.add_ticket()
        self.add_attempt()

    def write_orchestration(self, text=ORCH_TABLE):
        path = self.root / "orchestration.md"
        path.write_text(text, encoding="utf-8")
        return path

    def test_valid_table_injects_task_fields_and_group(self):
        self.setup_ticket()
        path = self.write_orchestration()
        code, out, err = self.run_tool("--orchestration", str(path), "--task", "T1")
        self.assertEqual(0, code, err)
        self.assertIn("--- 任务编排表（自动注入，不是协调会话手写） ---", out)
        self.assertIn(f"orchestration_path：{path}", out)
        self.assertIn("orchestration_task：T1", out)
        self.assertIn("orchestration_package：制作 A 镜头字幕", out)
        self.assertIn("orchestration_group：P1", out)
        self.assertIn("orchestration_scope：`out/A/`", out)
        self.assertIn("orchestration_dependencies：无", out)
        self.assertIn("orchestration_receipt：coord-1", out)
        self.assertIn("orchestration_acceptance：逐句核对字幕与时间轴", out)
        self.assertIn("orchestration_stop：素材缺失即停并报回", out)
        self.assertIn("不越界写并行组内其他任务的冲突范围", out)
        self.assertNotIn("orchestration_task：T2", out)
        code, out_json, err = self.run_tool("--orchestration", str(path), "--task", "T1", "--json")
        self.assertEqual(0, code, err)
        payload = json.loads(out_json)
        self.assertEqual("table", payload["orchestration"]["mode"])
        self.assertEqual("T1", payload["orchestration"]["task"]["task_id"])
        self.assertIn("orchestration_path", "\n".join(payload["auto_generated"]))

    def test_missing_task_id_is_refused_with_zero_stdout(self):
        self.setup_ticket()
        path = self.write_orchestration()
        code, out, err = self.run_tool("--orchestration", str(path))
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("--task", err)

    def test_unknown_task_id_is_refused_with_zero_stdout(self):
        self.setup_ticket()
        path = self.write_orchestration()
        code, out, err = self.run_tool("--orchestration", str(path), "--task", "T9")
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("T9", err)
        self.assertIn("T1", err)

    def test_parallel_scope_overlap_is_refused_with_zero_stdout(self):
        self.setup_ticket()
        bad = ORCH_TABLE.replace("| 制作 B 镜头字幕 | context-pack.md | `out/B/` |",
                                 "| 制作 B 镜头字幕 | context-pack.md | `out/A/sub.srt` |")
        path = self.write_orchestration(bad)
        code, out, err = self.run_tool("--orchestration", str(path), "--task", "T1")
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("写域/产物重叠", err)
        self.assertIn("并行组 P1", err)
        self.assertIn("T1", err)
        self.assertIn("T2", err)

    def test_parallel_group_dependency_is_refused_with_zero_stdout(self):
        self.setup_ticket()
        bad = ORCH_TABLE.replace("| `out/B/` | 无 | P1 |", "| `out/B/` | T1 | P1 |")
        path = self.write_orchestration(bad)
        code, out, err = self.run_tool("--orchestration", str(path), "--task", "T2")
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("并行组 P1 内存在依赖关系", err)
        self.assertIn("T1", err)
        self.assertIn("T2", err)

    def test_missing_field_and_placeholder_are_refused_with_zero_stdout(self):
        self.setup_ticket()
        bad = ORCH_TABLE.replace("| 逐句核对字幕与时间轴 | 素材缺失即停并报回 | 待派发 |",
                                 "|  | 素材缺失即停并报回 | 待派发 |", 1)
        path = self.write_orchestration(bad)
        code, out, err = self.run_tool("--orchestration", str(path), "--task", "T1")
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("验收标准", err)
        bad2 = ORCH_TABLE.replace("逐句核对字幕与时间轴", "<待填验收>", 1)
        self.write_orchestration(bad2)
        code, out, err = self.run_tool("--orchestration", str(path), "--task", "T1")
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("裸占位", err)

    def test_single_task_declaration_is_allowed_and_injected(self):
        self.setup_ticket()
        declaration = "单任务串行声明：本单只有一条任务（年会开场片渲染），无并行依赖，无并行组；该任务串行执行。"
        code, out, err = self.run_tool("--single-task-declaration", declaration)
        self.assertEqual(0, code, err)
        self.assertIn("orchestration_mode：单任务串行声明", out)
        self.assertIn(declaration, out)
        self.assertIn("按单任务串行执行", out)
        code, out_json, err = self.run_tool("--single-task-declaration", declaration, "--json")
        self.assertEqual(0, code, err)
        self.assertEqual("single", json.loads(out_json)["orchestration"]["mode"])

    def test_invalid_single_task_declaration_is_refused(self):
        self.setup_ticket()
        code, out, err = self.run_tool("--single-task-declaration", "只有一条")
        self.assertEqual(2, code, err)
        self.assertEqual("", out)
        self.assertIn("单任务", err)

    def test_no_orchestration_arguments_keep_old_path(self):
        self.setup_ticket()
        code, out, err = self.run_tool()
        self.assertEqual(0, code, err)
        self.assertNotIn("--- 任务编排表（自动注入，不是协调会话手写） ---", out)
        code, out_json, err = self.run_tool("--json")
        self.assertEqual(0, code, err)
        self.assertIsNone(json.loads(out_json)["orchestration"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

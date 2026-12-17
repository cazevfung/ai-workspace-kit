#!/usr/bin/env python
"""`tools/start_ticket.py` 的用例：一条命令完成核对、绑定、工作树与打印。

夹具用临时副本库与临时 git 仓库：绝不碰真实中心库，也不在主检出里建 worktree。
覆盖：

- `StartSuccess`：合法 dispatching 单绑定成功且 `.worktrees/<单号>` 与 `ticket/<单号>`
  分支存在；输出含 criteria、prd_refs 定义行原文（不认正文顺带提到）与绝对路径回执命令；
  重复运行幂等（绑定不变、不新建第二棵树）；已有正确工作树时复用。
- `Refusals`：工单/尝试状态不对、已绑别的会话、工作树/分支冲突时非零退出且库状态不变，
  输出写清做到哪一步；bind 失败也不留半截业务行。
- `NonGit`：项目根不是 git 仓库时不崩溃、明确打印 `non_git`，仍完成绑定与打印。

跑法：

    python tools/test_start_ticket.py     # 单独跑，用例名逐条打印
    python tools/run_tests.py             # 随主线套件跑
"""
import contextlib
import io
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

import start_ticket
from task_center import Center

PROJECT_ID = "ai-workspace"
PRD_PATH = "PRD/PRD-001-Cindy会话工作体系.md"
PRD_CONTENT = """# PRD-001：测试用需求文档

版本：0.13

## 12. 验收标准

| AC19 | `start_ticket.py` 表格定义行原文 | 待验证 | 反例：跳过 bind 仍返回 0 |
| AC18 | 占位 | 待验证 | 占位 |

### R01 某项需求
这是 R01 定义标题下的原文第一行。

## 附录
正文里顺带提到 PRD-001#AC19 不算定义行。
"""

BRIEF_CONTENT = """# 方案简报：启动注入测试

## 1. 用户原话与真实目标

启动目标：start_ticket 传 --brief 时打印简报路径与两节原文。

## 2. 现状事实与证据

现状：start_ticket 目前只打印 criteria 与 prd_refs。

## 3. 备选方案与取舍

选方案 A：在绑定前校验并打印。

## 4. 边界与不做什么、风险

边界：不改库与工作树规则。

## 5. 执行包与顺序

### 本轮承诺包

| 包名 | 对应结果与成功判据 | 写域 | 依赖 | 为什么不并入现有包 / 为什么现在做 |
| --- | --- | --- | --- | --- |
| E1 | 输出含路径与 §1/§5 | tools/start_ticket.py | 无 | 无同写域包可并入，规则前提必须现在做 |

### 候选（不建单）

- 候选：以后扩展启动打印到其它项目｜等本轮承诺包完成后再对账

## 6. 未决与默认值

默认：不传 --brief 时行为不变。
"""

BRIEF_COMMIT_BLOCK = """### 本轮承诺包

| 包名 | 对应结果与成功判据 | 写域 | 依赖 | 为什么不并入现有包 / 为什么现在做 |
| --- | --- | --- | --- | --- |
| E1 | 输出含路径与 §1/§5 | tools/start_ticket.py | 无 | 无同写域包可并入，规则前提必须现在做 |

### 候选（不建单）

- 候选：以后扩展启动打印到其它项目｜等本轮承诺包完成后再对账
"""

CRITERIA = [
    {"id": "C1", "text": "命令：`python tools/test_start_ticket.py` 退出 0 且输出含 OK"},
    {"id": "C2", "text": "判断类：当前尝试已绑定到传入 session；反例：跳过 bind 仍返回 0"},
]

COORDINATOR = "coordinator-1"
EXECUTOR = "executor-1"
OTHER = "other-session-1"


class Fixture(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.db_path = self.root / "task-center.sqlite3"
        self.center = Center(self.db_path)
        self.counter = 0
        self.ok("init")

    # ---- 夹具

    def ok(self, operation, payload=None):
        self.counter += 1
        result = self.center.execute(operation, payload or {}, f"start-ticket-fx-{self.counter}")
        self.assertTrue(result["ok"], result)
        return result["result"]

    def make_project(self, git=True):
        project = self.root / ("project" if git else "project-nogit")
        project.mkdir()
        prd_file = project / PRD_PATH
        prd_file.parent.mkdir(parents=True)
        prd_file.write_text(PRD_CONTENT, encoding="utf-8")
        if git:
            subprocess.run(["git", "init", "-q", str(project)], check=True, capture_output=True)
            subprocess.run(
                ["git", "-C", str(project), "symbolic-ref", "HEAD", "refs/heads/master"],
                check=True, capture_output=True,
            )
            subprocess.run(["git", "-C", str(project), "add", "-A"], check=True, capture_output=True)
            subprocess.run(
                [
                    "git", "-C", str(project),
                    "-c", "user.email=test@example.com", "-c", "user.name=Test",
                    "commit", "-q", "-m", "init",
                ],
                check=True, capture_output=True,
            )
        self.ok("register_project", {"project_id": PROJECT_ID, "name": "测试项目", "root": str(project)})
        return project

    def make_ticket(self, git=True, prd_refs=("PRD-001#AC19", "PRD-001#R01")):
        project = self.make_project(git=git)
        created = self.ok("create_ticket", {
            "project_id": PROJECT_ID,
            "title": "启动命令测试单",
            "deliverable": "一条命令完成启动四步",
            "prd_path": PRD_PATH,
            "criteria": CRITERIA,
            "prd_refs": list(prd_refs),
        })
        ticket_id = created["id"]
        claim = self.ok("claim_ticket", {
            "project_id": PROJECT_ID,
            "ticket_id": ticket_id,
            "expected_revision": 1,
            "coordinator_session_id": COORDINATOR,
        })
        self.ticket_id = ticket_id
        self.attempt_id = claim["attempt_id"]
        self.project = project
        return ticket_id, claim["attempt_id"], project

    # ---- 观察与断言

    def run_start(self, session_id=EXECUTOR, db_path=None, brief_path=None):
        out, err = io.StringIO(), io.StringIO()
        argv = [
            "--ticket", self.ticket_id,
            "--session-id", session_id,
            "--db", str(db_path or self.db_path),
        ]
        if brief_path is not None:
            argv += ["--brief", str(brief_path)]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = start_ticket.main(argv)
        return code, out.getvalue(), err.getvalue()

    def snapshot(self):
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            ticket = dict(conn.execute(
                "SELECT state, current_attempt, revision, criteria_version FROM tickets WHERE id=?",
                (self.ticket_id,),
            ).fetchone())
            attempts = [
                dict(row)
                for row in conn.execute(
                    "SELECT id, state, session_id FROM attempts WHERE ticket_id=? ORDER BY rowid",
                    (self.ticket_id,),
                )
            ]
            events = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            requests = conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
            return {"ticket": ticket, "attempts": attempts, "events": events, "requests": requests}
        finally:
            conn.close()

    def db_state(self):
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            ticket = dict(conn.execute(
                "SELECT state, current_attempt FROM tickets WHERE id=?", (self.ticket_id,)
            ).fetchone())
            attempt = dict(conn.execute(
                "SELECT id, state, session_id FROM attempts WHERE id=?", (self.attempt_id,)
            ).fetchone())
            return ticket, attempt
        finally:
            conn.close()

    def worktree_paths(self, project):
        run = subprocess.run(
            ["git", "-C", str(project), "worktree", "list", "--porcelain"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(0, run.returncode, run.stderr)
        paths = []
        for line in run.stdout.splitlines():
            if line.startswith("worktree "):
                paths.append(line[len("worktree "):].strip())
        return paths

    def branch_exists(self, project, branch):
        run = subprocess.run(
            ["git", "-C", str(project), "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
            capture_output=True,
        )
        return run.returncode == 0

    def bind_events(self):
        conn = sqlite3.connect(str(self.db_path))
        try:
            return conn.execute(
                "SELECT COUNT(*) FROM events WHERE operation='bind_session'"
            ).fetchone()[0]
        finally:
            conn.close()


class StartSuccess(Fixture):
    def test_valid_ticket_binds_creates_worktree_and_prints_required_output(self):
        ticket_id, attempt_id, project = self.make_ticket(git=True)
        code, out, err = self.run_start(EXECUTOR)
        self.assertEqual(0, code, f"stdout={out}\nstderr={err}")

        ticket, attempt = self.db_state()
        self.assertEqual("running", ticket["state"])
        self.assertEqual("running", attempt["state"])
        self.assertEqual(EXECUTOR, attempt["session_id"])
        self.assertEqual(attempt_id, ticket["current_attempt"])

        worktree = project / ".worktrees" / ticket_id
        self.assertTrue(worktree.is_dir(), "工作树目录不存在")
        self.assertTrue(self.branch_exists(project, f"ticket/{ticket_id}"), "分支未创建")
        head = subprocess.run(
            ["git", "-C", str(worktree), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
        ).stdout.strip()
        self.assertEqual(f"ticket/{ticket_id}", head)

        self.assertIn("C1", out)
        self.assertIn(CRITERIA[0]["text"], out)
        self.assertIn(CRITERIA[1]["text"], out)
        self.assertIn("| AC19 | `start_ticket.py` 表格定义行原文", out)
        self.assertIn("这是 R01 定义标题下的原文第一行。", out)
        self.assertNotIn("正文里顺带提到", out, "正文里顺带提到的引用不该被当成定义行")
        self.assertIn(
            "python {{WORKSPACE}}/tools/receipt_payload.py --ticket " + ticket_id, out
        )
        self.assertIn("② 绑定会话", out)
        self.assertIn("③ 工作树", out)
        self.assertIn("④ criteria", out)
        self.assertIn("回问提示：", out)
        self.assertIn("send_to_session", out)
        self.assertIn("ask_ticket", out)
        self.assertIn("running", out)

    def test_repeat_run_is_idempotent(self):
        ticket_id, _, project = self.make_ticket(git=True)
        code1, out1, err1 = self.run_start(EXECUTOR)
        self.assertEqual(0, code1, f"stdout={out1}\nstderr={err1}")
        before = self.db_state()
        worktrees_before = self.worktree_paths(project)
        bind_events_before = self.bind_events()
        snapshot_before = self.snapshot()

        code2, out2, err2 = self.run_start(EXECUTOR)
        self.assertEqual(0, code2, f"stdout={out2}\nstderr={err2}")
        after = self.db_state()
        self.assertEqual(before, after, "重复运行不应改变绑定或状态")
        self.assertEqual(worktrees_before, self.worktree_paths(project), "重复运行不应建出第二个工作树")
        self.assertEqual(bind_events_before, self.bind_events(), "重复运行不应再调 bind_session")
        self.assertEqual(snapshot_before, self.snapshot(), "重复运行应零数据库写入")
        self.assertIn("幂等", out2)
        self.assertIn("复用", out2)
        self.assertEqual(2, len(self.worktree_paths(project)), "应只有主检出 + 一个工单工作树")

    def test_existing_correct_worktree_is_reused(self):
        ticket_id, _, project = self.make_ticket(git=True)
        subprocess.run(
            ["git", "-C", str(project), "worktree", "add", f".worktrees/{ticket_id}",
             "-b", f"ticket/{ticket_id}", "master"],
            check=True, capture_output=True,
        )
        before = self.worktree_paths(project)
        code, out, err = self.run_start(EXECUTOR)
        self.assertEqual(0, code, f"stdout={out}\nstderr={err}")
        self.assertEqual(before, self.worktree_paths(project))
        self.assertIn("复用已有工作树", out)
        _, attempt = self.db_state()
        self.assertEqual(EXECUTOR, attempt["session_id"])


class BriefOption(Fixture):
    def test_brief_prints_path_and_sections_one_and_five(self):
        ticket_id, _, _ = self.make_ticket(git=True)
        brief = self.root / "brief.md"
        brief.write_text(BRIEF_CONTENT, encoding="utf-8")
        code, out, err = self.run_start(EXECUTOR, brief_path=brief)
        self.assertEqual(0, code, f"stdout={out}\nstderr={err}")
        self.assertIn(f"方案简报：{brief}", out)
        self.assertIn("## 1. 用户原话与真实目标", out)
        self.assertIn("启动目标：start_ticket 传 --brief 时打印简报路径与两节原文。", out)
        self.assertIn("## 5. 执行包与顺序", out)
        self.assertIn("| E1 | 输出含路径与 §1/§5 | tools/start_ticket.py | 无 | 无同写域包可并入，规则前提必须现在做 |", out)
        ticket, attempt = self.db_state()
        self.assertEqual("running", ticket["state"])
        self.assertEqual(EXECUTOR, attempt["session_id"])

    def test_missing_brief_refuses_before_bind_and_creates_no_worktree(self):
        ticket_id, _, project = self.make_ticket(git=True)
        before = self.snapshot()
        missing = self.root / "missing-brief.md"
        code, out, err = self.run_start(EXECUTOR, brief_path=missing)
        self.assertNotEqual(0, code)
        self.assertIn("missing-brief.md", out + err)
        self.assertIn("已核对工单，未绑定", out + err)
        self.assertEqual(before, self.snapshot(), "brief 不合格时库不应有任何改动")
        self.assertFalse((project / ".worktrees" / ticket_id).exists())

    def test_bad_brief_refuses_before_bind_and_leaves_state(self):
        ticket_id, _, project = self.make_ticket(git=True)
        brief = self.root / "brief.md"
        brief.write_text(BRIEF_CONTENT.replace(
            BRIEF_COMMIT_BLOCK,
            "这一节只写说明，没有承诺包也没有候选。",
        ), encoding="utf-8")
        before = self.snapshot()
        code, out, err = self.run_start(EXECUTOR, brief_path=brief)
        self.assertNotEqual(0, code)
        self.assertIn("不合格", out + err)
        self.assertIn("执行包与顺序", out + err)
        self.assertNotIn("方案简报：", out)
        self.assertEqual(before, self.snapshot(), "brief 不合格时库不应有任何改动")
        self.assertFalse((project / ".worktrees" / ticket_id).exists())

    def test_legacy_and_invalid_two_state_briefs_refused_before_bind(self):
        legacy = """| 包名 | 对应结果与成功判据 | 写域 | 依赖 |
| --- | --- | --- | --- |
| E1 | 输出含路径与 §1/§5 | tools/start_ticket.py | 无 |
"""
        variants = {
            "legacy_single_table": (
                BRIEF_CONTENT.replace(BRIEF_COMMIT_BLOCK, legacy),
                ("本轮承诺包", "候选", "旧版单筒"),
            ),
            "missing_candidate": (
                BRIEF_CONTENT.replace(
                    "### 候选（不建单）\n\n- 候选：以后扩展启动打印到其它项目｜等本轮承诺包完成后再对账\n",
                    "",
                ),
                ("候选",),
            ),
            "over_limit": (
                BRIEF_CONTENT.replace(
                    "| E1 | 输出含路径与 §1/§5 | tools/start_ticket.py | 无 | 无同写域包可并入，规则前提必须现在做 |",
                    "| E1 | 输出含路径与 §1/§5 | tools/start_ticket.py | 无 | 无同写域包可并入，规则前提必须现在做 |\n"
                    "| E2 | 测试全绿 | tools/test_start_ticket.py | E1 | 验证闸门必须现在做 |\n"
                    "| E3 | 额外包 | tools/other.py | E2 | 超过上限应失败 |",
                ),
                ("超限", "最多 2"),
            ),
            "missing_why": (
                BRIEF_CONTENT.replace(
                    "| E1 | 输出含路径与 §1/§5 | tools/start_ticket.py | 无 | 无同写域包可并入，规则前提必须现在做 |",
                    "| E1 | 输出含路径与 §1/§5 | tools/start_ticket.py | 无 |  |",
                ),
                ("为什么",),
            ),
        }
        ticket_id, _, project = self.make_ticket(git=True)
        brief = self.root / "brief.md"
        for name, (text, needles) in variants.items():
            with self.subTest(variant=name):
                brief.write_text(text, encoding="utf-8")
                before = self.snapshot()
                code, out, err = self.run_start(EXECUTOR, brief_path=brief)
                self.assertNotEqual(0, code, f"{name} 应被拒绝")
                self.assertIn("不合格", out + err)
                self.assertNotIn("方案简报：", out)
                for needle in needles:
                    self.assertIn(needle, out + err)
                self.assertEqual(before, self.snapshot(), f"{name} 不应改库")
                self.assertFalse((project / ".worktrees" / ticket_id).exists())


class ReturnHint(Fixture):
    def test_output_includes_owner_and_return_hint(self):
        ticket_id, _, _ = self.make_ticket(git=True)
        code, out, err = self.run_start(EXECUTOR)
        self.assertEqual(0, code, f"stdout={out}\nstderr={err}")
        hint_lines = [line for line in out.splitlines() if line.startswith("回问提示：")]
        self.assertEqual(1, len(hint_lines), out)
        hint = hint_lines[0]
        self.assertIn(COORDINATOR, hint)
        self.assertIn("send_to_session", hint)
        self.assertIn("ask_ticket", hint)
        self.assertIn("answer_ticket", hint)
        self.assertIn("running", hint)

    def test_failed_start_does_not_print_hint_or_change_state(self):
        ticket_id, attempt_id, project = self.make_ticket(git=True)
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute("UPDATE tickets SET state='awaiting_review' WHERE id=?", (ticket_id,))
            conn.commit()
        finally:
            conn.close()
        before = self.snapshot()
        code, out, err = self.run_start(EXECUTOR)
        self.assertNotEqual(0, code)
        self.assertNotIn("回问提示：", out)
        self.assertEqual(before, self.snapshot())
        self.assertFalse((project / ".worktrees" / ticket_id).exists())


class Refusals(Fixture):
    def test_wrong_ticket_state_refuses_and_leaves_db_unchanged(self):
        ticket_id, _, project = self.make_ticket(git=True)
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute("UPDATE tickets SET state='awaiting_review' WHERE id=?", (ticket_id,))
            conn.commit()
        finally:
            conn.close()
        before = self.snapshot()
        code, out, err = self.run_start(EXECUTOR)
        self.assertNotEqual(0, code)
        self.assertIn("awaiting_review", out + err)
        self.assertIn("已核对工单，未绑定", out + err)
        self.assertEqual(before, self.snapshot(), "状态不对时库不应有任何改动")
        self.assertFalse((project / ".worktrees" / ticket_id).exists())

    def test_wrong_attempt_state_refuses_and_leaves_db_unchanged(self):
        ticket_id, attempt_id, _ = self.make_ticket(git=True)
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.execute("UPDATE attempts SET state='submitted' WHERE id=?", (attempt_id,))
            conn.commit()
        finally:
            conn.close()
        before = self.snapshot()
        code, out, err = self.run_start(EXECUTOR)
        self.assertNotEqual(0, code)
        self.assertIn("submitted", out + err)
        self.assertIn("已核对工单，未绑定", out + err)
        self.assertEqual(before, self.snapshot())

    def test_attempt_bound_to_other_session_refuses(self):
        ticket_id, attempt_id, _ = self.make_ticket(git=True)
        self.ok("bind_session", {
            "project_id": PROJECT_ID,
            "ticket_id": ticket_id,
            "attempt_id": attempt_id,
            "session_id": OTHER,
            "project_root": str(self.project),
        })
        before = self.snapshot()
        code, out, err = self.run_start(EXECUTOR)
        self.assertNotEqual(0, code)
        self.assertIn("其他会话" if "其他会话" in out + err else OTHER, out + err)
        self.assertIn("已核对工单，未绑定", out + err)
        self.assertEqual(before, self.snapshot())

    def test_worktree_directory_conflict_refuses_before_bind(self):
        ticket_id, _, project = self.make_ticket(git=True)
        (project / ".worktrees" / ticket_id).mkdir(parents=True)
        before = self.snapshot()
        code, out, err = self.run_start(EXECUTOR)
        self.assertNotEqual(0, code)
        self.assertIn("工作树冲突", out + err)
        self.assertIn("已核对工单，未绑定", out + err)
        self.assertEqual(before, self.snapshot(), "前置检查失败应在 bind 之前，库零改动")

    def test_branch_without_worktree_conflict_refuses_before_bind(self):
        ticket_id, _, project = self.make_ticket(git=True)
        subprocess.run(
            ["git", "-C", str(project), "branch", f"ticket/{ticket_id}", "master"],
            check=True, capture_output=True,
        )
        before = self.snapshot()
        code, out, err = self.run_start(EXECUTOR)
        self.assertNotEqual(0, code)
        self.assertIn("工作树冲突", out + err)
        self.assertIn("已核对工单，未绑定", out + err)
        self.assertEqual(before, self.snapshot())

    def test_bind_failure_leaves_ticket_and_attempt_unchanged(self):
        ticket_id, _, project = self.make_ticket(git=True)
        code, out, err = self.run_start(COORDINATOR)  # SELF_DISPATCH
        self.assertNotEqual(0, code)
        ticket, attempt = self.db_state()
        self.assertEqual("dispatching", ticket["state"])
        self.assertEqual("dispatching", attempt["state"])
        self.assertIsNone(attempt["session_id"])
        self.assertFalse((project / ".worktrees" / ticket_id).exists())
        self.assertIn("SELF_DISPATCH", out + err)


class NonGit(Fixture):
    def test_non_git_project_root_prints_non_git_and_still_binds(self):
        ticket_id, attempt_id, project = self.make_ticket(git=False)
        code, out, err = self.run_start(EXECUTOR)
        self.assertEqual(0, code, f"stdout={out}\nstderr={err}")
        self.assertIn("non_git", out)
        self.assertNotIn("Traceback", err)
        self.assertFalse((project / ".worktrees" / ticket_id).exists())
        ticket, attempt = self.db_state()
        self.assertEqual("running", ticket["state"])
        self.assertEqual(attempt_id, attempt["id"])
        self.assertEqual(EXECUTOR, attempt["session_id"])
        self.assertIn("C1", out)
        self.assertIn("| AC19 | `start_ticket.py` 表格定义行原文", out)
        self.assertIn(
            "python {{WORKSPACE}}/tools/receipt_payload.py --ticket " + ticket_id, out
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)

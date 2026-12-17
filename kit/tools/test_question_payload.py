#!/usr/bin/env python
"""`tools/question_payload.py` 的用例：一段能直接复制的回问 args，加几条必须拒绝的路。

判据只看 stdout 里的 `send_to_session` 段、退出码与 stderr 原因；不看实现细节。
覆盖：成功打印 args（target_session_id=owner、message 含工单号/执行会话 id/问题正文/
回复提示）、`--question` 与 `--question-file` 两种输入、owner 缺省回退 coordinator、
空问题/缺文件/空文件/不存在工单/缺 owner/缺执行会话非零且 stdout 不含 args、
只读不写库、`--help` 退出 0。

跑法：

    python tools/test_question_payload.py     # 单独跑，用例名逐条打印
    python tools/run_tests.py                 # 随主线套件跑
"""
import contextlib
import hashlib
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

import question_payload

from task_center.db import SCHEMA_VERSION

PROJECT = "ai-workspace"
COORDINATOR = "74fb606a-24bd-42d9-b464-2092f364ca7c"
EXECUTOR = "570c9a6e-4b62-4bb2-a1a1-9f11d4130cdc"
OWNER = "9a1f00wner-1111-2222-3333-444455556666"
ATTEMPT = "b98bb61c-f569-4d45-9d3c-5a90164375f7"
TICKET = "AW-111"
QUESTION = "接口口径选 A 还是 B？A 是复用旧字段，B 是新增字段；建议 A，因为改动最小。"


def create_db(path):
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE tickets (
            id TEXT PRIMARY KEY, project_id TEXT, title TEXT, deliverable TEXT,
            prd_path TEXT, prd_sha256 TEXT, criteria TEXT, revision INTEGER,
            criteria_version INTEGER, state TEXT, current_attempt TEXT,
            created_at TEXT, batch_id TEXT, owner_session_id TEXT
        );
        CREATE TABLE attempts (
            id TEXT PRIMARY KEY, ticket_id TEXT, revision INTEGER, prd_path TEXT,
            prd_sha256 TEXT, state TEXT, session_id TEXT, created_at TEXT,
            coordinator_session_id TEXT, coordinator_workdir TEXT,
            criteria_version INTEGER, batch_key TEXT
        );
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
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.db_path = self.root / "task-center.sqlite3"
        self.conn = create_db(self.db_path)
        self.addCleanup(self._close)

    def _close(self):
        try:
            self.conn.close()
        except sqlite3.Error:
            pass

    def add_ticket(self, ticket_id=TICKET, state="running", current_attempt=ATTEMPT,
                   project_id=PROJECT, owner=OWNER):
        self.conn.execute(
            "INSERT INTO tickets (id, project_id, title, deliverable, prd_path,"
            " prd_sha256, criteria, revision, criteria_version, state,"
            " current_attempt, created_at, batch_id, owner_session_id)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ticket_id, project_id, f"{ticket_id} 的标题", "交付物",
             "PRD/PRD-001-Cindy会话工作体系.md", "a" * 64, "[]", 1, 1, state,
             current_attempt, "2026-11-22T00:00:00+00:00", None, owner),
        )

    def add_attempt(self, attempt_id=ATTEMPT, ticket_id=TICKET,
                    coordinator=COORDINATOR, state="running", session=EXECUTOR):
        self.conn.execute(
            "INSERT INTO attempts (id, ticket_id, revision, prd_path, prd_sha256,"
            " state, session_id, created_at, coordinator_session_id,"
            " coordinator_workdir, criteria_version, batch_key)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (attempt_id, ticket_id, 1, "PRD/PRD-001-Cindy会话工作体系.md", "a" * 64,
             state, session, "2026-11-22T00:00:00+00:00", coordinator,
             "{{WORKSPACE}}", 1, None),
        )

    def run_tool(self, *extra, ticket=TICKET):
        argv = ["--ticket", ticket, "--db", str(self.db_path), *extra]
        out, err = io.StringIO(), io.StringIO()
        self.conn.commit()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = question_payload.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    @staticmethod
    def send_args(stdout):
        lines = stdout.splitlines()
        marker = "--- send_to_session ---"
        if marker not in lines:
            raise AssertionError("输出里没有 send_to_session 那一段")
        start = lines.index(marker) + 1
        body = []
        for line in lines[start:]:
            if line.startswith("--- ") and line.endswith(" ---"):
                break
            body.append(line)
        return json.loads("\n".join(body).strip())


class PrintPayload(Fixture):
    def test_prints_complete_args_with_owner_executor_and_question(self):
        self.add_ticket()
        self.add_attempt()
        code, out, err = self.run_tool("--question", QUESTION)
        self.assertEqual(0, code, err)
        args = self.send_args(out)
        self.assertEqual({"message", "target_session_id"}, set(args))
        self.assertEqual(OWNER, args["target_session_id"])
        message = args["message"]
        self.assertIn(TICKET, message)
        self.assertIn(EXECUTOR, message)
        self.assertIn(QUESTION, message)
        self.assertIn("回复本执行会话", message)
        self.assertIn(EXECUTOR, message.split("回复本执行会话", 1)[1][:80])

    def test_question_file_utf8_input(self):
        self.add_ticket()
        self.add_attempt()
        qfile = self.root / "question.md"
        qfile.write_text("从文件读取的问题：选 A 还是 B？\n第二行：建议默认 A。", encoding="utf-8-sig")
        code, out, err = self.run_tool("--question-file", str(qfile))
        self.assertEqual(0, code, err)
        args = self.send_args(out)
        self.assertIn("从文件读取的问题：选 A 还是 B？", args["message"])
        self.assertIn("建议默认 A。", args["message"])

    def test_owner_falls_back_to_coordinator_when_missing(self):
        self.add_ticket(owner=None)
        self.add_attempt(coordinator=COORDINATOR)
        code, out, err = self.run_tool("--question", QUESTION)
        self.assertEqual(0, code, err)
        self.assertEqual(COORDINATOR, self.send_args(out)["target_session_id"])


class Refusals(Fixture):
    def assert_refused(self, code, out, err, *needles):
        self.assertEqual(2, code, err)
        self.assertNotIn("send_to_session", out, "拒绝时 stdout 不许打印 args")
        self.assertNotIn("target_session_id", out, "拒绝时 stdout 不许打印 args")
        for needle in needles:
            self.assertIn(needle, err)

    def test_missing_owner_and_coordinator_refuses(self):
        self.add_ticket(owner=None)
        self.add_attempt(coordinator=None)
        code, out, err = self.run_tool("--question", QUESTION)
        self.assert_refused(code, out, err, "owner")

    def test_missing_executor_session_refuses(self):
        self.add_ticket()
        self.add_attempt(session=None)
        code, out, err = self.run_tool("--question", QUESTION)
        self.assert_refused(code, out, err, "执行会话")

    def test_empty_question_refuses(self):
        self.add_ticket()
        self.add_attempt()
        code, out, err = self.run_tool("--question", "   ")
        self.assert_refused(code, out, err, "问题为空")
        code2, out2, err2 = self.run_tool()
        self.assert_refused(code2, out2, err2, "问题为空")

    def test_missing_question_file_refuses(self):
        self.add_ticket()
        self.add_attempt()
        missing = self.root / "no-such-question.md"
        code, out, err = self.run_tool("--question-file", str(missing))
        self.assert_refused(code, out, err, "no-such-question.md", "不存在")

    def test_empty_question_file_refuses(self):
        self.add_ticket()
        self.add_attempt()
        qfile = self.root / "empty.md"
        qfile.write_text("  \n\n", encoding="utf-8")
        code, out, err = self.run_tool("--question-file", str(qfile))
        self.assert_refused(code, out, err, "为空")

    def test_unknown_ticket_refuses(self):
        self.add_ticket()
        self.add_attempt()
        code, out, err = self.run_tool("--question", QUESTION, ticket="AW-999")
        self.assert_refused(code, out, err, "AW-999", "不存在")


class ReadOnlyAndHelp(Fixture):
    def test_db_is_not_written(self):
        self.add_ticket()
        self.add_attempt()
        self.conn.commit()
        before = hashlib.sha256(self.db_path.read_bytes()).hexdigest()
        side_before = sorted(p.name for p in self.root.iterdir())
        code, out, err = self.run_tool("--question", QUESTION)
        self.assertEqual(0, code, err)
        after = hashlib.sha256(self.db_path.read_bytes()).hexdigest()
        side_after = sorted(p.name for p in self.root.iterdir())
        self.assertEqual(before, after, "只读工具不应改写数据库字节")
        self.assertEqual(side_before, side_after, "只读工具不应在库旁新建文件")

    def test_help_exits_zero(self):
        proc = subprocess.run(
            [sys.executable, str(TOOLS / "question_payload.py"), "--help"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(0, proc.returncode, proc.stdout + proc.stderr)
        self.assertIn("--ticket", proc.stdout)
        self.assertIn("--question", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)

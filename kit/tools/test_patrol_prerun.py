#!/usr/bin/env python
"""`tools/patrol_prerun.py` 的对拍用例：同现场与原始命令 WAIT/dispatch 逐项一致。

为什么要有这一组：PRD-018 R5 定了「pre-run 只汇总、不替代判定」，AC02 要求在同一现场
快照上 `idle_watch.py` 与 pre-run 汇总的 WAIT 集合与退出码逐项一致（diff 为空），且
pre-run 失败时自动退回原路径。判据只比产出（WAIT 集合、dispatch 签名、退出码、
是否回退、是否只读），不比实现细节。

夹具是临时 sqlite：会话库只造工具真读的列（sessions / messages / 队列表），工单库
按 `task_center.db.SCHEMA_VERSION` 造完整表，时间戳相对当前时刻往前推，避免用例过期。
"""
import contextlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
if str(TOOLS.parent) not in sys.path:
    sys.path.insert(0, str(TOOLS.parent))

import idle_watch  # noqa: E402
import next_action  # noqa: E402
import patrol_prerun  # noqa: E402
from task_center.db import SCHEMA_VERSION  # noqa: E402

PROJECT = "ai-workspace"
WORKDIR = "{{WORKSPACE}}"
CRITERIA_ONE = [{"id": "C1", "text": "含 `python tools/run_tests.py` 且退出码 0"}]
SHA = "0123456789abcdef0123456789abcdef01234567"
BASE_SHA = "89abcdef0123456789abcdef0123456789abcdef"


def text(value):
    return json.dumps({"text": value}, ensure_ascii=False)


def minutes_ago_ms(minutes: float, now_ms: int) -> int:
    return int(now_ms - minutes * 60000)


def owner_meta():
    return json.dumps({"sourceDevice": {"deviceId": "x", "platform": "desktop"}})


def create_sessions_db(path: Path, *, queue_table=True):
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE sessions (
            id TEXT PRIMARY KEY, title TEXT, working_dir TEXT, status TEXT,
            hidden_at INTEGER, source TEXT, created_at INTEGER,
            last_activity_at INTEGER, user_send_at INTEGER,
            active_turn_started_at INTEGER, last_turn_ended_at INTEGER
        );
        CREATE TABLE messages (
            id TEXT PRIMARY KEY, session_id TEXT, role TEXT, content TEXT,
            created_at INTEGER, agent_meta TEXT, rewind_at INTEGER
        );
        """
    )
    if queue_table:
        conn.execute(
            "CREATE TABLE agent_input_queue_snapshots ("
            "session_id TEXT PRIMARY KEY, payload TEXT NOT NULL,"
            " updated_at INTEGER NOT NULL)"
        )
    conn.commit()
    return conn


def create_ticket_db(path: Path, root: str):
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT, root TEXT);
        CREATE TABLE tickets (
            id TEXT PRIMARY KEY, project_id TEXT, title TEXT, deliverable TEXT,
            prd_path TEXT, prd_sha256 TEXT, criteria TEXT, revision INTEGER,
            criteria_version INTEGER, state TEXT, current_attempt TEXT,
            created_at TEXT, batch_id TEXT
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
        CREATE TABLE reviews (
            id TEXT PRIMARY KEY, submission_id TEXT, reviewer_session_id TEXT,
            verdict TEXT, created_at TEXT
        );
        CREATE TABLE merges (
            id TEXT PRIMARY KEY, ticket_id TEXT, commit_sha TEXT, target_branch TEXT,
            tests TEXT, created_at TEXT, reviewed_sha TEXT
        );
        CREATE TABLE notices (
            id TEXT PRIMARY KEY, ticket_id TEXT, status TEXT, detail TEXT,
            target_session_id TEXT, wake_kind TEXT, created_at TEXT
        );
        CREATE TABLE questions (
            id TEXT PRIMARY KEY, attempt_id TEXT, question TEXT, state TEXT,
            asked_at TEXT
        );
        CREATE TABLE ticket_links (
            from_ticket TEXT, kind TEXT, to_ticket TEXT, created_at TEXT
        );
        CREATE TABLE events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT, operation TEXT,
            detail TEXT, created_at TEXT
        );
        """
    )
    conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    conn.execute(
        "INSERT INTO projects (id, name, root) VALUES (?,?,?)",
        (PROJECT, "AI工作区", root),
    )
    return conn


class Fixture(unittest.TestCase):
    """临时目录 + 两个只读夹具库；用例自己按需插数据。"""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        self.sessions_db = self.root / "cindy-test.db"
        self.ticket_db = self.root / "task-center.sqlite3"
        self.pause = self.root / "dispatch-paused"
        self.sessions_conn = create_sessions_db(self.sessions_db)
        self.conn = create_ticket_db(self.ticket_db, str(self.root))
        self.now_ms = idle_watch.now_ms()
        self.addCleanup(self._temp.cleanup)

    def tearDown(self):
        self.conn.close()
        self.sessions_conn.close()

    # ---- 造数据

    def add_session(self, session_id, *, title="会话", workdir=WORKDIR,
                    source="desktop", status="active", hidden_at=None,
                    last_activity_ms=None):
        self.sessions_conn.execute(
            "INSERT INTO sessions (id,title,working_dir,status,hidden_at,source,"
            "created_at,last_activity_at,user_send_at,active_turn_started_at,"
            "last_turn_ended_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (session_id, title, workdir, status, hidden_at, source,
             self.now_ms - 600 * 60000,
             last_activity_ms if last_activity_ms is not None else self.now_ms,
             None, None, None),
        )

    def add_message(self, session_id, role, minutes, content=None, agent_meta=None,
                    message_id=None):
        if content is None:
            content = text("好的，我来处理。")
        self.sessions_conn.execute(
            "INSERT INTO messages (id,session_id,role,content,created_at,"
            "agent_meta,rewind_at) VALUES (?,?,?,?,?,?,?)",
            (message_id or f"{session_id}-{role}-{minutes}",
             session_id, role, content, minutes_ago_ms(minutes, self.now_ms),
             agent_meta, None),
        )

    def add_queue(self, session_id, payload, updated_ms=None):
        self.sessions_conn.execute(
            "INSERT INTO agent_input_queue_snapshots (session_id,payload,updated_at)"
            " VALUES (?,?,?)",
            (session_id, json.dumps(payload, ensure_ascii=False),
             updated_ms if updated_ms is not None else self.now_ms),
        )

    def add_ticket(self, ticket_id, state="planned", created_at="2026-11-20T00:00:00+00:00",
                   criteria=CRITERIA_ONE, prd_path="PRD/PRD-018-工作区运行资源优化.md"):
        self.conn.execute(
            "INSERT INTO tickets (id,project_id,title,deliverable,prd_path,"
            "prd_sha256,criteria,revision,criteria_version,state,current_attempt,"
            "created_at,batch_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ticket_id, PROJECT, f"{ticket_id} 的标题", "交付物", prd_path,
             "a" * 64, json.dumps(criteria, ensure_ascii=False), 1, 1, state,
             None, created_at, None),
        )

    def add_attempt(self, ticket_id, attempt_id, state="running",
                    session_id="sess-1", coordinator=None,
                    created_at="2026-11-20T00:00:00+00:00"):
        self.conn.execute(
            "INSERT INTO attempts (id,ticket_id,revision,prd_path,prd_sha256,"
            "state,session_id,created_at,coordinator_session_id,"
            "coordinator_workdir,criteria_version,batch_key)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (attempt_id, ticket_id, 1, "PRD/PRD-018-工作区运行资源优化.md",
             "a" * 64, state, session_id, created_at, coordinator, str(self.root),
             1, None),
        )
        self.conn.execute(
            "UPDATE tickets SET current_attempt=? WHERE id=?",
            (attempt_id, ticket_id),
        )

    def add_submission(self, attempt_id, submission_id,
                       created_at="2026-11-20T01:00:00+00:00"):
        self.conn.execute(
            "INSERT INTO submissions (id,attempt_id,summary,artifacts,evidence,"
            "risks,created_at,head_sha,base_sha,conflict_preview)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (submission_id, attempt_id, "做完了", "[]", "[]", "[]", created_at,
             SHA, BASE_SHA, None),
        )

    # ---- 运行

    def run_patrol(self, *extra, sessions_db=None, ticket_db=None):
        out, err = io.StringIO(), io.StringIO()
        argv = [
            "--sessions-db", str(sessions_db or self.sessions_db),
            "--db", str(ticket_db or self.ticket_db),
            "--workdir", WORKDIR,
            "--project", PROJECT,
            "--pause-file", str(self.pause),
            *extra,
        ]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = patrol_prerun.main(argv)
        return code, out.getvalue(), err.getvalue()

    def run_idle_watch(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        argv = [
            "--json", "--sessions-db", str(self.sessions_db),
            "--db", str(self.ticket_db), "--workdir", WORKDIR, *extra,
        ]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = idle_watch.main(argv)
        return code, json.loads(out.getvalue()) if out.getvalue().strip() else None

    def run_next_action(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        argv = [
            "--json", "--db", str(self.ticket_db), "--project", PROJECT,
            "--pause-file", str(self.pause), *extra,
        ]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = next_action.main(argv)
        return code, json.loads(out.getvalue()) if out.getvalue().strip() else None

    def commit(self):
        self.conn.commit()
        self.sessions_conn.commit()


class SameSnapshotWaitComparisonTest(Fixture):
    """AC02：同一现场快照，pre-run 的 WAIT 集合与退出码与 idle_watch.py 逐项一致。"""

    def build_wait_fixture(self):
        main_wait = "11111111-1111-4111-8111-111111111111"
        owner_wait = "22222222-2222-4222-8222-222222222222"
        stalled = "33333333-3333-4333-8333-333333333333"
        scheduled = "44444444-4444-4444-8444-444444444444"
        active_ticket = "55555555-5555-4555-8555-555555555555"
        closed_ticket = "66666666-6666-4666-8666-666666666666"
        for row in ((main_wait, "主任务提问"), (owner_wait, "主人说了话"),
                    (stalled, "卡住的那条"),
                    (active_ticket, "AW-900 执行"), (closed_ticket, "AW-901 执行")):
            self.add_session(row[0], title=row[1])
        self.add_message(main_wait, "assistant", 90, text("要不要继续？"))
        self.add_message(owner_wait, "user", 100, text("做完它"), owner_meta())
        self.add_message(stalled, "assistant", 200, text("这个你定"))
        self.add_session(scheduled, title="[Schedule] 巡检", source="scheduler")
        self.add_message(scheduled, "assistant", 60, text("要不要处理？"))
        self.add_message(active_ticket, "assistant", 80, text("要不要继续？"))
        self.add_message(closed_ticket, "assistant", 70, text("要不要继续？"))
        self.add_ticket("AW-900", state="running")
        self.add_attempt("AW-900", "att-900", state="running",
                         session_id=active_ticket, coordinator="coord-1")
        self.add_ticket("AW-901", state="done")
        self.add_attempt("AW-901", "att-901", state="accepted",
                         session_id=closed_ticket, coordinator="coord-1")
        self.commit()

    def test_wait_set_and_exit_code_match_without_diff(self):
        self.build_wait_fixture()
        idle_code, idle_result = self.run_idle_watch()
        code, out, err = self.run_patrol("--json")
        self.assertEqual(code, 0, msg=err)
        payload = json.loads(out)
        self.assertEqual(payload["precheck"], "ok")
        self.assertEqual(payload["idle_watch"]["exit_code"], idle_code)
        self.assertEqual(idle_code, 1)

        prerun_sig = payload["idle_watch"]["wait_signature"]
        original_sig = patrol_prerun.wait_signature(idle_result)
        self.assertEqual(prerun_sig, original_sig)
        # 「diff 为空」：排序后的 WAIT 集合逐行相同，不做子集/模糊比较。
        self.assertEqual(
            json.dumps(prerun_sig, ensure_ascii=False, sort_keys=True),
            json.dumps(original_sig, ensure_ascii=False, sort_keys=True),
        )
        self.assertEqual(len(prerun_sig["waiting"]), 3)
        self.assertEqual(len(prerun_sig["scheduled"]), 1)
        self.assertTrue(any("STALLED" in line for line in prerun_sig["waiting"]))

        # 预检退出 0 不是巡检通过：输出必须写明它不替代原始命令。
        self.assertIn("不是巡检通过", payload["note"])
        self.assertIn("不得因预检退出 0 跳过", payload["note"])

    def test_verify_mode_matches_originals_and_diff_empty(self):
        self.build_wait_fixture()
        code, out, err = self.run_patrol("--verify", "--json")
        self.assertEqual(code, 0, msg=err + out)
        payload = json.loads(out)
        comparison = payload["comparison"]
        self.assertTrue(comparison["ok"], msg=comparison)
        self.assertEqual(comparison["divergences"], [])
        self.assertEqual(comparison["authority"], "original")
        self.assertEqual(comparison["prerun_wait_signature"],
                         comparison["original_wait_signature"])
        self.assertEqual(comparison["prerun_exit_codes"],
                         comparison["original_exit_codes"])
        # 原始命令确实被运行了，不是拿预检自己跟自己比
        commands = [run["command"][1] for run in payload["originals"].values()]
        self.assertTrue(any(cmd.endswith("idle_watch.py") for cmd in commands))
        self.assertTrue(any(cmd.endswith("next_action.py") for cmd in commands))

    def test_threshold_is_forwarded_to_both(self):
        self.build_wait_fixture()
        idle_code, idle_result = self.run_idle_watch("--wait-minutes", "95")
        code, out, _ = self.run_patrol("--wait-minutes", "95", "--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["idle_watch"]["exit_code"], idle_code)
        self.assertEqual(payload["idle_watch"]["wait_signature"],
                         patrol_prerun.wait_signature(idle_result))

    def test_human_output_states_not_a_verdict(self):
        self.build_wait_fixture()
        code, out, _ = self.run_patrol()
        self.assertEqual(code, 0)
        self.assertIn("不是巡检通过", out)
        self.assertIn("仍须运行 idle_watch.py 与 next_action.py", out)
        self.assertIn("冲突时以原始命令为准", out)
        self.assertIn("WAIT 集合", out)
        self.assertIn("派发包台账", out)


class SameSnapshotDispatchComparisonTest(Fixture):
    """dispatch 结论对拍：动作、理由码、候选与退出码与 next_action.py 逐项一致。"""

    def assert_dispatch_matches(self):
        self.commit()
        orig_code, orig_result = self.run_next_action()
        code, out, err = self.run_patrol("--json")
        self.assertEqual(code, 0, msg=err)
        payload = json.loads(out)
        self.assertEqual(payload["next_action"]["exit_code"], orig_code)
        self.assertEqual(
            payload["next_action"]["dispatch_signature"],
            patrol_prerun.dispatch_signature(orig_result),
        )
        self.assertEqual(
            json.dumps(payload["next_action"]["dispatch_signature"],
                       ensure_ascii=False, sort_keys=True),
            json.dumps(patrol_prerun.dispatch_signature(orig_result),
                       ensure_ascii=False, sort_keys=True),
        )
        return payload, orig_result, orig_code

    def test_idle(self):
        payload, orig_result, orig_code = self.assert_dispatch_matches()
        self.assertEqual(payload["next_action"]["action"], next_action.NOTHING)
        self.assertEqual(payload["next_action"]["reason_code"], "idle")
        self.assertEqual(orig_code, 2)

    def test_dispatch_execute(self):
        self.add_ticket("AW-910", state="planned")
        payload, _, orig_code = self.assert_dispatch_matches()
        self.assertEqual(payload["next_action"]["action"], next_action.DISPATCH_EXECUTE)
        self.assertEqual(orig_code, 0)

    def test_dispatch_review(self):
        review_session = "77777777-7777-4777-8777-777777777777"
        self.add_session(review_session, title="AW-911 执行")
        self.add_ticket("AW-911", state="awaiting_review")
        self.add_attempt("AW-911", "att-911", state="submitted",
                         session_id=review_session, coordinator="coord-1")
        self.add_submission("att-911", "sub-911")
        payload, _, orig_code = self.assert_dispatch_matches()
        self.assertEqual(payload["next_action"]["action"], next_action.DISPATCH_REVIEW)
        self.assertEqual(orig_code, 0)

    def test_in_flight(self):
        session_id = "88888888-8888-4888-8888-888888888888"
        self.add_session(session_id, title="AW-912 执行", last_activity_ms=self.now_ms)
        self.add_ticket("AW-912", state="running")
        self.add_attempt("AW-912", "att-912", state="running",
                         session_id=session_id, coordinator="coord-1")
        payload, _, orig_code = self.assert_dispatch_matches()
        self.assertEqual(payload["next_action"]["reason_code"], "in_flight")
        self.assertEqual(orig_code, 2)


class FallbackAndReadOnlyTest(Fixture):
    """预检失败自动回退原路径；预检只读、不落盘、不建缓存。"""

    def test_missing_ticket_db_falls_back_to_originals(self):
        missing = self.root / "no-such-ticket-db.sqlite3"
        code, out, err = self.run_patrol("--json", ticket_db=missing)
        self.assertEqual(code, 2)
        payload = json.loads(out)
        self.assertEqual(payload["precheck"], "failed")
        self.assertTrue(payload["fallback"])
        self.assertEqual(payload["fallback_path"],
                         ["idle_watch.py", "next_action.py"])
        self.assertEqual(payload["originals"]["idle_watch.py"]["exit_code"], 2)
        self.assertEqual(payload["originals"]["next_action.py"]["exit_code"], 1)
        self.assertIn("idle_watch.py", payload["originals"]["idle_watch.py"]["command"][1])
        self.assertIn("next_action.py", payload["originals"]["next_action.py"]["command"][1])
        self.assertIn("回退原路径", err)

    def test_missing_sessions_db_falls_back(self):
        missing = self.root / "no-such-sessions.db"
        code, out, err = self.run_patrol("--json", sessions_db=missing)
        self.assertEqual(code, 2)
        payload = json.loads(out)
        self.assertTrue(payload["fallback"])
        self.assertIn("DB_NOT_FOUND", payload["error"])

    def test_precheck_exception_falls_back_human(self):
        with mock.patch.object(patrol_prerun, "precheck",
                               side_effect=patrol_prerun.PrecheckError("boom")):
            code, out, err = self.run_patrol()
        self.assertEqual(code, 2)
        self.assertIn("回退原路径", out)
        self.assertIn("boom", out)
        self.assertIn("idle_watch.py", out)
        self.assertIn("next_action.py", out)
        self.assertIn("boom", err)

    def test_precheck_is_read_only_and_writes_nothing(self):
        self.add_ticket("AW-920", state="planned")
        self.commit()
        before = {
            path.name: path.read_bytes()
            for path in self.root.iterdir() if path.is_file()
        }
        code, out, err = self.run_patrol("--json")
        self.assertEqual(code, 0, msg=err)
        after = {
            path.name: path.read_bytes()
            for path in self.root.iterdir() if path.is_file()
        }
        self.assertEqual(before, after)
        self.assertEqual(set(before), set(after))

    def test_read_only_connection_rejects_writes(self):
        conn = patrol_prerun.read_only(self.sessions_db)
        try:
            with self.assertRaises(sqlite3.Error):
                conn.execute("INSERT INTO sessions (id,title) VALUES ('x','y')")
        finally:
            conn.close()

    def test_dispatch_packs_section_reports_overdue_without_changing_precheck_exit(self):
        packs = self.root / "packs"
        pack = packs / "demo"
        pack.mkdir(parents=True)
        (pack / "dispatch.md").write_text("x", encoding="utf-8")
        (pack / "dispatch.json").write_text(json.dumps({
            "version": 1,
            "slug": "demo",
            "dispatched_at_ms": self.now_ms - 3600_000,
            "dispatched_at": "2026-01-01T00:00:00+00:00",
            "wait_timeout_seconds": 900,
            "wait_timeout_raw": "15 分钟",
            "delivery": {
                "raw_target": str(self.root / "missing.txt"),
                "target": str(self.root / "missing.txt"),
                "kind": "local",
            },
        }), encoding="utf-8")
        self.commit()
        code, out, err = self.run_patrol("--packs-dir", str(packs), "--json")
        self.assertEqual(code, 0, msg=err)
        payload = json.loads(out)
        packs_result = payload["dispatch_packs"]
        self.assertEqual(1, packs_result["exit_code"])
        self.assertEqual(1, packs_result["summary"]["overdue_no_receipt"])
        self.assertEqual("missing", packs_result["findings"][0]["category"])
        self.assertEqual("demo", packs_result["findings"][0]["slug"])


class ConflictReportingTest(Fixture):
    """冲突不得静默采信预检：显式报分歧且以原始命令为准。"""

    def test_tampered_prerun_reports_divergence_and_original_wins(self):
        session_id = "99999999-9999-4999-8999-999999999999"
        self.add_session(session_id, title="主任务")
        self.add_message(session_id, "assistant", 90, text("要不要继续？"))
        self.commit()
        real = patrol_prerun.precheck(
            self.ticket_db, self.sessions_db, [WORKDIR],
            project_id=PROJECT, cwd=self.root,
            pause_path=str(self.pause),
        )
        tampered = json.loads(json.dumps(real, ensure_ascii=False))
        tampered["idle_watch"]["waiting"] = []
        tampered["idle_watch"]["wait_signature"] = {"waiting": [], "scheduled": []}
        tampered["idle_watch"]["exit_code"] = 0
        with mock.patch.object(patrol_prerun, "precheck", return_value=tampered):
            code, out, err = self.run_patrol("--verify", "--json")
        self.assertEqual(code, 1, msg=err + out)
        payload = json.loads(out)
        comparison = payload["comparison"]
        self.assertFalse(comparison["ok"])
        self.assertEqual(comparison["authority"], "original")
        checks = {(item["section"], item["check"])
                  for item in comparison["divergences"]}
        self.assertIn(("idle_watch", "exit_code"), checks)
        self.assertIn(("idle_watch", "waiting_set"), checks)
        self.assertEqual(comparison["original_exit_codes"]["idle_watch"], 1)
        self.assertEqual(comparison["prerun_exit_codes"]["idle_watch"], 0)

    def test_human_comparison_reports_divergence_and_authority(self):
        comparison = {
            "ok": False,
            "authority": "original",
            "divergences": [{"section": "idle_watch", "check": "waiting_set"}],
        }
        rendered = patrol_prerun.render_comparison_human(comparison)
        self.assertIn("以原始命令为准", rendered)
        self.assertIn("waiting_set", rendered)
        self.assertIn("diff 为空",
                      patrol_prerun.render_comparison_human(
                          {"ok": True, "authority": "original",
                           "divergences": []}))

    def test_compare_results_original_only_divergence(self):
        session = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        orig = {
            "waiting": [{"session_id": session, "kind": "main_task",
                         "reason": "assistant_question", "stalled": False}],
            "scheduled": [],
            "summary": {"wait": 1},
        }
        original_dispatch = {
            "action": "nothing", "reason_code": "idle", "ticket": None,
            "dispatch": None, "candidates": {}, "in_flight": [],
            "review_in_flight": [], "fix_pool": [],
        }
        prerun = {
            "idle_watch": {
                "exit_code": 1,
                "wait_signature": patrol_prerun.wait_signature(orig),
            },
            "next_action": {
                "exit_code": 2,
                "dispatch_signature": patrol_prerun.dispatch_signature(
                    original_dispatch),
            },
        }
        result = patrol_prerun.compare_results(
            prerun, orig, 1, original_dispatch, 2)
        self.assertTrue(result["ok"])
        self.assertEqual(result["divergences"], [])


class QueueSnapshotTest(Fixture):
    """队列汇总：控制条目不算、没有表单列不假装队列为空。"""

    def test_queue_counts_only_user_messages(self):
        self.add_queue("q-1", [
            {"type": "orca-report-stop", "version": 1},
            {"clientId": "c1", "text": "请处理这件事"},
        ])
        self.add_queue("q-2", [{"type": "orca-report-stop", "version": 1}])
        self.commit()
        conn = patrol_prerun.read_only(self.sessions_db)
        try:
            snapshot = patrol_prerun.queue_snapshot(conn)
        finally:
            conn.close()
        self.assertTrue(snapshot["available"])
        self.assertEqual(len(snapshot["sessions"]), 1)
        self.assertEqual(snapshot["sessions"][0]["session_id"], "q-1")
        self.assertEqual(snapshot["sessions"][0]["queued"], 1)
        self.assertIn("请处理这件事", snapshot["sessions"][0]["preview"])

    def test_missing_table_is_reported_not_faked_empty(self):
        self.sessions_conn.close()
        self.sessions_db.unlink()
        self.sessions_conn = create_sessions_db(self.sessions_db, queue_table=False)
        conn = patrol_prerun.read_only(self.sessions_db)
        try:
            snapshot = patrol_prerun.queue_snapshot(conn)
        finally:
            conn.close()
        self.assertFalse(snapshot["available"])
        self.assertEqual(snapshot["sessions"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)

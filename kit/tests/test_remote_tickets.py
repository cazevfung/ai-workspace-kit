"""PRD-019 v0.1 R2 / AW-229：跨机工单的执行设备、远端会话链接、按设备查询与远端回执闭环。

判据对应：

- C1：17 → 18 迁移只给 attempts 加可空 executor_device，旧行保持 NULL，原有数据不丢。
- C2：本机宿主库查不到的远端会话（deviceId + sessionId）绑定后，`get_ticket.sessions` 的
  executor 项 `device` 是真实 deviceId、`session_url` 是
  `cindy://session/<sessionId>?device=<deviceId>`；协调会话绑自己仍报 SELF_DISPATCH；
  本地普通单未记设备时仍按宿主库口径（这里宿主库没有 device → null、链接不带参数）。
- C3：`tools/remote_ticket.py --help` 含 bind 与 list；`list --device` 只返回该设备的
  在途与历史工单，本地普通单与别的设备不混入。
- C4：origin 为 `<deviceId>::<sessionId>` 的 notice 落库，协调方代录提交 →
  awaiting_review → review accept → done，全程不要求远端访问中心库。
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from task_center import Center
from task_center.db import SCHEMA_VERSION

ROOT = Path(__file__).resolve().parent.parent
REMOTE_DEV_A = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
REMOTE_DEV_B = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
REMOTE_DEV_C = "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
HEAD_SHA = "1" * 40
BASE_SHA = "2" * 40
CRITERIA = [{"id": "C1", "text": "含 `python tools/run_tests.py` 且退出码 0"}]

# 冻结的 schema 17：与当前 SCHEMA 的差别只有 attempts.executor_device（18 才加）。
# 历史形状不跟着 task_center.db.SCHEMA 改。
V17_SCHEMA = """
CREATE TABLE projects(id TEXT PRIMARY KEY, name TEXT NOT NULL, root TEXT NOT NULL UNIQUE,
 next_number INTEGER NOT NULL DEFAULT 1);
CREATE TABLE batches(
 id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
 resource_key TEXT NOT NULL, owner_session_id TEXT,
 planned_at TEXT NOT NULL, closed_at TEXT);
CREATE TABLE tickets(
 id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), title TEXT NOT NULL,
 deliverable TEXT NOT NULL,
 prd_path TEXT NOT NULL, prd_sha256 TEXT, criteria TEXT NOT NULL,
 revision INTEGER NOT NULL, criteria_version INTEGER NOT NULL DEFAULT 1,
 state TEXT NOT NULL, current_attempt TEXT, created_at TEXT NOT NULL,
 batch_id TEXT REFERENCES batches(id),
 owner_session_id TEXT, requester_session_id TEXT, prd_refs TEXT);
CREATE TABLE attempts(
 id TEXT PRIMARY KEY, ticket_id TEXT NOT NULL REFERENCES tickets(id), revision INTEGER NOT NULL,
 criteria_version INTEGER NOT NULL DEFAULT 1,
 prd_path TEXT NOT NULL, prd_sha256 TEXT NOT NULL,
 state TEXT NOT NULL, session_id TEXT, coordinator_session_id TEXT, coordinator_workdir TEXT,
 created_at TEXT NOT NULL, batch_key TEXT);
CREATE UNIQUE INDEX active_session ON attempts(session_id)
 WHERE batch_key IS NULL AND session_id IS NOT NULL AND state IN ('blocked','running','submitted');
CREATE TABLE submissions(
 id TEXT PRIMARY KEY, attempt_id TEXT NOT NULL UNIQUE REFERENCES attempts(id),
 summary TEXT NOT NULL, artifacts TEXT NOT NULL, evidence TEXT NOT NULL, risks TEXT NOT NULL,
 created_at TEXT NOT NULL, head_sha TEXT, base_sha TEXT, conflict_preview TEXT);
CREATE TABLE reviews(
 id TEXT PRIMARY KEY, submission_id TEXT NOT NULL UNIQUE REFERENCES submissions(id),
 reviewer_session_id TEXT NOT NULL, verdict TEXT NOT NULL, checks TEXT NOT NULL,
 reason TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE events(
 id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT REFERENCES tickets(id),
 operation TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE merges(
 id TEXT PRIMARY KEY, ticket_id TEXT NOT NULL UNIQUE REFERENCES tickets(id),
 commit_sha TEXT NOT NULL, target_branch TEXT NOT NULL, tests TEXT NOT NULL, created_at TEXT NOT NULL,
 reviewed_sha TEXT,
 source TEXT, verified_by TEXT, verified_at TEXT, note TEXT);
CREATE TABLE questions(
 id TEXT PRIMARY KEY, ticket_id TEXT NOT NULL REFERENCES tickets(id),
 attempt_id TEXT NOT NULL REFERENCES attempts(id),
 question TEXT NOT NULL, options TEXT NOT NULL, state TEXT NOT NULL, asked_at TEXT NOT NULL);
CREATE UNIQUE INDEX one_open_question ON questions(attempt_id) WHERE state='open';
CREATE TABLE notices(
 id TEXT PRIMARY KEY, ticket_id TEXT NOT NULL REFERENCES tickets(id),
 attempt_id TEXT NOT NULL REFERENCES attempts(id), origin_session_id TEXT NOT NULL,
 status TEXT NOT NULL, detail TEXT NOT NULL, created_at TEXT NOT NULL,
 target_session_id TEXT NOT NULL DEFAULT '', wake_kind TEXT NOT NULL DEFAULT '', message_id TEXT);
CREATE UNIQUE INDEX one_sent_notice ON notices(ticket_id) WHERE status='sent';
CREATE INDEX notices_ticket ON notices(ticket_id, created_at);
CREATE TABLE answers(
 id TEXT PRIMARY KEY, question_id TEXT NOT NULL UNIQUE REFERENCES questions(id),
 answer TEXT NOT NULL, answered_by TEXT NOT NULL, answered_by_session_id TEXT, created_at TEXT NOT NULL);
CREATE INDEX questions_ticket ON questions(ticket_id, asked_at);
CREATE INDEX events_ticket ON events(ticket_id, id);
CREATE INDEX tickets_project ON tickets(project_id, created_at);
CREATE TABLE requests(id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, response TEXT NOT NULL);
CREATE TABLE ticket_links(
 from_ticket TEXT NOT NULL REFERENCES tickets(id), kind TEXT NOT NULL,
 to_ticket TEXT NOT NULL REFERENCES tickets(id), created_at TEXT NOT NULL,
 PRIMARY KEY (from_ticket, kind, to_ticket),
 CHECK (kind IN ('blocked_by','related','rides_with')));
CREATE INDEX ticket_links_to ON ticket_links(to_ticket, kind);
"""

CINDY_SCHEMA = """
CREATE TABLE sessions(
 id TEXT PRIMARY KEY NOT NULL,
 title TEXT DEFAULT '' NOT NULL,
 status TEXT DEFAULT 'active' NOT NULL,
 agent_device_id TEXT);
"""


def build_v17(path, project_root):
    prd_sha = "3" * 64
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(V17_SCHEMA)
        conn.execute("INSERT INTO projects VALUES ('p1','项目一',?,1)", (str(project_root),))
        conn.execute(
            "INSERT INTO tickets(id,project_id,title,deliverable,prd_path,prd_sha256,criteria,revision,"
            "criteria_version,state,current_attempt,created_at,owner_session_id)"
            " VALUES ('AW-001','p1','旧单','旧交付','PRD.md',?,'[]',1,1,'running','a-old',"
            "'2026-01-01T00:00:00+00:00','coord-old')", (prd_sha,))
        conn.execute(
            "INSERT INTO attempts(id,ticket_id,revision,criteria_version,prd_path,prd_sha256,state,"
            "session_id,coordinator_session_id,coordinator_workdir,created_at)"
            " VALUES ('a-old','AW-001',1,1,'PRD.md',?,'running','exec-old','coord-old','',"
            "'2026-01-01T00:00:00+00:00')", (prd_sha,))
        conn.execute("PRAGMA user_version=17")
        conn.commit()
    finally:
        conn.close()
    return path


def build_cindy_db(path, rows):
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(CINDY_SCHEMA)
        conn.executemany("INSERT INTO sessions(id,title,status,agent_device_id) VALUES (?,?,?,?)", rows)
        conn.commit()
    finally:
        conn.close()
    return path


def columns(path, table):
    conn = sqlite3.connect(str(path))
    try:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    finally:
        conn.close()


def user_version(path):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


class RemoteBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.project = self.root / "项目"
        self.project.mkdir()
        (self.project / "PRD.md").write_text("需求第一版", encoding="utf-8")
        (self.project / "成果.txt").write_text("做完了", encoding="utf-8")
        self.db = self.root / "center.sqlite3"
        self.center = Center(self.db)
        self.counter = 0
        self.ids = {}
        self.ok("init", {})
        self.ok("register_project", {"project_id": "p1", "name": "项目一", "root": str(self.project)})
        # 宿主库只有本机会话，且 agent_device_id 为 NULL；远端会话一条都没有。
        self.host_db = build_cindy_db(
            self.root / "cindy.db",
            [("local-exec-1", "本地执行", "active", None)],
        )
        self.env = mock.patch.dict(os.environ, {"TASK_CENTER_CINDY_DB": str(self.host_db)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def call(self, op, payload=None, request_id=None):
        self.counter += 1
        payload = dict(payload or {})
        alias = payload.get("ticket_id")
        if isinstance(alias, str) and alias in self.ids:
            payload["ticket_id"] = self.ids[alias]
        return self.center.execute(op, payload, request_id or f"req-{self.counter}")

    def ok(self, op, payload=None, request_id=None):
        result = self.call(op, payload, request_id)
        self.assertTrue(result["ok"], result)
        return result["result"]

    def error(self, code, op, payload=None):
        result = self.call(op, payload)
        self.assertFalse(result["ok"], result)
        self.assertEqual(code, result["error"]["code"], result)
        return result["error"]

    def create_ticket(self, alias):
        created = self.ok("create_ticket", {
            "project_id": "p1", "title": f"跨机任务 {alias}",
            "deliverable": "可核对的产物", "prd_path": "PRD.md", "criteria": CRITERIA,
        })
        self.ids[alias] = created["id"]
        return created["id"]

    def claim(self, alias, coordinator, parallel=False):
        payload = {"project_id": "p1", "ticket_id": alias, "expected_revision": 1,
                   "coordinator_session_id": coordinator}
        if parallel:
            payload.update(allow_parallel=True, parallel_reason="跨机测试并行")
        return self.ok("claim_ticket", payload)["attempt_id"]

    def bind(self, alias, attempt, session_id, device=None, project_root=None):
        payload = {"project_id": "p1", "ticket_id": alias, "attempt_id": attempt,
                   "session_id": session_id, "project_root": str(project_root or self.project)}
        if device is not None:
            payload["device"] = device
        return self.call("bind_session", payload)

    def get(self, alias):
        return self.ok("get_ticket", {"project_id": "p1", "ticket_id": alias})

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(ROOT / "tools" / "remote_ticket.py"), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            cwd=str(ROOT), timeout=60)


class MigrationTest(RemoteBase):
    def test_v17_to_v18_adds_executor_device_and_keeps_old_rows_null(self):
        legacy = build_v17(self.root / "center-v17.sqlite3", self.project)
        before_size = legacy.stat().st_size
        self.assertNotIn("executor_device", columns(legacy, "attempts"))
        result = Center(legacy).execute("migrate", {})
        self.assertTrue(result["ok"], result)
        receipt = result["result"]
        self.assertEqual(17, receipt["from_version"])
        self.assertEqual(18, receipt["schema_version"])
        self.assertEqual(SCHEMA_VERSION, 18)
        self.assertTrue(receipt["migrated"])
        self.assertEqual(18, user_version(legacy))
        self.assertIn("executor_device", columns(legacy, "attempts"))
        conn = sqlite3.connect(str(legacy))
        try:
            old = conn.execute(
                "SELECT id, ticket_id, session_id, executor_device FROM attempts WHERE id='a-old'").fetchone()
            ticket = conn.execute("SELECT id, owner_session_id FROM tickets WHERE id='AW-001'").fetchone()
            counts = {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                      for table in ("projects", "tickets", "attempts")}
        finally:
            conn.close()
        # 旧行设备保持 NULL：不从会话名或本地宿主库回填一个猜测值。
        self.assertEqual(("a-old", "AW-001", "exec-old", None), old)
        self.assertEqual(("AW-001", "coord-old"), ticket)
        self.assertEqual({"projects": 1, "tickets": 1, "attempts": 1}, counts)
        self.assertGreater(legacy.stat().st_size, 0)
        self.assertGreater(before_size, 0)
        # 再迁一次报告已是最新，不改任何行。
        again = Center(legacy).execute("migrate", {})
        self.assertTrue(again["ok"], again)
        self.assertFalse(again["result"]["migrated"])

    def test_v17_header_with_executor_device_is_rejected_untouched(self):
        legacy = build_v17(self.root / "center-v17-shape.sqlite3", self.project)
        conn = sqlite3.connect(str(legacy))
        try:
            conn.execute("ALTER TABLE attempts ADD COLUMN executor_device TEXT")
            conn.commit()
        finally:
            conn.close()
        before = legacy.read_bytes()
        result = Center(legacy).execute("migrate", {})
        self.assertFalse(result["ok"], result)
        self.assertEqual("SCHEMA_MISMATCH", result["error"]["code"])
        self.assertEqual(17, user_version(legacy))
        self.assertEqual(before, legacy.read_bytes())


class BindAndLinkTest(RemoteBase):
    def test_remote_bind_gives_real_device_and_url_without_host_session(self):
        self.create_ticket("t1")
        attempt = self.claim("t1", "coord-local")
        remote_id = f"{REMOTE_DEV_A}::remote-sess-1"
        receipt = self.bind("t1", attempt, remote_id)
        self.assertTrue(receipt["ok"], receipt)
        result = receipt["result"]
        # 库里存裸 session id 与单独的执行设备，链接才不会拼错。
        self.assertEqual("remote-sess-1", result["session_id"])
        self.assertEqual(REMOTE_DEV_A, result["device"])
        ticket = self.get("t1")
        self.assertEqual("remote-sess-1", ticket["attempts"][0]["session_id"])
        self.assertEqual(REMOTE_DEV_A, ticket["attempts"][0]["executor_device"])
        executor = [item for item in ticket["sessions"] if item["role"] == "executor"][0]
        self.assertEqual(REMOTE_DEV_A, executor["device"])
        self.assertEqual(f"cindy://session/remote-sess-1?device={REMOTE_DEV_A}", executor["session_url"])
        self.assertEqual("unknown", executor["session_state"])
        self.assertFalse(executor["stale"])
        # 本机宿主库确实查不到这条远端会话。
        conn = sqlite3.connect(str(self.host_db))
        try:
            self.assertIsNone(conn.execute("SELECT 1 FROM sessions WHERE id='remote-sess-1'").fetchone())
        finally:
            conn.close()

    def test_separate_device_param_and_local_default_preserved(self):
        self.create_ticket("t1")
        attempt = self.claim("t1", "coord-local")
        receipt = self.bind("t1", attempt, "remote-sess-2", device=REMOTE_DEV_B)
        self.assertTrue(receipt["ok"], receipt)
        executor = [item for item in self.get("t1")["sessions"] if item["role"] == "executor"][0]
        self.assertEqual(REMOTE_DEV_B, executor["device"])
        self.assertEqual(f"cindy://session/remote-sess-2?device={REMOTE_DEV_B}", executor["session_url"])

        # 本地普通单不传 device：executor_device 保持 NULL，sessions 按宿主库口径（无 device → 不带参数）。
        self.create_ticket("t2")
        attempt2 = self.claim("t2", "coord-local-2", parallel=True)
        receipt2 = self.bind("t2", attempt2, "local-exec-1")
        self.assertTrue(receipt2["ok"], receipt2)
        self.assertIsNone(receipt2["result"]["device"])
        ticket2 = self.get("t2")
        self.assertIsNone(ticket2["attempts"][0]["executor_device"])
        executor2 = [item for item in ticket2["sessions"] if item["role"] == "executor"][0]
        self.assertIsNone(executor2["device"])
        self.assertEqual("cindy://session/local-exec-1", executor2["session_url"])
        self.assertNotIn("device=", executor2["session_url"])

    def test_coordinator_cannot_bind_itself_even_with_device_prefix(self):
        self.create_ticket("t1")
        attempt = self.claim("t1", "coord-local")
        self.error("SELF_DISPATCH", "bind_session", {
            "project_id": "p1", "ticket_id": "t1", "attempt_id": attempt,
            "session_id": "coord-local", "project_root": str(self.project)})
        self.error("SELF_DISPATCH", "bind_session", {
            "project_id": "p1", "ticket_id": "t1", "attempt_id": attempt,
            "session_id": f"{REMOTE_DEV_A}::coord-local", "project_root": str(self.project)})
        self.assertEqual("dispatching", self.get("t1")["state"])

    def test_device_prefix_mismatch_is_rejected(self):
        self.create_ticket("t1")
        attempt = self.claim("t1", "coord-local")
        self.error("INVALID_INPUT", "bind_session", {
            "project_id": "p1", "ticket_id": "t1", "attempt_id": attempt,
            "session_id": f"{REMOTE_DEV_A}::remote-sess-3", "device": REMOTE_DEV_B,
            "project_root": str(self.project)})
        self.assertEqual("dispatching", self.get("t1")["state"])


class RemoteTicketCliTest(RemoteBase):
    def test_help_lists_bind_and_list(self):
        proc = self.run_cli("--help")
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertIn("bind", proc.stdout)
        self.assertIn("list", proc.stdout)

    def test_bind_subcommand_registers_remote_session(self):
        self.create_ticket("t1")
        self.claim("t1", "coord-local")
        proc = self.run_cli("--db", str(self.db), "bind", "--ticket", self.ids["t1"],
                            "--session-id", f"{REMOTE_DEV_C}::remote-sess-cli")
        self.assertEqual(0, proc.returncode, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["ok"], payload)
        self.assertEqual(REMOTE_DEV_C, payload["result"]["device"])
        self.assertEqual("remote-sess-cli", payload["result"]["session_id"])
        executor = [item for item in self.get("t1")["sessions"] if item["role"] == "executor"][0]
        self.assertEqual(REMOTE_DEV_C, executor["device"])
        self.assertEqual(f"cindy://session/remote-sess-cli?device={REMOTE_DEV_C}", executor["session_url"])

    def test_list_device_returns_only_that_device_in_flight_and_history(self):
        # 设备 A 两张：一张已验收（历史），一张在途；设备 B 一张在途；本地普通单一张在途。
        self.create_ticket("a_done")
        attempt = self.claim("a_done", "coord-a-done", parallel=True)
        self.assertTrue(self.bind("a_done", attempt, f"{REMOTE_DEV_A}::sess-a-done")["ok"])
        self.ok("submit_result", {
            "project_id": "p1", "ticket_id": "a_done", "attempt_id": attempt,
            "session_id": "sess-a-done", "summary": "远端产物已交",
            "artifacts": ["成果.txt"], "evidence": [
                f"远端回执来源 {REMOTE_DEV_A}::sess-a-done，回执文件 .data/untracked/AW-229/receipt.txt"],
            "risks": ["无"], "head_sha": HEAD_SHA, "base_sha": BASE_SHA})
        submission = self.get("a_done")["submissions"][-1]["id"]
        self.ok("review_result", {
            "project_id": "p1", "ticket_id": "a_done", "attempt_id": attempt,
            "submission_id": submission, "reviewer_session_id": "reviewer-1",
            "verdict": "accept", "checks": [{"id": "C1", "status": "pass", "evidence": "核对本机产物"},
                                               ], "reason": "逐项核对通过"})
        self.assertEqual("done", self.get("a_done")["state"])

        self.create_ticket("a_run")
        attempt_a = self.claim("a_run", "coord-a-run", parallel=True)
        self.assertTrue(self.bind("a_run", attempt_a, f"{REMOTE_DEV_A}::sess-a-run")["ok"])

        self.create_ticket("b_run")
        attempt_b = self.claim("b_run", "coord-b-run", parallel=True)
        self.assertTrue(self.bind("b_run", attempt_b, f"{REMOTE_DEV_B}::sess-b-run")["ok"])

        self.create_ticket("local")
        attempt_l = self.claim("local", "coord-local", parallel=True)
        self.assertTrue(self.bind("local", attempt_l, "local-exec-1")["ok"])

        proc_a = self.run_cli("--db", str(self.db), "list", "--device", REMOTE_DEV_A)
        self.assertEqual(0, proc_a.returncode, proc_a.stderr)
        listing = json.loads(proc_a.stdout)
        self.assertTrue(listing["ok"], listing)
        ids = {item["ticket_id"] for item in listing["items"]}
        self.assertEqual({self.ids["a_done"], self.ids["a_run"]}, ids)
        self.assertNotIn(self.ids["b_run"], ids)
        self.assertNotIn(self.ids["local"], ids)
        by_id = {item["ticket_id"]: item for item in listing["items"]}
        self.assertEqual({"done", "running"}, {by_id[self.ids["a_done"]]["state"],
                                                by_id[self.ids["a_run"]]["state"]})
        for item in listing["items"]:
            self.assertEqual(REMOTE_DEV_A, item["device"])
            self.assertEqual("p1", item["project_id"])
            self.assertTrue(item["session_url"].startswith("cindy://session/"))
            self.assertIn(f"?device={REMOTE_DEV_A}", item["session_url"])
            self.assertIn("session_id", item)
            self.assertIn("attempt_id", item)
        self.assertFalse(by_id[self.ids["a_done"]]["in_flight"])
        self.assertTrue(by_id[self.ids["a_run"]]["in_flight"])

        proc_b = self.run_cli("--db", str(self.db), "list", "--device", REMOTE_DEV_B)
        self.assertEqual(0, proc_b.returncode, proc_b.stderr)
        ids_b = {item["ticket_id"] for item in json.loads(proc_b.stdout)["items"]}
        self.assertEqual({self.ids["b_run"]}, ids_b)


class RemoteClosedLoopTest(RemoteBase):
    def test_remote_notice_proxy_submit_and_accept_done_without_remote_db_access(self):
        self.create_ticket("t1")
        attempt = self.claim("t1", "coord-local")
        self.assertTrue(self.bind("t1", attempt, f"{REMOTE_DEV_A}::remote-9")["ok"])
        # 1) 远端回执落 notice：origin 是 <deviceId>::<sessionId>，由当前 owner 落库。
        notice = self.ok("record_notice", {
            "project_id": "p1", "ticket_id": "t1", "attempt_id": attempt,
            "session_id": "coord-local", "origin_session_id": f"{REMOTE_DEV_A}::remote-9",
            "status": "sent", "detail": "远端回执：完成；产物 成果.txt 6 字节；来源 "
                                        f"{REMOTE_DEV_A}::remote-9；原文存 .data/untracked/AW-229/receipt.txt",
            "target_session_id": "coord-local", "wake_kind": "queued"})
        self.assertEqual(f"{REMOTE_DEV_A}::remote-9", notice["origin_session_id"])
        self.assertEqual("sent", notice["status"])
        # 2) 协调方代录提交：session_id 填绑定的远端执行会话 id，evidence 注明回执来源与回执文件。
        submitted = self.ok("submit_result", {
            "project_id": "p1", "ticket_id": "t1", "attempt_id": attempt,
            "session_id": "remote-9", "summary": "协调方代录远端产物",
            "artifacts": ["成果.txt"],
            "evidence": [
                f"远端回执来源 {REMOTE_DEV_A}::remote-9",
                "远端回执原文 .data/untracked/AW-229/receipt.txt",
                "python -m unittest discover -s tests -p test_remote_tickets.py → exit 0",
            ],
            "risks": ["无"], "head_sha": HEAD_SHA, "base_sha": BASE_SHA})
        self.assertEqual("awaiting_review", submitted["state"])
        self.assertEqual("awaiting_review", self.get("t1")["state"])
        # 3) 独立验收 accept → done。
        self.ok("review_result", {
            "project_id": "p1", "ticket_id": "t1", "attempt_id": attempt,
            "submission_id": submitted["submission_id"], "reviewer_session_id": "reviewer-1",
            "verdict": "accept",
            "checks": [{"id": "C1", "status": "pass", "evidence": "本机产物与远端回执证据逐项核对"}],
            "reason": "产物与回执来源一致，逐项通过"})
        ticket = self.get("t1")
        self.assertEqual("done", ticket["state"])
        self.assertEqual("accept", ticket["reviews"][0]["verdict"])
        self.assertEqual(f"{REMOTE_DEV_A}::remote-9", ticket["notices"][0]["origin_session_id"])
        self.assertEqual("remote-9", ticket["attempts"][0]["session_id"])
        self.assertEqual(REMOTE_DEV_A, ticket["attempts"][0]["executor_device"])
        # 远端会话始终不在本机宿主库：闭环只靠本机中心库与协调方代录，不要求远端访问中心库。
        conn = sqlite3.connect(str(self.host_db))
        try:
            self.assertIsNone(conn.execute("SELECT 1 FROM sessions WHERE id='remote-9'").fetchone())
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()

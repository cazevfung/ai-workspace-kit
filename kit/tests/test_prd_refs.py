"""schema 17 / PRD-001 v0.13 AC17：工单 `prd_refs` 的字段、校验、迁移与回显。"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from task_center import Center
from task_center.db import SCHEMA_VERSION

CRITERIA = [{"id": "C1", "text": "含 `python tools/run_tests.py` 且退出码 0"}]

PRD_001 = """# PRD-001 测试文档
版本：0.13

## R 条目
| R1 | R 条目一 |
### R07 标题条目

## AC 条目
| AC17 | 验收条件一 |
### AC02：标题条目
#### AC33 标题条目

正文里顺带提到 PRD-001#AC99 与 AC88，但它们没有定义行，不算存在。
"""

PRD_002 = """# PRD-002 另一份文档
| AC17 | 另一份文档的验收条件 |
"""

PRD_NO_NUMBER = """# 没有编号的文档
| AC17 | 条目存在但文件名没有 PRD 编号 |
"""


def columns(path, table):
    conn = sqlite3.connect(path)
    try:
        return [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
    finally:
        conn.close()


def user_version(path):
    conn = sqlite3.connect(path)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def ticket_rows(path):
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
    finally:
        conn.close()


class PrdRefsBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.project = self.root / "项目"
        (self.project / "PRD").mkdir(parents=True)
        (self.project / "PRD" / "PRD-001-测试.md").write_text(PRD_001, encoding="utf-8")
        (self.project / "PRD" / "PRD-002-另一份.md").write_text(PRD_002, encoding="utf-8")
        (self.project / "PRD" / "PRD.md").write_text(PRD_NO_NUMBER, encoding="utf-8")
        self.db = self.root / "center.sqlite3"
        self.center = Center(self.db)
        self.counter = 0
        self.ids = {}
        self.ok("init", {})
        self.ok("register_project", {"project_id": "p1", "name": "项目一", "root": str(self.project)})

    def call(self, op, payload=None):
        self.counter += 1
        payload = dict(payload or {})
        alias = payload.get("ticket_id")
        if isinstance(alias, str) and alias in self.ids:
            payload["ticket_id"] = self.ids[alias]
        return self.center.execute(op, payload, f"req-{self.counter}")

    def ok(self, op, payload=None):
        result = self.call(op, payload)
        self.assertTrue(result["ok"], result)
        return result["result"]

    def error(self, code, op, payload=None):
        result = self.call(op, payload)
        self.assertFalse(result["ok"], result)
        self.assertEqual(code, result["error"]["code"], result)
        return result

    def create(self, alias="t1", **extra):
        created = self.ok("create_ticket", {
            "project_id": "p1", "title": "测试 PRD 引用",
            "deliverable": "一份带 PRD 引用的工单",
            "prd_path": "PRD/PRD-001-测试.md", "criteria": CRITERIA, **extra,
        })
        self.ids[alias] = created["id"]
        return created

    def scope(self, alias="t1", **extra):
        return {"project_id": "p1", "ticket_id": alias, **extra}

    def revise(self, alias="t1", **extra):
        payload = self.scope(alias, expected_revision=1, reason="调整引用",
                             prd_path="PRD/PRD-001-测试.md", criteria=CRITERIA)
        payload.update(extra)
        return self.call("revise_ticket", payload)


class PrdRefsCreateTest(PrdRefsBase):
    def test_valid_refs_are_recorded_and_get_ticket_echoes_them(self):
        created = self.create(prd_refs=["PRD-001#AC17", "PRD-001#R07", "PRD-001#AC02", "PRD-001#AC33"])
        expected = ["PRD-001#AC17", "PRD-001#R07", "PRD-001#AC02", "PRD-001#AC33"]
        self.assertEqual(expected, created["prd_refs"])
        ticket = self.ok("get_ticket", self.scope())
        self.assertEqual(expected, ticket["prd_refs"])

    def test_create_without_prd_refs_stores_empty_list(self):
        created = self.create()
        self.assertEqual([], created["prd_refs"])
        ticket = self.ok("get_ticket", self.scope())
        self.assertEqual([], ticket["prd_refs"])

    def test_invalid_refs_report_invalid_prd_ref_and_write_no_ticket_row(self):
        cases = [
            ("missing-entry", "PRD/PRD-001-测试.md", ["PRD-001#AC99"], "PRD-001#AC99"),
            ("body-mention-only", "PRD/PRD-001-测试.md", ["PRD-001#AC88"], "PRD-001#AC88"),
            ("number-mismatch", "PRD/PRD-002-另一份.md", ["PRD-001#AC17"], "PRD-001#AC17"),
            ("filename-without-number", "PRD/PRD.md", ["PRD-001#AC17"], "PRD-001#AC17"),
            ("bad-format", "PRD/PRD-001-测试.md", ["PRD-1#AC17"], "PRD-1#AC17"),
            ("duplicate", "PRD/PRD-001-测试.md", ["PRD-001#AC17", "PRD-001#AC17"], "PRD-001#AC17"),
            ("too-many", "PRD/PRD-001-测试.md", ["PRD-001#AC17"] * 51, "prd_refs"),
            ("not-a-list", "PRD/PRD-001-测试.md", "PRD-001#AC17", "prd_refs"),
            ("not-a-string", "PRD/PRD-001-测试.md", [123], "prd_refs[0]"),
        ]
        for label, prd_path, refs, needle in cases:
            with self.subTest(label=label):
                result = self.error("INVALID_PRD_REF", "create_ticket", {
                    "project_id": "p1", "title": "非法引用",
                    "deliverable": "不应落库",
                    "prd_path": prd_path, "criteria": CRITERIA, "prd_refs": refs,
                })
                self.assertIn(needle, result["error"]["message"])
                self.assertEqual(0, ticket_rows(self.db))


class PrdRefsReviseTest(PrdRefsBase):
    def test_revise_omitted_preserves_empty_clears_and_valid_overwrites(self):
        self.create(prd_refs=["PRD-001#AC17"])
        revised = self.ok("revise_ticket", self.scope(
            expected_revision=1, reason="不改引用",
            prd_path="PRD/PRD-001-测试.md", criteria=CRITERIA))
        self.assertEqual(["PRD-001#AC17"], revised["prd_refs"])
        self.assertEqual(["PRD-001#AC17"], self.ok("get_ticket", self.scope())["prd_refs"])

        cleared = self.ok("revise_ticket", self.scope(
            expected_revision=1, reason="清空引用",
            prd_path="PRD/PRD-001-测试.md", criteria=CRITERIA, prd_refs=[]))
        self.assertEqual([], cleared["prd_refs"])
        self.assertEqual([], self.ok("get_ticket", self.scope())["prd_refs"])

        overwritten = self.ok("revise_ticket", self.scope(
            expected_revision=1, reason="覆盖引用",
            prd_path="PRD/PRD-001-测试.md", criteria=CRITERIA, prd_refs=["PRD-001#R07"]))
        self.assertEqual(["PRD-001#R07"], overwritten["prd_refs"])
        self.assertEqual(["PRD-001#R07"], self.ok("get_ticket", self.scope())["prd_refs"])

    def test_revise_invalid_refs_are_rejected_without_changing_the_ticket(self):
        self.create(prd_refs=["PRD-001#AC17"])
        self.error("INVALID_PRD_REF", "revise_ticket", self.scope(
            expected_revision=1, reason="非法引用",
            prd_path="PRD/PRD-001-测试.md", criteria=CRITERIA, prd_refs=["PRD-001#AC99"]))
        ticket = self.ok("get_ticket", self.scope())
        self.assertEqual(["PRD-001#AC17"], ticket["prd_refs"])
        self.assertEqual("PRD/PRD-001-测试.md", ticket["prd_path"])

    def test_changing_prd_path_with_mismatched_existing_refs_is_rejected_atomically(self):
        self.create(prd_refs=["PRD-001#AC17"])
        result = self.error("INVALID_PRD_REF", "revise_ticket", self.scope(
            expected_revision=1, reason="换依据文档但不改引用",
            prd_path="PRD/PRD-002-另一份.md", criteria=CRITERIA))
        self.assertIn("PRD-001#AC17", result["error"]["message"])
        ticket = self.ok("get_ticket", self.scope())
        self.assertEqual("PRD/PRD-001-测试.md", ticket["prd_path"])
        self.assertEqual(["PRD-001#AC17"], ticket["prd_refs"])

        fixed = self.ok("revise_ticket", self.scope(
            expected_revision=1, reason="换文档并修正引用",
            prd_path="PRD/PRD-002-另一份.md", criteria=CRITERIA, prd_refs=["PRD-002#AC17"]))
        self.assertEqual(["PRD-002#AC17"], fixed["prd_refs"])
        ticket = self.ok("get_ticket", self.scope())
        self.assertEqual("PRD/PRD-002-另一份.md", ticket["prd_path"])
        self.assertEqual(["PRD-002#AC17"], ticket["prd_refs"])

        cleared = self.ok("revise_ticket", self.scope(
            expected_revision=1, reason="换回文档并清空引用",
            prd_path="PRD/PRD-001-测试.md", criteria=CRITERIA, prd_refs=[]))
        self.assertEqual([], cleared["prd_refs"])

    def test_changing_prd_path_with_empty_refs_is_allowed(self):
        self.create()
        revised = self.ok("revise_ticket", self.scope(
            expected_revision=1, reason="空引用换文档",
            prd_path="PRD/PRD-002-另一份.md", criteria=CRITERIA))
        self.assertEqual([], revised["prd_refs"])
        self.assertEqual("PRD/PRD-002-另一份.md", self.ok("get_ticket", self.scope())["prd_path"])


class PrdRefsMigrationTest(PrdRefsBase):
    def test_init_creates_prd_refs_column_at_current_schema(self):
        fresh = self.root / "fresh.sqlite3"
        result = Center(fresh).execute("init", {})
        self.assertTrue(result["ok"], result)
        self.assertEqual(SCHEMA_VERSION, result["result"]["schema_version"])
        self.assertIn("prd_refs", columns(fresh, "tickets"))
        self.assertEqual(SCHEMA_VERSION, user_version(fresh))

    def test_sixteen_to_seventeen_keeps_old_rows_null_and_normalises_to_empty(self):
        created = self.create()
        conn = sqlite3.connect(self.db)
        try:
            conn.execute("ALTER TABLE tickets DROP COLUMN prd_refs")
            # 18 才加的 attempts.executor_device 也要去掉，否则这不是真正的 v16 形状。
            conn.execute("ALTER TABLE attempts DROP COLUMN executor_device")
            conn.execute("PRAGMA user_version=16")
            conn.commit()
        finally:
            conn.close()
        self.assertNotIn("prd_refs", columns(self.db, "tickets"))
        self.assertEqual(16, user_version(self.db))

        result = Center(self.db).execute("migrate", {}, "migrate-16-17")
        self.assertTrue(result["ok"], result)
        self.assertEqual(16, result["result"]["from_version"])
        self.assertEqual(SCHEMA_VERSION, result["result"]["schema_version"])
        self.assertTrue(result["result"]["migrated"])
        self.assertEqual(SCHEMA_VERSION, user_version(self.db))
        self.assertIn("prd_refs", columns(self.db, "tickets"))

        conn = sqlite3.connect(self.db)
        try:
            raw = conn.execute("SELECT prd_refs FROM tickets WHERE id=?", (created["id"],)).fetchone()[0]
        finally:
            conn.close()
        self.assertIsNone(raw, "存量行必须留 NULL，不能编造引用")
        ticket = self.ok("get_ticket", self.scope())
        self.assertEqual([], ticket["prd_refs"])

        again = Center(self.db).execute("migrate", {}, "migrate-again")
        self.assertTrue(again["ok"], again)
        self.assertFalse(again["result"]["migrated"])
        self.assertIn("已是最新", again["result"]["message"])
        self.assertEqual(SCHEMA_VERSION, user_version(self.db))

    def test_sixteen_header_with_prd_refs_is_rejected_untouched(self):
        fresh = self.root / "shape-16.sqlite3"
        Center(fresh).execute("init", {}, "init-shape")
        conn = sqlite3.connect(fresh)
        try:
            conn.execute("PRAGMA user_version=16")
            conn.commit()
        finally:
            conn.close()
        before = fresh.read_bytes()
        result = Center(fresh).execute("migrate", {}, "migrate-shape")
        self.assertFalse(result["ok"], result)
        self.assertEqual("SCHEMA_MISMATCH", result["error"]["code"])
        self.assertEqual(16, user_version(fresh))
        self.assertEqual(before, fresh.read_bytes())

    def test_bad_json_in_prd_refs_keeps_raw_text_and_records_warning(self):
        created = self.create(prd_refs=["PRD-001#AC17"])
        conn = sqlite3.connect(self.db)
        try:
            conn.execute("UPDATE tickets SET prd_refs=? WHERE id=?", ("不是 JSON", created["id"]))
            conn.commit()
        finally:
            conn.close()
        ticket = self.ok("get_ticket", self.scope())
        self.assertEqual(["不是 JSON"], ticket["prd_refs"])
        warnings = [item for item in ticket.get("decode_warnings", []) if item.get("field") == "prd_refs"]
        self.assertEqual(1, len(warnings), ticket.get("decode_warnings"))


if __name__ == "__main__":
    unittest.main()

"""PRD-013 R11：判据反处方闸门（create_ticket 与 revise_ticket 同一道入口）。

只拦两类窄模式：开单时不存在的新测试文件路径（tests/ 或 tools/test_ 下的
.py/.mjs/.js）与工艺计数（如「至少 N 条反向注入」）。结果判据、判断类加反例、
开单前已存在的回归命令与新增文档交付物照常放行。
"""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from task_center import Center

CRITERIA_GOOD = "含 `python tools/run_tests.py` 且退出码 0"
CRITERIA_JUDGEMENT = "判断类：两份清单口径是否一致；反例：同一数字两处写成不同值"


class PrescriptiveGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.project = self.root / "中文项目"
        self.project.mkdir()
        (self.project / "PRD.md").write_text("需求第一版", encoding="utf-8")
        self.db = self.root / "center.sqlite3"
        self.center = Center(self.db)
        self.counter = 0
        self.ids = {}
        self.ok("init")
        self.ok("register_project", {"project_id": "p1", "name": "项目一", "root": str(self.project)})

    def call(self, op, payload=None, request_id=None):
        self.counter += 1
        return self.center.execute(op, self.resolve(payload or {}), request_id or f"req-{self.counter}")

    def resolve(self, payload):
        alias = payload.get("ticket_id")
        real = self.ids.get(alias) if isinstance(alias, str) else None
        return {**payload, "ticket_id": real} if real else payload

    def tid(self, alias="t1"):
        return self.ids[alias]

    def ok(self, op, payload=None, request_id=None):
        result = self.call(op, payload, request_id)
        self.assertTrue(result["ok"], result)
        return result["result"]

    def error(self, code, op, payload=None, request_id=None):
        result = self.call(op, payload, request_id)
        self.assertFalse(result["ok"], result)
        self.assertEqual(code, result["error"]["code"], result)
        return result

    def ticket_payload(self, criteria=None):
        return {
            "project_id": "p1", "title": "整理检查清单",
            "deliverable": "一份逐项可勾选的检查清单",
            "prd_path": "PRD.md",
            "criteria": [{"id": "C1", "text": CRITERIA_GOOD}] if criteria is None else criteria,
        }

    def ticket(self, alias="t1", criteria=None):
        created = self.ok("create_ticket", self.ticket_payload(criteria))
        self.ids[alias] = created["id"]
        return created

    def scope(self, ticket_id="t1", project_id="p1", **extra):
        return {"project_id": project_id, "ticket_id": ticket_id, **extra}

    def rows(self, sql, args=()):
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        try:
            return [dict(row) for row in conn.execute(sql, args)]
        finally:
            conn.close()

    # --- 反例：处方型判据被拒 ---------------------------------------------

    def test_new_test_file_path_rejected_at_create(self):
        result = self.error(
            "CRITERIA_PRESCRIPTIVE", "create_ticket",
            self.ticket_payload([{"id": "C1", "text": "含 `python -m unittest tests/test_new_rule.py` 且退出码 0"}]),
            "presc-create")
        self.assertIn("C1", result["error"]["message"])
        self.assertIn("tests/test_new_rule.py", result["error"]["message"])
        self.assertEqual([], self.ok("list_tickets")["items"])
        self.assertEqual([], self.rows("SELECT * FROM requests WHERE id='presc-create'"))
        rejected = self.rows("SELECT * FROM events WHERE operation='create_ticket'")
        self.assertEqual(1, len(rejected))
        self.assertIsNone(rejected[0]["ticket_id"])
        self.assertEqual("CRITERIA_PRESCRIPTIVE", json.loads(rejected[0]["detail"])["rejected"])

    def test_new_test_file_path_variants_rejected(self):
        variants = [
            "跑 `node tests/new_flow.mjs` 退出 0",
            "跑 `node tools/test_new_flow.js` 退出 0",
            "跑 `python tools/test_new_flow.py` 退出 0",
            "含 `python tools/run_tests.py` 退出 0，并补测试文件 tests/sub/new_case.py",
        ]
        for text in variants:
            with self.subTest(text=text):
                self.error("CRITERIA_PRESCRIPTIVE", "create_ticket",
                           self.ticket_payload([{"id": "C2", "text": text}]))

    def test_path_forms_and_nested_rejected(self):
        project_abs = str(self.project).replace("\\", "/")
        variants = [
            "含 `python -m unittest ./tests/test_new_rule.py` 且退出码 0",
            "含 `python -m unittest tests/sub/deep/new_case.py` 且退出码 0",
            "含 `python -m unittest tests\\sub\\new_case.py` 且退出码 0",
            f"含 `python -m unittest {project_abs}/tests/test_absent_abs.py` 且退出码 0",
            "含 `node tools/test_new_flow.mjs` 且退出码 0",
        ]
        for text in variants:
            with self.subTest(text=text):
                result = self.error("CRITERIA_PRESCRIPTIVE", "create_ticket",
                                    self.ticket_payload([{"id": "C2", "text": text}]))
                self.assertIn("C2", result["error"]["message"])

    def test_shape_errors_win_over_prescriptive(self):
        # 同一批判据：整批先报判断类的 CRITERIA_NOT_JUDGEABLE，再跑反处方闸门。
        prescriptive = {"id": "C1", "text": "含 `python -m unittest tests/test_new_rule.py` 且退出码 0"}
        plain = {"id": "C2", "text": "检查一下文档是否准确"}
        for criteria in ([prescriptive, plain], [plain, prescriptive]):
            with self.subTest(criteria=[c["id"] for c in criteria]):
                result = self.error("CRITERIA_NOT_JUDGEABLE", "create_ticket",
                                    self.ticket_payload(criteria))
                self.assertIn("C2", result["error"]["message"])
        self.assertEqual([], self.ok("list_tickets")["items"])
        # 结构错误（缺 id）排在最前，仍报 INVALID_INPUT。
        self.error("INVALID_INPUT", "create_ticket",
                   self.ticket_payload([prescriptive, {"text": "缺少 id"}]))

    def test_craft_count_rejected(self):
        variants = [
            "含 `python tools/run_tests.py` 且退出码 0，至少 3 条反向注入",
            "覆盖 5 条反向用例并跑 `python tools/run_tests.py` 退出 0",
            "反向注入不少于 2 条，跑 `python tools/run_tests.py` 退出 0",
        ]
        for text in variants:
            with self.subTest(text=text):
                self.error("CRITERIA_PRESCRIPTIVE", "create_ticket",
                           self.ticket_payload([{"id": "C3", "text": text}]))

    def test_revise_ticket_rejected_and_nothing_written(self):
        self.ticket("t1")
        before = self.ok("get_ticket", self.scope("t1"))
        result = self.error(
            "CRITERIA_PRESCRIPTIVE", "revise_ticket",
            {**self.scope("t1", expected_revision=before["revision"]),
             "reason": "改成新建测试文件", "prd_path": "PRD.md",
             "criteria": [{"id": "C2", "text": "跑 `python tests/test_new_gate.py` 退出 0"}]})
        self.assertIn("C2", result["error"]["message"])
        after = self.ok("get_ticket", self.scope("t1"))
        self.assertEqual(before["criteria"], after["criteria"])
        self.assertEqual(before["criteria_version"], after["criteria_version"])
        self.assertEqual(before["revision"], after["revision"])

    def test_revise_ticket_shape_error_wins_over_prescriptive(self):
        self.ticket("t1")
        before = self.ok("get_ticket", self.scope("t1"))
        result = self.error(
            "CRITERIA_NOT_JUDGEABLE", "revise_ticket",
            {**self.scope("t1", expected_revision=before["revision"]),
             "reason": "混合条目", "prd_path": "PRD.md",
             "criteria": [
                 {"id": "C1", "text": "跑 `python tests/test_new_gate.py` 退出 0"},
                 {"id": "C2", "text": "看看是否合理"},
             ]})
        self.assertIn("C2", result["error"]["message"])
        after = self.ok("get_ticket", self.scope("t1"))
        self.assertEqual(before["criteria"], after["criteria"])
        self.assertEqual(before["criteria_version"], after["criteria_version"])

    def test_revise_ticket_rejects_craft_count(self):
        self.ticket("t1")
        before = self.ok("get_ticket", self.scope("t1"))
        self.error("CRITERIA_PRESCRIPTIVE", "revise_ticket",
                   {**self.scope("t1", expected_revision=before["revision"]),
                    "reason": "加工艺计数", "prd_path": "PRD.md",
                    "criteria": [{"id": "C1", "text": "含 `python tools/run_tests.py` 且退出码 0，至少 4 条反向注入"}]})
        self.assertEqual(before["criteria_version"],
                         self.ok("get_ticket", self.scope("t1"))["criteria_version"])

    # --- 白例：合法结果判据照常放行 ---------------------------------------

    def test_existing_regression_command_and_judgement_pass(self):
        created = self.ticket(criteria=[
            {"id": "C1", "text": CRITERIA_GOOD},
            {"id": "C2", "text": CRITERIA_JUDGEMENT},
        ])
        self.assertEqual("ready", created["state"])

    def test_existing_test_file_path_passes(self):
        tests = self.project / "tests"
        tests.mkdir()
        (tests / "test_old.py").write_text("pass", encoding="utf-8")
        tools = self.project / "tools"
        tools.mkdir()
        (tools / "test_old.py").write_text("pass", encoding="utf-8")
        nested = tests / "sub"
        nested.mkdir()
        (nested / "test_deep.py").write_text("pass", encoding="utf-8")
        absolute = str(tests / "test_old.py").replace("\\", "/")
        created = self.ticket(criteria=[
            {"id": "C1", "text": "含 `python -m unittest tests/test_old.py` 且退出码 0"},
            {"id": "C2", "text": "含 `python tools/test_old.py` 且退出码 0"},
            {"id": "C3", "text": "含 `python -m unittest ./tests/test_old.py` 且退出码 0"},
            {"id": "C4", "text": f"含 `python -m unittest {absolute}` 且退出码 0"},
            {"id": "C5", "text": "含 `python -m unittest tests/sub/test_deep.py` 且退出码 0"},
        ])
        self.assertEqual(5, len(created["criteria"]))

    def test_existing_workspace_test_file_passes_for_business_project(self):
        # 业务项目的单引用工作区里已经存在的回归脚本，不算「要新建的测试文件」。
        created = self.ticket(criteria=[
            {"id": "C1", "text": "含 `python tools/test_start_ticket.py` 且退出码 0"}])
        self.assertEqual("ready", created["state"])

    def test_new_document_deliverable_passes(self):
        created = self.ticket(criteria=[
            {"id": "C1", "text": "含 `python tools/doc_gate.py tasks/plan-999-新计划.md` 且退出码 0"},
            {"id": "C2", "text": "判断类：新文档写清目标与边界；反例：只写标题没有正文"},
        ])
        self.assertEqual("ready", created["state"])

    def test_non_test_paths_and_plain_counts_pass(self):
        self.ticket(criteria=[
            {"id": "C1", "text": "含 `python tools/doc_gate.py docs/new-guide.md` 且退出码 0"},
            {"id": "C2", "text": "含 `python tools/run_tests.py` 且退出码 0，覆盖 3 个场景"},
            {"id": "C3", "text": "判断类：文档里提到 tests/example.py 时有引用说明；反例：裸引文件名"},
            {"id": "C4", "text": "含 `python tools/check.py` 且退出码 0，检查 tools/helper.py 的输出"},
        ])

    def test_revise_ticket_allows_result_criterion(self):
        self.ticket("t1")
        before = self.ok("get_ticket", self.scope("t1"))
        revised = self.ok("revise_ticket", {
            **self.scope("t1", expected_revision=before["revision"]),
            "reason": "改成结果判据", "prd_path": "PRD.md",
            "criteria": [{"id": "C1", "text": "含 `python tools/run_tests.py` 且退出码 0，全部用例通过"}]})
        self.assertEqual(2, revised["criteria_version"]["to"])

    def test_legacy_prescriptive_criteria_not_rejudged(self):
        conn = sqlite3.connect(self.db)
        try:
            conn.execute(
                "INSERT INTO tickets(id,project_id,title,deliverable,prd_path,prd_sha256,criteria,revision,state,"
                "current_attempt,created_at) VALUES ('LEGACY','p1','历史单','一份旧清单','PRD.md',?,"
                "'[{\"id\":\"C1\",\"text\":\"跑 `python tests/test_new_old.py` 退出 0，至少 3 条反向注入\"}]',"
                "1,'done',NULL,?)",
                ("0" * 64, "2026-01-01T00:00:00+00:00"))
            conn.commit()
        finally:
            conn.close()
        read = self.ok("get_ticket", self.scope("LEGACY"))
        self.assertIn("test_new_old.py", read["criteria"][0]["text"])
        self.assertIn("LEGACY", [item["id"] for item in self.ok("list_tickets")["items"]])


if __name__ == "__main__":
    unittest.main()

"""项目登记面：能列出来，登记错了能撤掉，撤不掉时说明原因。

误登记曾经是不可撤销的：`register_project` 没有反操作，全局化之后每个会话都能登记，
代价从「无所谓」变成「永久」。这一组用例锁住撤销路径与它的保护条件。

`RootIsIdentityTest` 那一组锁另一件事：`root` 是身份、`project_id` 是标签
（PRD-009 §4.4 / AC05）——同一 root 重复登记复用原记录且不改标签，开单不要求先登记。
"""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from task_center import Center


class RegistryCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.alpha = self.root / "项目甲"
        self.beta = self.root / "项目乙"
        for path in (self.alpha, self.beta):
            path.mkdir()
            (path / "PRD.md").write_text("需求第一版", encoding="utf-8")
        self.db = self.root / "center.sqlite3"
        self.center = Center(self.db)
        self.counter = 0
        # 库发号之后，测试里仍用 t1 这类短名指代工单；resolve() 发请求前换成库发的号。
        self.ids = {}
        self.ok("init")
        self.ok("register_project", {"project_id": "alpha", "name": "甲", "root": str(self.alpha)})

    def call(self, operation, payload=None, request_id=None):
        self.counter += 1
        return self.center.execute(operation, self.resolve(payload or {}), request_id or f"req-{self.counter}")

    def resolve(self, payload):
        """把 payload 里的短名换成库发的工单号（create_ticket 不再收自报号）。"""
        alias = payload.get("ticket_id")
        real = self.ids.get(alias) if isinstance(alias, str) else None
        return {**payload, "ticket_id": real} if real else payload

    def tid(self, alias="t1"):
        return self.ids[alias]

    def ok(self, operation, payload=None, request_id=None):
        result = self.call(operation, payload, request_id)
        self.assertTrue(result["ok"], result)
        return result["result"]

    def error(self, code, operation, payload=None, request_id=None):
        result = self.call(operation, payload, request_id)
        self.assertFalse(result["ok"], result)
        self.assertEqual(code, result["error"]["code"], result)
        return result["error"]

    def ticket(self, alias="t1", project="alpha"):
        created = self.ok("create_ticket", self.ticket_payload(project))
        self.ids[alias] = created["id"]
        return created

    def ticket_payload(self, project, root=None):
        payload = {
            "project_id": project, "title": "整理检查清单",
            "deliverable": "一份逐项可勾选的检查清单", "prd_path": "PRD.md",
            "criteria": [{"id": "C1", "text": "含 `python tools/run_tests.py` 且退出码 0"}],
        }
        if root is not None:
            payload["root"] = str(root)
        return payload

    def labels(self):
        return [(item["project_id"], item["name"]) for item in self.ok("list_projects")["items"]]


class ProjectRegistryTest(RegistryCase):
    def test_list_projects_returns_every_registration(self):
        self.ok("register_project", {"project_id": "beta", "name": "乙", "root": str(self.beta)})
        listed = self.ok("list_projects")
        self.assertEqual({"alpha", "beta"}, {item["project_id"] for item in listed["items"]})
        roots = {Path(item["root"]) for item in listed["items"]}
        self.assertEqual({Path(self.alpha).resolve(), Path(self.beta).resolve()}, roots)

    def test_unregister_frees_the_root_for_a_corrected_registration(self):
        self.ok("unregister_project", {"project_id": "alpha"})
        self.assertEqual([], self.ok("list_projects")["items"])
        self.error("NOT_FOUND", "create_ticket", {
            "project_id": "alpha", "title": "任务",
            "deliverable": "一份清单", "prd_path": "PRD.md",
            "criteria": [{"id": "C1", "text": "含 `python -m task_center --help` 且退出码 0"}],
        })
        # 撤销的意义在于同一个路径能重新登记，且名字可以换掉。
        self.ok("register_project", {"project_id": "alpha-fixed", "name": "甲（修正）", "root": str(self.alpha)})
        self.assertEqual(["alpha-fixed"], [item["project_id"] for item in self.ok("list_projects")["items"]])

    def test_unregister_refuses_while_tickets_refer_to_the_project(self):
        self.ticket()
        error = self.error("PROJECT_HAS_TICKETS", "unregister_project", {"project_id": "alpha"})
        self.assertIn(self.tid("t1"), error["message"])
        self.assertEqual(["alpha"], [item["project_id"] for item in self.ok("list_projects")["items"]])

    def test_unregister_unknown_project_reports_not_found(self):
        self.error("NOT_FOUND", "unregister_project", {"project_id": "ghost"})

    def test_ticket_stays_readable_after_unregistering_an_empty_project(self):
        self.ok("register_project", {"project_id": "beta", "name": "乙", "root": str(self.beta)})
        self.ticket("t1", "alpha")
        self.ok("unregister_project", {"project_id": "beta"})
        self.assertEqual(self.tid("t1"),
                         self.ok("get_ticket", {"project_id": "alpha", "ticket_id": self.tid("t1")})["id"])


class RootIsIdentityTest(RegistryCase):
    """`root` 是身份、`project_id` 是标签（PRD-009 §4.4 / AC05）。

    这组用例锁两件事：同一 root 重复登记复用原记录且不改已有标签；开单不要求先登记，
    但已登记的 root 不能被另一张单悄悄换掉。
    """

    def test_same_root_reuses_the_original_record_and_keeps_its_label(self):
        again = self.ok("register_project", {"project_id": "alpha-alias", "name": "别名", "root": str(self.alpha)})
        self.assertEqual("alpha", again["project_id"])
        self.assertEqual("甲", again["name"])
        self.assertTrue(again["reused"])
        # 只有一行，且标签没被第二次调用改掉。
        self.assertEqual([("alpha", "甲")], self.labels())

    def test_repeat_registration_of_every_root_leaves_one_row_each(self):
        for pid, path, name in (("beta", self.beta, "乙"), ("beta-again", self.beta, "别的名字")):
            self.ok("register_project", {"project_id": pid, "name": name, "root": str(path)})
        self.assertEqual([("alpha", "甲"), ("beta", "乙")], self.labels())

    def test_create_ticket_with_root_registers_the_project_on_the_way(self):
        ticket = self.ok("create_ticket", self.ticket_payload("beta", self.beta))
        self.assertEqual("beta", ticket["project_id"])
        # 名字默认取目录名，不要求调用方另外起一个。
        self.assertEqual([("alpha", "甲"), ("beta", "项目乙")], self.labels())

    def test_create_ticket_without_root_still_reports_not_found(self):
        error = self.error("NOT_FOUND", "create_ticket", self.ticket_payload("beta"))
        self.assertIn("root", error["message"])
        self.assertEqual([("alpha", "甲")], self.labels())

    def test_create_ticket_with_matching_root_keeps_the_existing_record(self):
        ticket = self.ok("create_ticket", self.ticket_payload("alpha", self.alpha))
        self.assertEqual("alpha", ticket["project_id"])
        self.assertEqual([("alpha", "甲")], self.labels())

    def test_create_ticket_with_different_root_reports_mismatch_and_changes_nothing(self):
        before = self.ok("list_projects")["items"]
        self.error("ROOT_MISMATCH", "create_ticket", self.ticket_payload("alpha", self.beta))
        self.assertEqual(before, self.ok("list_projects")["items"])
        self.assertEqual([], self.ok("list_tickets")["items"])

    def test_create_ticket_cannot_claim_a_root_owned_by_another_label(self):
        self.ok("register_project", {"project_id": "beta", "name": "乙", "root": str(self.beta)})
        self.error("ROOT_MISMATCH", "create_ticket", self.ticket_payload("gamma", self.beta))
        self.assertEqual([("alpha", "甲"), ("beta", "乙")], self.labels())

    def test_same_directory_name_under_two_roots_stays_two_rows(self):
        # Cindy 列表里有六个 `bots/*/workspace`：名字撞车不影响身份，路径分开就分开。
        shared = [self.root / "bots" / name / "workspace" for name in ("a", "b")]
        for path in shared:
            path.mkdir(parents=True)
            (path / "PRD.md").write_text("需求", encoding="utf-8")
        for pid, path in zip(("buddy-a", "buddy-b"), shared):
            self.ok("register_project", {"project_id": pid, "name": "workspace", "root": str(path)})
        rows = [(item["project_id"], item["root"]) for item in self.ok("list_projects")["items"]
                if item["project_id"].startswith("buddy-")]
        self.assertEqual({"buddy-a", "buddy-b"}, {pid for pid, _ in rows})
        self.assertEqual(2, len({root for _, root in rows}))

    def test_auto_registration_rolls_back_when_the_ticket_fails(self):
        # 一张单一次事务：建单没成，刚记的那一行也不该留下。
        self.error("FILE_NOT_FOUND", "create_ticket", {
            "project_id": "beta", "title": "任务", "deliverable": "一份清单",
            "prd_path": "不存在的文件.md", "criteria": [{"id": "C1", "text": "含 `python -m task_center --help` 且退出码 0"}],
            "root": str(self.beta),
        })
        self.assertEqual([("alpha", "甲")], self.labels())

    def test_project_id_cannot_be_pointed_at_a_second_directory(self):
        # C4 的正例：两个目录各登一次，第二次重名报 CONFLICT，第一次记录不动。
        self.ok("register_project", {"project_id": "beta", "name": "乙", "root": str(self.beta)})
        self.error("CONFLICT", "register_project", {"project_id": "alpha", "name": "甲", "root": str(self.beta)})
        self.assertEqual([("alpha", "甲"), ("beta", "乙")], self.labels())

    def test_conflicting_label_on_an_unregistered_root_is_conflict_not_reuse(self):
        # alpha 已指向项目甲；再拿 alpha 去登项目乙（未登记）不能当「重复登记」静默复用。
        self.error("CONFLICT", "register_project", {"project_id": "alpha", "name": "甲", "root": str(self.beta)})
        self.assertEqual([("alpha", "甲")], self.labels())


class RenameProjectTest(RegistryCase):
    """显示名可改，身份不动（AW-115）。

    起因是 `projects.name` 写错之后没有正当途径改：`unregister_project` 对有工单的项目
    直接报 `PROJECT_HAS_TICKETS`（cindy-harmony 名下 70 张），而进度页读的就是这名字。
    这一组锁三件事：改名只动 `name`、非法输入一行不写、改过的事在 events 里查得到。
    """

    def project_row(self, project_id="alpha"):
        conn = sqlite3.connect(str(self.db))
        self.addCleanup(conn.close)
        conn.row_factory = sqlite3.Row
        return conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()

    def rename_events(self):
        conn = sqlite3.connect(str(self.db))
        self.addCleanup(conn.close)
        rows = conn.execute("SELECT detail FROM events WHERE operation='rename_project' ORDER BY id")
        return [json.loads(detail) for (detail,) in rows]

    def test_rename_changes_only_the_display_name(self):
        ticket = self.ticket()
        before = dict(self.project_row())
        result = self.ok("rename_project", {"project_id": "alpha", "name": "甲（正式）"})
        self.assertEqual("甲", result["old_name"])
        self.assertEqual("甲（正式）", result["name"])
        self.assertEqual("alpha", result["project_id"])
        after = dict(self.project_row())
        # name 变了，其余逐字不动：id / root / next_number 都是身份与发号盘。
        self.assertEqual("甲（正式）", after["name"])
        self.assertEqual({k: v for k, v in before.items() if k != "name"},
                         {k: v for k, v in after.items() if k != "name"})
        self.assertEqual([("alpha", "甲（正式）")], self.labels())
        # 工单还挂在同一个 project_id 下，改完照样读得出来。
        self.assertEqual(ticket["id"], self.ok("get_ticket", {"project_id": "alpha",
                                                              "ticket_id": self.tid()})["id"])

    def test_rename_keeps_the_next_number_plate(self):
        self.ticket()
        plate = self.project_row()["next_number"]
        self.ok("rename_project", {"project_id": "alpha", "name": "甲二"})
        self.assertEqual(plate, self.project_row()["next_number"])
        # 发号接着原来的盘子走，不从 1 重来。
        second = self.ticket("t2")
        self.assertEqual(f"ALPHA-{plate:03d}", second["id"])

    def test_rename_writes_an_event_with_old_and_new_name(self):
        self.ok("rename_project", {"project_id": "alpha", "name": "甲三", "changed_by": "sess-1"})
        details = [row["result"] for row in self.rename_events() if "result" in row]
        self.assertEqual(1, len(details), details)
        self.assertEqual("甲", details[0]["old_name"])
        self.assertEqual("甲三", details[0]["name"])
        self.assertEqual("sess-1", details[0]["changed_by"])

    def test_empty_name_is_rejected_and_nothing_is_written(self):
        for bad in ("", "   ", None):
            payload = {"project_id": "alpha", "name": bad}
            self.error("INVALID_INPUT", "rename_project", payload)
        self.assertEqual("甲", self.project_row()["name"])
        self.assertEqual([("alpha", "甲")], self.labels())
        self.assertEqual([], [row for row in self.rename_events() if "result" in row])

    def test_over_long_name_is_rejected_and_nothing_is_written(self):
        self.error("INVALID_INPUT", "rename_project", {"project_id": "alpha", "name": "字" * 201})
        self.assertEqual("甲", self.project_row()["name"])
        self.assertEqual([], [row for row in self.rename_events() if "result" in row])
        # 边界那一条是收的：200 个字进得去。
        self.ok("rename_project", {"project_id": "alpha", "name": "字" * 200})
        self.assertEqual("字" * 200, self.project_row()["name"])

    def test_unknown_project_is_rejected_and_nothing_is_written(self):
        self.error("NOT_FOUND", "rename_project", {"project_id": "ghost", "name": "甲四"})
        self.assertEqual([("alpha", "甲")], self.labels())
        self.assertEqual([], [row for row in self.rename_events() if "result" in row])


class RelocateProjectTest(RegistryCase):
    """换根不改身份（AW-154）。

    起因是 2026-11-24 要把 heartopia-script-evolution 从 C: 挪到 D:：`root` 是身份，
    改它以前只能「撤销 → 重新登记」，而 `unregister_project` 对名下有工单的项目直接报
    `PROJECT_HAS_TICKETS`——两条叠起来等于「有工单的项目永远改不了根」。这一组锁三件事：
    有工单时也迁得成、迁完身份与发号盘不动、根被别的项目占着时一行不写。
    """

    def setUp(self):
        super().setUp()
        self.moved = self.root / "项目甲（新位置）"
        self.moved.mkdir()
        (self.moved / "PRD.md").write_text("需求第二版", encoding="utf-8")

    def project_row(self, project_id="alpha"):
        conn = sqlite3.connect(str(self.db))
        self.addCleanup(conn.close)
        conn.row_factory = sqlite3.Row
        return conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()

    def relocate_events(self):
        conn = sqlite3.connect(str(self.db))
        self.addCleanup(conn.close)
        rows = conn.execute("SELECT detail FROM events WHERE operation='relocate_project' ORDER BY id")
        return [json.loads(detail) for (detail,) in rows]

    def test_relocate_with_tickets_moves_only_the_root(self):
        # 有工单也迁得成——这正是撤销→重登记走不通的那条路。
        ticket = self.ticket()
        before = dict(self.project_row())
        result = self.ok("relocate_project", {"project_id": "alpha", "new_root": str(self.moved)})
        self.assertEqual("alpha", result["project_id"])
        self.assertEqual(Path(self.alpha).resolve(), Path(result["old_root"]).resolve())
        self.assertEqual(Path(self.moved).resolve(), Path(result["root"]).resolve())
        self.assertTrue(result["relocated"])
        # 只有 root 这一列变了：id / name / next_number 逐字不动。
        after = dict(self.project_row())
        self.assertEqual(Path(self.moved).resolve(), Path(after["root"]).resolve())
        self.assertEqual({k: v for k, v in before.items() if k != "root"},
                         {k: v for k, v in after.items() if k != "root"})
        # 工单还挂在同一个 project_id 下，历史字段一个没动，读得出来。
        self.assertEqual(ticket["id"], self.ok("get_ticket", {"project_id": "alpha",
                                                              "ticket_id": self.tid()})["id"])
        conn = sqlite3.connect(str(self.db))
        self.addCleanup(conn.close)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT project_id FROM tickets WHERE id=?", (self.tid(),)).fetchone()
        self.assertEqual("alpha", row["project_id"])

    def test_relocate_keeps_the_number_plate_and_the_name(self):
        self.ok("register_project", {"project_id": "beta", "name": "乙", "root": str(self.beta)})
        self.ticket()
        plate = self.project_row()["next_number"]
        self.ok("relocate_project", {"project_id": "alpha", "new_root": str(self.moved)})
        self.assertEqual(plate, self.project_row()["next_number"])
        self.assertEqual("甲", self.project_row()["name"])
        # 发号接着原来的盘子走，不从 1 重来；列表里仍是两行，路径各是新的。
        second = self.ticket("t2")
        self.assertEqual(f"ALPHA-{plate:03d}", second["id"])
        self.assertEqual([("alpha", "甲"), ("beta", "乙")], self.labels())

    def test_relocate_refuses_a_root_owned_by_another_project(self):
        # 根是身份：两个项目不能指同一个目录，被拒时两边都不动。
        self.ok("register_project", {"project_id": "beta", "name": "乙", "root": str(self.beta)})
        before = self.ok("list_projects")["items"]
        self.error("CONFLICT", "relocate_project", {"project_id": "alpha", "new_root": str(self.beta)})
        self.assertEqual(before, self.ok("list_projects")["items"])
        self.assertEqual([], [row for row in self.relocate_events() if "result" in row])

    def test_relocate_to_the_same_root_changes_nothing(self):
        result = self.ok("relocate_project", {"project_id": "alpha", "new_root": str(self.alpha)})
        self.assertFalse(result["relocated"])
        self.assertEqual(Path(self.alpha).resolve(), Path(self.project_row()["root"]).resolve())

    def test_relocate_refuses_a_missing_directory_and_writes_nothing(self):
        self.ticket()
        self.error("FILE_NOT_FOUND", "relocate_project",
                   {"project_id": "alpha", "new_root": str(self.root / "不存在")})
        self.assertEqual(Path(self.alpha).resolve(), Path(self.project_row()["root"]).resolve())
        self.assertEqual([], [row for row in self.relocate_events() if "result" in row])

    def test_relocate_refuses_a_relative_root_and_writes_nothing(self):
        self.error("INVALID_INPUT", "relocate_project", {"project_id": "alpha", "new_root": "相对路径"})
        self.assertEqual(Path(self.alpha).resolve(), Path(self.project_row()["root"]).resolve())

    def test_unknown_project_is_rejected_and_nothing_is_written(self):
        self.error("NOT_FOUND", "relocate_project", {"project_id": "ghost", "new_root": str(self.moved)})
        self.assertEqual([], [row for row in self.relocate_events() if "result" in row])

    def test_relocate_writes_an_event_with_old_and_new_root(self):
        self.ok("relocate_project", {"project_id": "alpha", "new_root": str(self.moved)})
        details = [row["result"] for row in self.relocate_events() if "result" in row]
        self.assertEqual(1, len(details), details)
        self.assertEqual(Path(self.alpha).resolve(), Path(details[0]["old_root"]).resolve())
        self.assertEqual(Path(self.moved).resolve(), Path(details[0]["root"]).resolve())


class ArchiveProjectTest(RegistryCase):
    """项目归档（AW-234）：真归档态、新建与领取都被拒、历史照常可读。

    归档态记在 `archive_project` 的成功事件里，`list_projects` 从它还原；没有新列，
    所以归档旧项目时不会把还没合入新代码的 master 挡在 SCHEMA_MISMATCH。
    这一组锁四件事：列表能区分已归档与未归档；已归档项目 create_ticket 与 claim_ticket
    都被拒且说明原因；未归档项目照常；重复归档、未知项目与空理由被拒且不写任何东西。
    """

    def project_item(self, project_id):
        items = self.ok("list_projects")["items"]
        return [item for item in items if item["project_id"] == project_id][0]

    def claim(self, ticket_id="t1", coordinator="coord-1", project="alpha"):
        return self.call("claim_ticket", {
            "project_id": project, "ticket_id": ticket_id, "expected_revision": 1,
            "coordinator_session_id": coordinator,
        })

    def test_archive_marks_only_the_target_project_and_records_reason(self):
        self.ok("register_project", {"project_id": "beta", "name": "乙", "root": str(self.beta)})
        result = self.ok("archive_project", {"project_id": "alpha", "reason": "已并入 skill-studio，冻结"})
        self.assertEqual("alpha", result["project_id"])
        self.assertTrue(result["archived"])
        self.assertEqual("已并入 skill-studio，冻结", result["reason"])
        self.assertTrue(result["archived_at"])
        alpha, beta = self.project_item("alpha"), self.project_item("beta")
        self.assertTrue(alpha["archived"])
        self.assertEqual("已并入 skill-studio，冻结", alpha["archive_reason"])
        self.assertEqual(result["archived_at"], alpha["archived_at"])
        self.assertFalse(beta["archived"])
        self.assertIsNone(beta["archived_at"])
        self.assertIsNone(beta["archive_reason"])
        # 归档落一条成功事件，事后查得到理由与时间。
        conn = sqlite3.connect(str(self.db))
        self.addCleanup(conn.close)
        rows = conn.execute("SELECT detail FROM events WHERE operation='archive_project'").fetchall()
        result_rows = [json.loads(detail)["result"] for (detail,) in rows if "result" in json.loads(detail)]
        self.assertEqual(1, len(result_rows), result_rows)
        self.assertEqual("已并入 skill-studio，冻结", result_rows[0]["reason"])

    def test_create_ticket_on_archived_project_is_rejected_with_reason(self):
        self.ok("archive_project", {"project_id": "alpha", "reason": "已并入 heartopia-graphics"})
        before = self.ok("list_tickets")["items"]
        error = self.error("PROJECT_ARCHIVED", "create_ticket", self.ticket_payload("alpha"))
        self.assertIn("已并入 heartopia-graphics", error["message"])
        self.assertEqual(before, self.ok("list_tickets")["items"])
        # 带 root 也不能绕过去；拿另一个标签借这个 root 开单同样被拒。
        self.error("PROJECT_ARCHIVED", "create_ticket", self.ticket_payload("alpha", self.alpha))
        self.error("PROJECT_ARCHIVED", "create_ticket", self.ticket_payload("alpha-other", self.alpha))
        self.assertEqual(["alpha"], [item["project_id"] for item in self.ok("list_projects")["items"]])

    def test_claim_ticket_on_archived_project_is_rejected_with_reason(self):
        self.ticket()
        self.ok("archive_project", {"project_id": "alpha", "reason": "旧项目已归档"})
        error = self.claim()
        self.assertEqual("PROJECT_ARCHIVED", error["error"]["code"])
        self.assertIn("旧项目已归档", error["error"]["message"])
        # 工单停在原状态，没有产生任何尝试。
        ticket = self.ok("get_ticket", {"project_id": "alpha", "ticket_id": self.tid()})
        self.assertEqual("ready", ticket["state"])
        self.assertEqual([], ticket["attempts"])

    def test_unarchived_project_still_creates_and_claims(self):
        self.ok("register_project", {"project_id": "beta", "name": "乙", "root": str(self.beta)})
        self.ok("archive_project", {"project_id": "alpha", "reason": "先归档甲"})
        beta_ticket = self.ticket("beta-1", "beta")
        self.assertEqual("ready", beta_ticket["state"])
        claimed = self.claim("beta-1", project="beta")
        self.assertTrue(claimed["ok"], claimed)
        self.assertEqual("dispatching", claimed["result"]["state"])
        self.assertFalse(self.project_item("beta")["archived"])

    def test_history_stays_readable_after_archiving(self):
        ticket = self.ticket()
        self.ok("archive_project", {"project_id": "alpha", "reason": "归档不删历史"})
        fetched = self.ok("get_ticket", {"project_id": "alpha", "ticket_id": ticket["id"]})
        self.assertEqual(ticket["id"], fetched["id"])
        self.assertEqual("alpha", fetched["project_id"])
        self.assertEqual([ticket["id"]], [item["id"] for item in self.ok("list_tickets")["items"]])

    def test_archiving_twice_is_rejected_and_keeps_the_first_reason(self):
        self.ok("archive_project", {"project_id": "alpha", "reason": "第一次理由"})
        error = self.error("ALREADY_ARCHIVED", "archive_project",
                           {"project_id": "alpha", "reason": "第二次理由"})
        self.assertIn("第一次理由", error["message"])
        item = self.project_item("alpha")
        self.assertEqual("第一次理由", item["archive_reason"])

    def test_archive_rejects_unknown_project_and_empty_reason_without_writing(self):
        self.error("NOT_FOUND", "archive_project", {"project_id": "ghost", "reason": "不存在"})
        for bad in ("", "   ", None):
            self.error("INVALID_INPUT", "archive_project", {"project_id": "alpha", "reason": bad})
        self.assertFalse(self.project_item("alpha")["archived"])
        conn = sqlite3.connect(str(self.db))
        self.addCleanup(conn.close)
        count = conn.execute(
            "SELECT COUNT(*) FROM events WHERE operation='archive_project'").fetchone()[0]
        # 只有被拒事件（rejected），没有任何成功归档行。
        rows = conn.execute("SELECT detail FROM events WHERE operation='archive_project'").fetchall()
        self.assertTrue(all("rejected" in json.loads(detail) for (detail,) in rows), rows)
        self.assertGreaterEqual(count, 1)


if __name__ == "__main__":
    unittest.main()

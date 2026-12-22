#!/usr/bin/env python
"""任务编排表校验用例（PRD-001 v0.25 §22 / AW-239）。

覆盖：
- 合规串行 / 并行 + join 表通过；缺列、空字段、裸占位、缺依赖 / 回执 / 验收 / 停止条件被拒；
- 同一并行组内写域 / 产物相等或前缀包含被拒并点名；同组直接 / 传递依赖被拒并点名；
- 串行表有依赖照常通过；单任务串行声明通过、空 / 缺关键词 / 占位被拒；
- 派单参数：未传编排参数返回 None，传了必须给 --task 且任务存在，注入文本含本任务关键字段。
"""
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import orchestration

HEADER = [
    "任务编号", "结果包与目标", "输入 / 上下文包或无历史声明",
    "产物落点与写域 / 冲突范围", "依赖", "并行组", "执行设备与会话",
    "回执收件人", "验收标准", "停止 / 失败条件", "状态",
]


def make_table(rows, header=None):
    columns = list(header or HEADER)
    lines = ["# 任务编排表", "", "| " + " | ".join(columns) + " |",
             "| " + " | ".join("---" for _ in columns) + " |"]
    for row in rows:
        cells = [
            row.get("task_id", "T1"), row.get("package", "制作 A 镜头"),
            row.get("input", "context-pack.md"), row.get("scope", "`out/A/`"),
            row.get("deps", "无"), row.get("group", "P1"),
            row.get("resource", "本机 + 新建执行会话"),
            row.get("receipt", "coord-1"), row.get("accept", "逐项核对通过"),
            row.get("stop", "素材缺失即停并报回"), row.get("status", "待派发"),
        ]
        lines.append("| " + " | ".join(str(cell) for cell in cells[:len(columns)]) + " |")
    return "\n".join(lines) + "\n"


class ValidateTextTests(unittest.TestCase):
    def test_parallel_tasks_and_serial_join_pass(self):
        text = make_table([
            {"task_id": "T1", "package": "A 镜头字幕", "scope": "`out/A/`"},
            {"task_id": "T2", "package": "B 镜头字幕", "scope": "`out/B/`"},
            {"task_id": "J1", "package": "合并终版", "scope": "`out/final/`",
             "deps": "T1、T2", "group": "串行"},
        ])
        tasks, problems = orchestration.validate_text(text)
        self.assertEqual([], problems)
        self.assertEqual(["T1", "T2", "J1"], [task["task_id"] for task in tasks])

    def test_single_serial_table_and_dependency_chain_pass(self):
        text = make_table([
            {"task_id": "T1", "group": "串行"},
            {"task_id": "T2", "group": "串行", "deps": "T1", "scope": "`out/A/`"},
        ])
        tasks, problems = orchestration.validate_text(text)
        self.assertEqual([], problems, problems)
        self.assertEqual(2, len(tasks))

    def test_missing_column_is_refused_and_named(self):
        header = [cell for cell in HEADER if cell != "回执收件人"]
        text = make_table([{"task_id": "T1"}], header=header)
        _tasks, problems = orchestration.validate_text(text)
        self.assertTrue(problems)
        self.assertIn("缺列", problems[0])
        self.assertIn("回执收件人", problems[0])

    def test_empty_field_is_refused_and_named(self):
        text = make_table([{"task_id": "T1", "stop": ""}])
        _tasks, problems = orchestration.validate_text(text)
        self.assertTrue(problems)
        self.assertIn("停止 / 失败条件", "；".join(problems))

    def test_bare_placeholder_is_refused(self):
        text = make_table([{"task_id": "T1", "package": "<待填的结果包>"}])
        _tasks, problems = orchestration.validate_text(text)
        self.assertTrue(problems)
        self.assertIn("裸占位", "；".join(problems))

    def test_missing_dependency_column_cell_or_none_content_is_refused(self):
        text = make_table([{"task_id": "T1", "deps": ""}])
        _tasks, problems = orchestration.validate_text(text)
        self.assertTrue(problems)
        self.assertIn("依赖", "；".join(problems))
        text = make_table([{"task_id": "T1", "deps": "T9"}])
        _tasks, problems = orchestration.validate_text(text)
        self.assertTrue(problems)
        self.assertIn("不存在的任务编号", "；".join(problems))

    def test_receipt_accept_and_stop_empty_statements_are_refused(self):
        for key, label in (("receipt", "回执收件人"), ("accept", "验收标准"),
                           ("stop", "停止 / 失败条件")):
            text = make_table([{"task_id": "T1", key: "无"}])
            _tasks, problems = orchestration.validate_text(text)
            self.assertTrue(problems, key)
            self.assertIn(label, "；".join(problems))

    def test_parallel_group_scope_equal_or_prefix_overlap_is_refused(self):
        cases = [
            ("`out/A/`", "`out/A/`"),
            ("`out/A/`", "`out/A/sub.srt`"),
            ("`OUT/a`", "`out/A/file.png`"),
        ]
        for left, right in cases:
            text = make_table([
                {"task_id": "T1", "scope": left},
                {"task_id": "T2", "scope": right},
            ])
            _tasks, problems = orchestration.validate_text(text)
            joined = "；".join(problems)
            self.assertTrue(problems, (left, right))
            self.assertIn("并行组 P1", joined)
            self.assertIn("写域/产物重叠", joined)
            self.assertIn("T1", joined)
            self.assertIn("T2", joined)

    def test_parallel_group_direct_and_transitive_dependency_are_refused(self):
        text = make_table([
            {"task_id": "T1", "scope": "`out/A/`"},
            {"task_id": "T2", "scope": "`out/B/`", "deps": "T1"},
        ])
        _tasks, problems = orchestration.validate_text(text)
        joined = "；".join(problems)
        self.assertTrue(problems)
        self.assertIn("并行组 P1 内存在依赖关系", joined)
        self.assertIn("T1", joined)
        self.assertIn("T2", joined)

        # 传递依赖：T3 依赖 T2、T2 依赖 T1，T1 与 T3 同组也算有依赖。
        text2 = make_table([
            {"task_id": "T1", "scope": "`out/A/`", "group": "P1"},
            {"task_id": "T2", "scope": "`out/B/`", "deps": "T1", "group": "P2"},
            {"task_id": "T3", "scope": "`out/C/`", "deps": "T2", "group": "P1"},
        ])
        _tasks, problems2 = orchestration.validate_text(text2)
        self.assertIn("并行组 P1 内存在依赖关系", "；".join(problems2))

    def test_duplicate_task_id_is_refused(self):
        text = make_table([
            {"task_id": "T1", "scope": "`out/A/`"},
            {"task_id": "T1", "scope": "`out/B/`", "group": "串行"},
        ])
        _tasks, problems = orchestration.validate_text(text)
        self.assertIn("任务编号重复", "；".join(problems))


class OptionsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.table = self.root = Path(self.tmp.name)
        self.path = self.root / "orchestration.md"
        self.path.write_text(make_table([
            {"task_id": "T1", "package": "A 镜头字幕", "scope": "`out/A/`"},
            {"task_id": "T2", "package": "B 镜头字幕", "scope": "`out/B/`"},
        ]), encoding="utf-8")

    def test_no_arguments_returns_none_unless_required(self):
        self.assertIsNone(orchestration.validate_options())
        with self.assertRaises(orchestration.OrchestrationError):
            orchestration.validate_options(require=True)

    def test_table_requires_existing_task_id(self):
        with self.assertRaises(orchestration.OrchestrationError):
            orchestration.validate_options(orchestration_file=str(self.path))
        with self.assertRaises(orchestration.OrchestrationError) as ctx:
            orchestration.validate_options(orchestration_file=str(self.path), task_id="T9")
        self.assertIn("T1", str(ctx.exception))
        self.assertIn("T2", str(ctx.exception))
        info = orchestration.validate_options(orchestration_file=str(self.path), task_id="T1")
        self.assertEqual("table", info["mode"])
        self.assertEqual("A 镜头字幕", info["task"]["package"])
        injected = "\n".join(orchestration.render_injection(info))
        for needle in ("orchestration_path", "orchestration_task：T1", "orchestration_package",
                       "orchestration_group", "orchestration_scope", "orchestration_dependencies",
                       "orchestration_receipt", "orchestration_acceptance", "orchestration_stop",
                       "开工提示"):
            self.assertIn(needle, injected)

    def test_invalid_table_is_refused_with_overlap_named(self):
        self.path.write_text(make_table([
            {"task_id": "T1", "scope": "`out/A/`"},
            {"task_id": "T2", "scope": "`out/A/x.png`"},
        ]), encoding="utf-8")
        with self.assertRaises(orchestration.OrchestrationError) as ctx:
            orchestration.validate_options(orchestration_file=str(self.path), task_id="T1")
        self.assertIn("写域/产物重叠", str(ctx.exception))
        self.assertIn("并行组 P1", str(ctx.exception))

    def test_single_task_declaration_valid_and_invalid(self):
        text = "单任务串行声明：本单只有一条任务（年会温暖稿），无并行依赖，无并行组；该任务串行执行。"
        info = orchestration.validate_options(single_task_declaration=text)
        self.assertEqual("single", info["mode"])
        self.assertIn("单任务串行声明", "\n".join(orchestration.render_injection(info)))
        for bad in ("", "单任务", "只有一条", "单任务串行声明：<结果包名称>"):
            with self.assertRaises(orchestration.OrchestrationError, msg=bad):
                orchestration.validate_options(single_task_declaration=bad)

    def test_both_table_and_single_declaration_are_refused(self):
        with self.assertRaises(orchestration.OrchestrationError):
            orchestration.validate_options(
                orchestration_file=str(self.path), task_id="T1",
                single_task_declaration="单任务串行声明：单任务串行",
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)

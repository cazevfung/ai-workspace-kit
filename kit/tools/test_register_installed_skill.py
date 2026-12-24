#!/usr/bin/env python
"""`tools/register_installed_skill.py` 的用例：登记 helper 的校验、更新、原子写与联动。

全部用临时目录里的处置表副本与临时已装 skill 根，不改真实路由表、安装位或仓库文件。
覆盖：

- 追加新行时 5 列格式正确、既有行不变，表位于「维护规则」前；
- `--update` 按 skill 名原地更新已有行，不产生第二行；更新不存在行时拒绝；
- 无 `--update` 的同名追加按重复拒绝，文件字节不变；
- 空名、非法处置、缺字段、竖线/换行、坏表头/坏列数均非零退出且文件不变；
- `--dry-run` 打印计划且文件不变；
- 原子写失败（模拟 `os.replace` 抛错）时原文件不变且无临时文件残留；
- 与 `check_routing.py` 联动：临时已装 skill 未登记时退出 1 报
  `undispositioned-skill`，登记后退出 0 且 0 问题。

跑法：

    python tools/test_register_installed_skill.py     # 单独跑
    python tools/run_tests.py                         # 随主线套件跑
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parent
REPO_ROOT = TOOLS.parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import register_installed_skill as reg

SKILL_ROUTING = REPO_ROOT / ".agents" / "skills" / "skill-routing"
# 套件源码仓库里项目内技能放在仓库根的 skills/workspace/，装出来的工作区才在 .agents/skills/。
if not SKILL_ROUTING.is_dir():
    SKILL_ROUTING = REPO_ROOT.parent / "skills" / "workspace" / "skill-routing"
CHECK_ROUTING = SKILL_ROUTING / "scripts" / "check_routing.py"
REAL_INSTALLED_ROOTS = [
    path for path in (REPO_ROOT / ".agents" / "skills", Path.home() / ".agents" / "skills")
    if path.is_dir()
]

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def cells_of(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


class RegistrarCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.work = Path(self._tmp.name)
        self.root = self.work / "skill-routing"
        shutil.copytree(SKILL_ROUTING, self.root)
        self.table = self.root / "installed-skills.md"
        self.original = self.table.read_text(encoding="utf-8")

    def run_cli(self, *extra: str) -> subprocess.CompletedProcess:
        command = [
            sys.executable,
            str(TOOLS / "register_installed_skill.py"),
            "--file",
            str(self.table),
            *extra,
        ]
        return subprocess.run(command, capture_output=True, text=True, encoding="utf-8")

    def base_args(self, **overrides: str) -> list[str]:
        values = {
            "--name": "zz-aw262-demo-skill",
            "--source": "本机通用",
            "--disposition": "明确不接",
            "--target": "测试项目面：临时用例",
            "--note": "测试登记行，不改真实安装位",
        }
        values.update(overrides)
        args: list[str] = []
        for key, value in values.items():
            args += [key, value]
        return args

    def rows(self) -> list[list[str]]:
        _, _, indexes = reg._find_table(self.table.read_text(encoding="utf-8").splitlines())
        return [cells_of(self.table.read_text(encoding="utf-8").splitlines()[i]) for i in indexes]

    # —— 追加与格式 ————————————————————————————————————————

    def test_append_adds_five_column_row_before_maintenance_rules(self) -> None:
        completed = self.run_cli(*self.base_args())
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        text = self.table.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertEqual(len(lines), len(self.original.splitlines()) + 1)
        row = "| zz-aw262-demo-skill | 本机通用 | 明确不接 | 测试项目面：临时用例 | 测试登记行，不改真实安装位 |"
        self.assertIn(row, lines)
        self.assertLess(lines.index(row), lines.index("## 维护规则"))
        self.assertEqual(len(cells_of(row)), 5)
        self.assertTrue(
            all(line in lines for line in self.original.splitlines()),
            "追加不该改动任何既有行",
        )

    def test_update_existing_row_in_place_without_duplicate(self) -> None:
        first = self.run_cli(*self.base_args())
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        before_lines = self.table.read_text(encoding="utf-8").splitlines()
        row_before = [line for line in before_lines if line.startswith("| zz-aw262-demo-skill |")]
        self.assertEqual(len(row_before), 1)

        updated = self.run_cli(
            *self.base_args(
                **{
                    "--disposition": "接入",
                    "--target": "N14",
                    "--note": "改为接入界面节点完成",
                }
            ),
            "--update",
        )
        self.assertEqual(updated.returncode, 0, updated.stdout + updated.stderr)
        after_lines = self.table.read_text(encoding="utf-8").splitlines()
        matches = [line for line in after_lines if line.startswith("| zz-aw262-demo-skill |")]
        self.assertEqual(len(matches), 1, "更新后仍只能有一行")
        self.assertEqual(
            matches[0],
            "| zz-aw262-demo-skill | 本机通用 | 接入 | N14 | 改为接入界面节点完成 |",
        )
        self.assertEqual(len(after_lines), len(before_lines), "原地更新不增删行数")

    def test_update_missing_row_is_rejected(self) -> None:
        completed = self.run_cli(*self.base_args(), "--update")
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(self.table.read_text(encoding="utf-8"), self.original)

    # —— 拒绝且不改文件 ————————————————————————————————————

    def test_duplicate_without_update_is_rejected(self) -> None:
        self.assertEqual(self.run_cli(*self.base_args()).returncode, 0)
        before = self.table.read_bytes()
        completed = self.run_cli(*self.base_args(**{"--note": "重复追加"}))
        self.assertEqual(completed.returncode, 1)
        self.assertIn("已在处置表中", completed.stderr)
        self.assertEqual(self.table.read_bytes(), before)

    def test_empty_name_rejected(self) -> None:
        completed = self.run_cli(*self.base_args(**{"--name": "   "}))
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(self.table.read_text(encoding="utf-8"), self.original)

    def test_invalid_disposition_rejected(self) -> None:
        completed = self.run_cli(*self.base_args(**{"--disposition": "随便写"}))
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(self.table.read_text(encoding="utf-8"), self.original)

    def test_missing_field_rejected(self) -> None:
        for key in ("--source", "--target", "--note"):
            with self.subTest(key=key):
                completed = self.run_cli(*self.base_args(**{key: "  "}))
                self.assertEqual(completed.returncode, 1)
                self.assertEqual(self.table.read_text(encoding="utf-8"), self.original)

    def test_pipe_or_newline_in_field_rejected(self) -> None:
        completed = self.run_cli(*self.base_args(**{"--note": "坏|字段"}))
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(self.table.read_text(encoding="utf-8"), self.original)
        completed = self.run_cli(*self.base_args(**{"--note": "第一行\n第二行"}))
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(self.table.read_text(encoding="utf-8"), self.original)

    def test_join_with_bad_node_rejected(self) -> None:
        for target in ("N99", "N00", "不是节点"):
            with self.subTest(target=target):
                completed = self.run_cli(
                    *self.base_args(**{"--disposition": "接入", "--target": target})
                )
                self.assertEqual(completed.returncode, 1)
                self.assertEqual(self.table.read_text(encoding="utf-8"), self.original)

    def test_malformed_table_rejected(self) -> None:
        broken_cases = {
            "坏表头": self.original.replace(
                "| 已装 skill | 来源 | 处置 | 节点 / 项目面 | 说明 |",
                "| 已装 skill | 来源 | 处置 | 节点 / 项目面 |",
                1,
            ),
            "坏分隔行": self.original.replace("| --- | --- | --- | --- | --- |", "| --- | --- |", 1),
            "坏数据行": self.original.replace(
                "| prd-authoring | 本仓库 | 接入 | N04 N05 N07 | 需求条目、验收条件、变更影响面的唯一写法出处 |",
                "| prd-authoring | 本仓库 | 接入 | N04 N05 N07 |",
                1,
            ),
        }
        original_bytes = self.table.read_bytes()
        for label, content in broken_cases.items():
            with self.subTest(case=label):
                self.assertNotEqual(content, self.original, "构造的坏表应与原文不同")
                self.table.write_text(content, encoding="utf-8")
                completed = self.run_cli(*self.base_args())
                self.assertEqual(completed.returncode, 1)
                self.assertEqual(self.table.read_text(encoding="utf-8"), content)
        self.table.write_bytes(original_bytes)

    # —— dry-run 与原子写 ————————————————————————————————————

    def test_dry_run_prints_plan_and_leaves_file_untouched(self) -> None:
        before = self.table.read_bytes()
        completed = self.run_cli(*self.base_args(), "--dry-run")
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn("[dry-run]", completed.stdout)
        self.assertIn("zz-aw262-demo-skill", completed.stdout)
        self.assertEqual(self.table.read_bytes(), before)

    def test_atomic_write_failure_keeps_original_and_cleans_temp_file(self) -> None:
        before = self.table.read_bytes()
        with mock.patch.object(os, "replace", side_effect=OSError("simulated replace failure")):
            with self.assertRaises(OSError):
                reg.register(
                    self.table,
                    "zz-aw262-demo-skill",
                    "本机通用",
                    "明确不接",
                    "测试项目面：临时用例",
                    "原子写失败用例",
                )
        self.assertEqual(self.table.read_bytes(), before)
        leftovers = [p.name for p in self.table.parent.iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [], "失败后不许留下临时文件")

    def test_successful_write_leaves_no_temp_file(self) -> None:
        completed = self.run_cli(*self.base_args())
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        leftovers = [p.name for p in self.table.parent.iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    # —— 与 check_routing.py 联动 ————————————————————————————

    def test_check_routing_linkage_before_and_after_registration(self) -> None:
        extra_root = self.work / "extra-skills"
        skill_dir = extra_root / "zz-aw262-demo-skill"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: zz-aw262-demo-skill\ndescription: 临时用例造出的已装 skill\n---\n",
            encoding="utf-8",
        )

        def run_check() -> subprocess.CompletedProcess:
            command = [
                sys.executable,
                str(CHECK_ROUTING),
                "--root",
                str(self.root),
                "--json",
            ]
            for root in [*REAL_INSTALLED_ROOTS, extra_root]:
                command += ["--installed-root", str(root)]
            return subprocess.run(command, capture_output=True, text=True, encoding="utf-8")

        before = run_check()
        self.assertEqual(before.returncode, 1, before.stdout + before.stderr)
        self.assertIn("undispositioned-skill", before.stdout)
        self.assertIn("zz-aw262-demo-skill", before.stdout)

        registered = self.run_cli(*self.base_args())
        self.assertEqual(registered.returncode, 0, registered.stdout + registered.stderr)

        after = run_check()
        self.assertEqual(after.returncode, 0, after.stdout + after.stderr)
        self.assertIn('"problems": []', after.stdout)
        self.assertNotIn("undispositioned-skill", after.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)

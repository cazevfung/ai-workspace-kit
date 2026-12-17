import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GATE = Path(__file__).resolve().parent / "brief_gate.py"
DOGFOOD_REL = ".data/untracked/briefs/lead-brief-v2/brief.md"

SECTION_NAMES = (
    "用户原话与真实目标",
    "现状事实与证据",
    "备选方案与取舍",
    "边界与不做什么",
    "执行包与顺序",
    "未决与默认值",
)

GOOD = """# 方案简报：示例

## 1. 用户原话与真实目标

用户原话说要把这件事想清楚再开单，真实目标是开单前先交出六节方案简报。

## 2. 现状事实与证据

已核对仓库里的模板与文档，确认模板位于 docs/brief-template.md。

## 3. 备选方案与取舍

方案 A 只改提示词，方案 B 只改工具；选方案 B 因为结果可被脚本判定。

## 4. 边界与不做什么、风险

不改任务中心与其它工具，风险是简报写成形式化文档，由独立验收把关。

## 5. 执行包与顺序

| 包名 | 对应结果与成功判据 | 写域 | 依赖 |
| --- | --- | --- | --- |
| E1 | 写闸门脚本并过测试 | tools/brief_gate.py、tools/test_brief_gate.py | 无 |

## 6. 未决与默认值

试点期简报默认留在 .data 下；试点证明有效后再评估迁入正式目录。
"""


def run_gate(*args, cwd=None):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    return subprocess.run(
        [sys.executable, str(GATE), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(cwd) if cwd else None,
        env=env,
    )


def write_brief(directory: Path, text: str, name: str = "brief.md") -> Path:
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path


def locate_dogfood():
    """真实简报相对仓库根定位；若在链接工作树里，回落到主检出根。"""
    candidate = ROOT / DOGFOOD_REL
    if candidate.is_file():
        return candidate
    try:
        proc = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "--git-common-dir"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode == 0 and proc.stdout.strip():
            common = Path(proc.stdout.strip())
            if not common.is_absolute():
                common = (ROOT / common).resolve()
            main_root = common.parent
            candidate = main_root / DOGFOOD_REL
            if candidate.is_file():
                return candidate
    except OSError:
        pass
    return None


class BriefGateTests(unittest.TestCase):
    def test_good_brief_passes_and_prints_sections_with_counts(self):
        with tempfile.TemporaryDirectory() as td:
            path = write_brief(Path(td), GOOD)
            proc = run_gate(str(path))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("闸门通过", proc.stdout)
        for name in SECTION_NAMES:
            self.assertIn(name, proc.stdout)
        self.assertIn("字", proc.stdout)

    def test_variant_heading_numbering_and_punctuation_is_tolerated(self):
        text = GOOD
        text = text.replace("## 1. 用户原话与真实目标", "## 一、用户原话与真实目标：")
        text = text.replace("## 5. 执行包与顺序", "## (5) 执行包与顺序")
        with tempfile.TemporaryDirectory() as td:
            path = write_brief(Path(td), text)
            proc = run_gate(str(path))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_utf8_bom_is_accepted(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "brief.md"
            path.write_text(GOOD, encoding="utf-8-sig")
            proc = run_gate(str(path))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_missing_section_fails_and_names_it(self):
        text = GOOD.replace("## 3. 备选方案与取舍", "## 3. 其它内容")
        with tempfile.TemporaryDirectory() as td:
            path = write_brief(Path(td), text)
            proc = run_gate(str(path))
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertNotIn("闸门通过", proc.stdout)
        self.assertIn("备选方案与取舍", proc.stderr)

    def test_empty_section_fails_and_names_it(self):
        text = GOOD.replace(
            "已核对仓库里的模板与文档，确认模板位于 docs/brief-template.md。", ""
        )
        with tempfile.TemporaryDirectory() as td:
            path = write_brief(Path(td), text)
            proc = run_gate(str(path))
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertNotIn("闸门通过", proc.stdout)
        self.assertIn("现状事实与证据", proc.stderr)
        self.assertIn("为空", proc.stderr)

    def test_placeholder_todo_fails_and_names_section_and_token(self):
        text = GOOD.replace(
            "试点期简报默认留在 .data 下；试点证明有效后再评估迁入正式目录。",
            "TODO",
        )
        with tempfile.TemporaryDirectory() as td:
            path = write_brief(Path(td), text)
            proc = run_gate(str(path))
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertNotIn("闸门通过", proc.stdout)
        self.assertIn("未决与默认值", proc.stderr)
        self.assertIn("TODO", proc.stderr)

    def test_placeholder_chinese_fails(self):
        text = GOOD.replace(
            "| E1 | 写闸门脚本并过测试 | tools/brief_gate.py、tools/test_brief_gate.py | 无 |",
            "这一节待补充",
        )
        with tempfile.TemporaryDirectory() as td:
            path = write_brief(Path(td), text)
            proc = run_gate(str(path))
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertNotIn("闸门通过", proc.stdout)
        self.assertIn("执行包与顺序", proc.stderr)
        self.assertIn("待补充", proc.stderr)

    def test_missing_file_is_nonzero_and_names_reason(self):
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "does-not-exist.md"
            proc = run_gate(str(missing))
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn("闸门通过", proc.stdout)
        self.assertIn("does-not-exist.md", proc.stderr)

    def test_no_arguments_is_usage_error(self):
        proc = run_gate()
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertNotIn("闸门通过", proc.stdout)

    def test_valid_top_level_list_passes(self):
        text = GOOD.replace(
            "| 包名 | 对应结果与成功判据 | 写域 | 依赖 |\n"
            "| --- | --- | --- | --- |\n"
            "| E1 | 写闸门脚本并过测试 | tools/brief_gate.py、tools/test_brief_gate.py | 无 |",
            "- 包名：E1 闸门｜对应结果与成功判据：写闸门脚本并过测试｜写域：tools/brief_gate.py｜依赖：无\n"
            "- 包名：E2 测试｜对应结果与成功判据：测试全绿｜写域：tools/test_brief_gate.py｜依赖：E1",
        )
        with tempfile.TemporaryDirectory() as td:
            path = write_brief(Path(td), text)
            proc = run_gate(str(path))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("闸门通过", proc.stdout)

    def test_table_missing_column_fails_and_names_it(self):
        text = GOOD.replace(
            "| 包名 | 对应结果与成功判据 | 写域 | 依赖 |",
            "| 包名 | 对应结果与成功判据 | 依赖 |",
        )
        with tempfile.TemporaryDirectory() as td:
            path = write_brief(Path(td), text)
            proc = run_gate(str(path))
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertNotIn("闸门通过", proc.stdout)
        self.assertIn("执行包与顺序", proc.stderr)
        self.assertIn("写域", proc.stderr)

    def test_table_without_data_rows_fails(self):
        text = GOOD.replace(
            "| 包名 | 对应结果与成功判据 | 写域 | 依赖 |\n"
            "| --- | --- | --- | --- |\n"
            "| E1 | 写闸门脚本并过测试 | tools/brief_gate.py、tools/test_brief_gate.py | 无 |",
            "| 包名 | 对应结果与成功判据 | 写域 | 依赖 |\n"
            "| --- | --- | --- | --- |",
        )
        with tempfile.TemporaryDirectory() as td:
            path = write_brief(Path(td), text)
            proc = run_gate(str(path))
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertNotIn("闸门通过", proc.stdout)
        self.assertIn("数据行", proc.stderr)

    def test_list_item_missing_marker_fails_and_names_line(self):
        text = GOOD.replace(
            "| 包名 | 对应结果与成功判据 | 写域 | 依赖 |\n"
            "| --- | --- | --- | --- |\n"
            "| E1 | 写闸门脚本并过测试 | tools/brief_gate.py、tools/test_brief_gate.py | 无 |",
            "- 包名：E1｜对应结果：写闸门｜写域：tools/brief_gate.py｜依赖：无\n"
            "- 包名：E2｜对应结果：写测试｜依赖：E1",
        )
        with tempfile.TemporaryDirectory() as td:
            path = write_brief(Path(td), text)
            proc = run_gate(str(path))
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertNotIn("闸门通过", proc.stdout)
        self.assertIn("写域", proc.stderr)
        self.assertIn("- 包名：E2", proc.stderr)

    def test_empty_section5_without_packages_fails(self):
        text = GOOD.replace(
            "| 包名 | 对应结果与成功判据 | 写域 | 依赖 |\n"
            "| --- | --- | --- | --- |\n"
            "| E1 | 写闸门脚本并过测试 | tools/brief_gate.py、tools/test_brief_gate.py | 无 |",
            "这一节只写说明句，没有列出任何执行包。",
        )
        with tempfile.TemporaryDirectory() as td:
            path = write_brief(Path(td), text)
            proc = run_gate(str(path))
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertNotIn("闸门通过", proc.stdout)
        self.assertIn("执行包与顺序", proc.stderr)

    def test_prose_and_indented_subitems_do_not_trigger_false_failure(self):
        text = GOOD.replace(
            "| E1 | 写闸门脚本并过测试 | tools/brief_gate.py、tools/test_brief_gate.py | 无 |",
            "| E1 | 写闸门脚本并过测试 | tools/brief_gate.py、tools/test_brief_gate.py | 无 |\n\n"
            "说明：写域重叠的两包必须合并或标明串行。\n"
            "  - 子项：这是 E1 内部的步骤，不是独立执行包。",
        )
        with tempfile.TemporaryDirectory() as td:
            path = write_brief(Path(td), text)
            proc = run_gate(str(path))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("闸门通过", proc.stdout)

    def test_real_dogfood_brief_passes(self):
        dogfood = locate_dogfood()
        if dogfood is None:
            self.skipTest(
                f"套件仓库不发原工作区的 .data/untracked 简报：{DOGFOOD_REL} 不存在，"
                f"无法复跑 dogfood 样本；补法：把一份合规简报放到相对仓库根 {ROOT} 的"
                f" {DOGFOOD_REL} 后重跑。"
            )
        proc = run_gate(str(dogfood))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("闸门通过", proc.stdout)
        for name in SECTION_NAMES:
            self.assertIn(name, proc.stdout)


if __name__ == "__main__":
    unittest.main()

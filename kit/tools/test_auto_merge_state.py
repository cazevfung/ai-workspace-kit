"""收尾包脏工作区放行与同树跳过第二次测试用例。"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import auto_merge  # noqa: E402

from auto_merge_test_support import (  # noqa: E402
    FAILING,
    FakeCenter,
    PASSING,
    REAL_RUN_TESTS,
    RepoFixture,
)


class ClosingPackageDirtyTest(RepoFixture):
    """AW-123：只脏收尾包时合得下去，脏别的照旧拒绝。"""

    def dirty_closing(self):
        """造出「收尾包写了一半」的现场：round.md 追加一行、一份收尾包在写。

        这就是主检出里天天发生的事：R-017 的收尾包既不能提交（本轮还没收完）
        也不能丢，于是合并前只能 stash，合完再 pop——一天三次，每次靠人记住。
        """
        self.write("tasks/round.md", "轮次：R-900\n状态：进行中\n\n## 本轮目标\n\n1. 造一个现场\n")
        self.write("tasks/closing-R-900.md", "## 1. 本轮原话目标\n\n写了一半\n")
        self.write("tasks/rounds.md", "| R-900 | 2026-11-23 | 收尾 | 进行中 |\n")
        self.commit("R-900 closing in progress")

    def test_only_closing_package_dirty_still_merges(self):
        """C1：只脏收尾包时照常合并，输出点名它们、说清没被合进去，并给出提醒。"""
        self.dirty_closing()
        self.branch_work({"feature.txt": "feature\n"})
        before = self.head()
        # 收尾包在 master 上改，改完不提交：这正是「写了一半」。
        self.write("tasks/round.md", "轮次：R-900\n状态：进行中\n\n## 本轮目标\n\n1. 造一个现场\n2. 又追加了一条\n")
        self.assertTrue(self.git("status", "--porcelain").stdout.strip(), "夹具先要真的是脏的")

        code, out = self.run_merge()
        self.assertEqual(0, code, out)
        self.assertNotEqual(before, self.head(), "只脏收尾包时不该拦住合并")
        self.assertEqual(before, self.head("HEAD^1"))
        self.assertEqual(1, len(self.records))
        # 收尾包没进这次合并：合并结果里 round.md 还是提交过的那一版
        self.assertIn("tasks/round.md", out)
        self.assertIn("没有被合进去", out)
        self.assertIn("收尾包仍待提交", out)
        merged_round = self.git("show", f"{self.head()}:tasks/round.md").stdout
        self.assertNotIn("又追加了一条", merged_round, "工作区里那半截不许被合进去")
        self.assertIn(
            "又追加了一条",
            (self.repo / "tasks" / "round.md").read_text(encoding="utf-8"),
            "放行的代价是它留在工作区，不能被删也不能被改",
        )

    def test_only_closing_package_dirty_reminds_on_dry_run(self):
        """C1（dry-run）：预演也放行，结尾同样固定打那一行提醒。"""
        self.dirty_closing()
        self.branch_work({"feature.txt": "feature\n"})
        self.write("tasks/round.md", "轮次：R-900\n状态：进行中\n\n## 本轮目标\n\n1. 造一个现场\n2. 预演时也追加一条\n")
        before = self.head()

        code, out = self.run_merge(dry_run=True)
        self.assertEqual(0, code, out)
        self.assertIn("收尾包仍待提交", out)
        self.assertEqual(before, self.head(), "dry-run 不许动 master")
        self.assertIsNone(self.tag_sha())

    def test_non_closing_tracked_change_is_still_refused(self):
        """C2：`task_center/core.py` 改一行仍然拒绝，并点名它——放行不是取消息。"""
        self.dirty_closing()
        self.write("task_center/core.py", "# 基线\n")
        self.commit("add core.py")
        self.branch_work({"feature.txt": "feature\n"})
        self.write("task_center/core.py", "# 本地改了一行\n")
        before = self.head()

        code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertIn("第 2 步", out)
        self.assertIn("未提交改动", out)
        self.assertIn("task_center/core.py", out)
        self.assertEqual(before, self.head())
        self.assertIsNone(self.tag_sha())
        self.assertEqual([], self.records)

    def test_renamed_closing_file_is_not_a_loophole(self):
        """重命名的两边都必须落在收尾包里，否则改过半条旁路。

        `git status --porcelain` 把改名写成一行 `old -> new`；只认左边等于放行
        「把 round.md 改名成 notes.md」，而右边那半截照样留在工作区。
        """
        self.dirty_closing()
        self.branch_work({"feature.txt": "feature\n"})
        self.git("mv", "tasks/rounds.md", "tasks/rounds-ledger.md")
        before = self.head()

        code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertIn("未提交改动", out)
        self.assertIn("rounds", out)
        self.assertEqual(before, self.head())

    def test_a_marked_plan_file_under_tasks_is_still_refused(self):
        """`tasks/` 下的其它文件不在放行清单里：按路径判，不按目录判。"""
        self.write("tasks/plan-900-something.md", "## 依据\n")
        self.commit("add a plan file")
        self.branch_work({"feature.txt": "feature\n"})
        self.write("tasks/plan-900-something.md", "## 依据\n\n改了一半\n")
        before = self.head()

        code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertIn("tasks/plan-900-something.md", out)
        self.assertEqual(before, self.head())


class SameTreeSkipTest(RepoFixture):
    """PRD-017 R1：预演树与真实合并树相同且无额外已跟踪改动时跳过第二次全量测试。"""

    def test_same_tree_skips_second_full_test(self):
        """树相同且无额外已跟踪改动：只跑预演一次，记录沿用预演汇总并打印跳过依据。"""
        self.branch_work({"feature.txt": "feature\n"})
        before = self.head()
        calls = []
        real_run = auto_merge.run_tests_in

        def spy(where, **kwargs):
            calls.append(kwargs.get("step"))
            return real_run(where, **kwargs)

        with mock.patch.object(auto_merge, "run_tests_in", side_effect=spy):
            code, out = self.run_merge()
        self.assertEqual(0, code, out)
        self.assertEqual([auto_merge.STEP_PREVIEW], calls, "第二次全量测试应该被跳过")
        self.assertIn("跳过合并后全量测试", out, "输出里要写明跳过依据")
        self.assertIn("预演树与真实合并树相同", out)
        self.assertEqual(1, len(self.records), out)
        self.assertIn("OK", self.records[0]["tests"], "tests 要沿用预演那次汇总行")
        self.assertNotEqual(before, self.head())
        self.assertEqual(before, self.tag_sha())

    def test_closing_package_tracked_change_still_skips_second_full_test(self):
        """收尾包三路径是唯一例外：它脏着也不挡跳过，且真实合并里它不参与合并。"""
        self.write("tasks/round.md", "original\n")
        self.commit("add closing file")
        self.branch_work({"feature.txt": "feature\n"})
        calls = []

        def fake(where, *, plan, python, env, timeout=None, step=auto_merge.STEP_PREVIEW):
            calls.append(step)
            if step == auto_merge.STEP_PREVIEW:
                self.write("tasks/round.md", "pending closing text\n")
                return True, "预演汇总（收尾包例外）", "预演通过"
            return False, "不该跑第二遍", "不该跑第二遍"

        with mock.patch.object(auto_merge, "run_tests_in", side_effect=fake):
            code, out = self.run_merge()
        self.assertEqual(0, code, out)
        self.assertEqual([auto_merge.STEP_PREVIEW], calls, "收尾包改动不该触发第二遍测试")
        self.assertIn("跳过合并后全量测试", out)
        self.assertEqual("预演汇总（收尾包例外）", self.records[0]["tests"])
        self.assertEqual("pending closing text\n", (self.repo / "tasks/round.md").read_text(encoding="utf-8"))

    def test_tree_differs_still_runs_second_test_and_rolls_back(self):
        """树不同：照旧跑第二遍，第二遍失败必须回滚到预合并回退点。"""
        self.branch_work({"feature.txt": "feature\n"})
        before = self.head()
        calls = []

        def fake(where, *, plan, python, env, timeout=None, step=auto_merge.STEP_PREVIEW):
            calls.append(step)
            if step == auto_merge.STEP_PREVIEW:
                # 预演之后、真实合并之前让 master 前进一个提交，两棵合并树就不再相同。
                self.write("master_late.txt", "late\n")
                self.commit("late master commit")
                return True, "预演汇总", "预演通过"
            return False, "第二遍故意失败", "第二遍故意失败"

        with mock.patch.object(auto_merge, "run_tests_in", side_effect=fake):
            code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertEqual([auto_merge.STEP_PREVIEW, auto_merge.STEP_MERGE], calls,
                         "树不同时必须照旧跑第二遍测试")
        self.assertIn("第 6 步", out)
        self.assertIn("已回滚", out)
        self.assertEqual([], self.records, "第二遍失败时不许写合并记录")
        self.assertEqual(before, self.head(), "失败后必须回滚到预合并回退点")
        self.assertEqual(before, self.tag_sha())

    def test_non_closing_tracked_change_still_runs_second_test_and_rolls_back(self):
        """树相同但有非收尾包已跟踪改动：照旧跑第二遍，失败同样回滚。"""
        self.branch_work({"feature.txt": "feature\n"})
        before = self.head()
        calls = []

        def fake(where, *, plan, python, env, timeout=None, step=auto_merge.STEP_PREVIEW):
            calls.append(step)
            if step == auto_merge.STEP_PREVIEW:
                # 改一个不在收尾包三路径里的已跟踪文件，且不提交。
                self.write("notes.txt", "local tracked edit\n")
                return True, "预演汇总", "预演通过"
            return False, "第二遍故意失败", "第二遍故意失败"

        with mock.patch.object(auto_merge, "run_tests_in", side_effect=fake):
            code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertEqual([auto_merge.STEP_PREVIEW, auto_merge.STEP_MERGE], calls,
                         "非收尾包的已跟踪改动必须触发第二遍测试")
        self.assertIn("第 6 步", out)
        self.assertIn("已回滚", out)
        self.assertEqual([], self.records)
        self.assertEqual(before, self.head())
        self.assertEqual(before, self.tag_sha())


if __name__ == "__main__":
    unittest.main()

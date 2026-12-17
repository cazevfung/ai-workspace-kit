"""合并测试命令按项目解析与执行用例。"""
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


class TestCommandTest(RepoFixture):
    """AW-126：测试命令按项目配，缺省仍是 `tools/run_tests.py`。

    这一组用例钉住三件事，每一件都是「闸门形同虚设」的入口：

    1. 登记了自定义命令的项目，第 5 步与第 6 步跑的必须是那条命令——证据取合并记录里的
       `tests`（那是实跑命令自己打出来的汇总行），不是「有没有报错」；
    2. 没登记、仓库里也没有 `tools/run_tests.py` 时，报的是「这个项目没配测试命令」，
       不是「测试失败」——两句话给人的下一步完全不同（配一条 vs 去修红用例）；
    3. `test_glob` 一个文件都没匹配到也是失败（AW-020：测试目录没了还说过绿，比没跑更糟）。

    反例钉在夹具用法上：所有这些用例里 master 都不许动、记录都不许写，除非真全绿。
    """

    def config(self, project_command):
        """写一份工作区侧的配置文件，返回它的路径（不碰真实那份）。"""
        path = self.root / "merge-projects.json"
        path.write_text(json.dumps(project_command, ensure_ascii=False), encoding="utf-8")
        return path

    def spawn_command(self, summary, code=0):
        """一条真实可跑的假测试命令：打一行汇总，按需要退出非零。

        汇总行故意用 ASCII：子进程的 stdout 按控制台编码写，中文在 cp936 与 utf-8
        之间一折腾就变成乱码，而这条用例要断言的是「哪一行进了记录」，不是编码。
        """
        script = f"print('{summary}'); raise SystemExit({code})"
        return [sys.executable, "-c", script]

    def test_configured_command_runs_in_preview_and_after_merge(self):
        """登记的 `test_command` 真的被执行：两处汇总都是它自己打的那一行。"""
        self.branch_work({"feature.txt": "feature\n"})
        config = self.config({"projects": {self.ticket_info["project_id"]: {
            "test_command": self.spawn_command("custom suite 1 check, 0 failed"),
        }}})
        code, out = self.run_merge(test_config=config)
        self.assertEqual(0, code, out)
        self.assertEqual(1, len(self.records))
        self.assertEqual("custom suite 1 check, 0 failed", self.records[0]["tests"],
                         "合并记录里的 tests 必须是自定义命令打出的汇总行")

    def test_configured_command_failing_in_preview_stops_before_any_write(self):
        """自定义命令红在第 5 步：master、回退点、记录、工作树四样都不许变。"""
        self.branch_work({"feature.txt": "feature\n"})
        before = self.head()
        config = self.config({"projects": {self.ticket_info["project_id"]: {
            "test_command": self.spawn_command("custom suite 1 check, 1 failed", code=1),
        }}})
        code, out = self.run_merge(test_config=config)
        self.assertEqual(1, code, out)
        self.assertIn("第 5 步", out)
        self.assertIn("custom suite 1 check, 1 failed", out)
        self.assertEqual(before, self.head(), "预演失败时 master 不许动")
        self.assertEqual(before, self.tag_sha(), "回退点指向合并前的 master，但不许合并")
        self.assertEqual([], self.records)
        self.assertEqual(1, self.worktree_count(), "临时 worktree 必须删干净")

    def test_unregistered_project_still_runs_the_default_script(self):
        """C2：没登记的项目仍跑 `tools/run_tests.py`——缺省行为一个字没改。"""
        self.branch_work({"feature.txt": "feature\n"})
        config = self.config({"projects": {"some-other-project": {
            "test_command": self.spawn_command("other project suite, should not run here"),
        }}})
        code, out = self.run_merge(test_config=config)
        self.assertEqual(0, code, out)
        self.assertEqual(1, len(self.records))
        self.assertIn("合计", self.records[0]["tests"], "缺省命令是 run_tests.py，汇总行是它的格式")
        self.assertNotIn("other project suite", self.records[0]["tests"], "别的项目的命令不许串过来")

    def test_no_test_command_is_not_a_test_failure(self):
        """没登记、也没有 `tools/run_tests.py`：报「没配测试命令」，不许说成测试红。"""
        self.branch_work({"feature.txt": "feature\n"})
        self.git("rm", "-q", "tools/run_tests.py")
        self.git("commit", "-m", "去掉本仓库的测试入口")
        before = self.head()
        code, out = self.run_merge(test_config=self.config({"projects": {}}))
        self.assertEqual(1, code, out)
        self.assertIn("没配测试命令", out)
        self.assertIn("NO_TEST_COMMAND", out, "状态名要能照着查")
        self.assertNotIn("测试失败", out, "这不是测试红，是没配")
        self.assertEqual(before, self.head())
        self.assertEqual([], self.records)

    def test_glob_matching_nothing_is_refused(self):
        """glob 一个文件都没匹配到：点名这个 glob，不许静默当过。"""
        self.branch_work({"feature.txt": "feature\n"})
        before = self.head()
        config = self.config({"projects": {self.ticket_info["project_id"]: {
            "test_glob": "specs/*.test.mjs",
            "test_argv": ["node"],
        }}})
        code, out = self.run_merge(test_config=config)
        self.assertEqual(1, code, out)
        self.assertIn("specs/*.test.mjs", out)
        self.assertIn("TEST_GLOB_EMPTY", out)
        self.assertEqual(before, self.head())
        self.assertEqual([], self.records)

    def test_glob_runs_every_file_and_names_the_failure(self):
        """glob 并行跑完所有文件：点名失败文件与退出码，全绿才写记录。"""
        self.branch_work({
            "cases/a.test.mjs": "console.log('a ok');\n",
            "cases/b.test.mjs": "console.error('b 报错'); process.exit(2);\n",
            "cases/c.test.mjs": "console.log('c 也跑了');\n",
        })
        before = self.head()
        config = self.config({"projects": {self.ticket_info["project_id"]: {
            "test_glob": "cases/*.test.mjs",
            "test_argv": ["node"],
        }}})
        code, out = self.run_merge(test_config=config)
        self.assertEqual(1, code, out)
        self.assertIn("cases/b.test.mjs", out, "要点名失败的那个文件")
        self.assertIn("退出码 2", out, "失败汇总要带退出码")
        self.assertIn("c 也跑了", out, "并行后所有匹配文件都跑，不再第一个非零就停")
        self.assertEqual(before, self.head())
        self.assertEqual([], self.records)


if __name__ == "__main__":
    unittest.main()

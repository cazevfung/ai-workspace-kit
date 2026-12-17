"""回执预检（NO_NOTICE）与 --record-only 半截合并用例。"""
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


class NoticeGateTest(RepoFixture):
    """回执预检（AW-062）：没过回执的单，一步都不许动。

    以前这道判只在库里的 `merge_ticket`（第 7 步）。AW-061 验收实测过那种现场：
    `git merge` 已经落到 master、`merges` 没有记录、journal 停在 `tests-passed`，
    `--record-only` 又撞回同一句话。所以这里断言的不是「退出码非零」，而是
    **master、tag、journal、工作树、分支五样一个都没动**——那才是「提前」这两个字的意义。
    """

    def test_no_notice_is_refused_before_any_write(self):
        self.branch_work({"feature.txt": "feature\n"})
        self.ticket_info["notices"] = []
        before = self.head()
        branch_tip = self.head(self.BRANCH)
        journal = auto_merge.journal_path(self.repo, self.TICKET)

        code, out = self.run_merge()

        self.assertEqual(1, code, out)
        self.assertIn("第 1 步", out)
        self.assertIn("NO_NOTICE", out, "报的必须是库里那个错误码，两边看到同一句话")
        self.assertIn("notice_payload.py", out, "要指名怎么补")
        self.assertIn("failed", out, "要说明 failed 也算走过回执")
        self.assertNotIn("第 2 步", out, "不许先撞上前置检查——说明它本来就比这一步晚")

        # 五项判据。任何一项变了就说明「提前」只是嘴上说的。
        self.assertEqual(before, self.head(), "master 不许动")
        self.assertIsNone(self.tag_sha(), "回退点 tag 不许打")
        self.assertFalse(journal.exists(), "journal 不许写")
        self.assertEqual(1, self.worktree_count(), "不许建临时工作树")
        self.assertEqual(branch_tip, self.head(self.BRANCH), "源分支不许动")
        self.assertEqual([], self.records, "不许写合并记录")

    def test_dry_run_previews_through_a_ticket_with_no_notice(self):
        """零回执的单，`--dry-run` 要能预演到底，真合并仍被挡住（AW-064 C3–C4）。

        AW-062 验收实测出来的病：回执预检不分路径地 `Fail`，于是 `--dry-run` 在第 1 步
        就地终止了，冲突预演与临时 worktree 里那场全量测试一次都没跑到。
        这里断言两件事同时成立：预演真的走到了第 5 步（“预演通过”），
        而同一个单不加 `--dry-run` 时一步都不动地被拒。
        """
        self.branch_work({"feature.txt": "feature\n"})
        self.ticket_info["notices"] = []
        before = self.head()

        code, out = self.run_merge(dry_run=True)

        self.assertEqual(0, code, out)
        self.assertIn("NO_NOTICE", out, "警告里要点名库里的错误码")
        self.assertIn("预演通过", out, f"--dry-run 必须真跑到临时 worktree 测试：{out}")
        self.assertIn("notice_payload.py", out, "警告里要给出怎么补")
        # 没写任何东西：master、tag、记录、工作树四样。
        self.assertEqual(before, self.head(), "dry-run 不许动 master")
        self.assertIsNone(self.tag_sha(), "dry-run 不许打回退点")
        self.assertEqual([], self.records, "dry-run 不许写合并记录")
        self.assertEqual(1, self.worktree_count(), "临时工作树应该已经删干净")

        # 同一个单真合并：仍然被同一道判拦住，且一步都不动。
        code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertIn("第 1 步", out)
        self.assertIn("NO_NOTICE", out)
        self.assertEqual(before, self.head())
        self.assertIsNone(self.tag_sha())
        self.assertEqual([], self.records)

    def test_missing_notices_key_is_also_refused(self):
        """读到的工单里没有 notices 字段（reader 不完整）也拒：这里宁可变严，
        不能因为读不到就当成「有回执」放过去。"""
        self.branch_work({"feature.txt": "feature\n"})
        del self.ticket_info["notices"]
        before = self.head()

        code, out = self.run_merge()

        self.assertEqual(1, code, out)
        self.assertIn("NO_NOTICE", out)
        self.assertEqual(before, self.head())
        self.assertIsNone(self.tag_sha())

    def test_failed_notice_still_merges(self):
        """`failed` 也算走过回执：回执没送达但原因记下来了，不是能越过去的门。"""
        self.branch_work({"feature.txt": "feature\n"})
        self.ticket_info["notices"] = [{"status": "failed", "detail": "目标会话已归档"}]
        before = self.head()

        code, out = self.run_merge()

        self.assertEqual(0, code, out)
        self.assertIn("status=failed", out, "输出要点名最后一条回执是什么结果")
        self.assertNotEqual(before, self.head())
        self.assertEqual(1, len(self.records))

    def test_record_only_is_not_gated_by_the_notice_precheck(self):
        """`--record-only` 不受这道前置影响：它的适用场景是「已经合了、只差记录」，
        多一道前置只会让恢复更绕；那种现场仍由 `merge_ticket` 拒绝。"""
        self.branch_work({"feature.txt": "feature\n"})
        self.git("merge", "--no-ff", self.BRANCH, "-m", f"Merge {self.BRANCH} into master（工单 {self.TICKET}）")
        commit = self.head()
        self.ticket_info["notices"] = []

        code, out = self.run_merge(record_only=True)

        self.assertEqual(0, code, out)
        self.assertEqual(1, len(self.records), "预检不该把 record-only 拦下来")
        self.assertEqual(commit, self.records[0]["commit"])


class RecordOnlyTest(RepoFixture):
    """`--record-only`：收口「合并已成功、记录还没写」的半截现场（AW-059）。

    这四条对应计划里的验证清单 (a)~(d)，再加一条「根本找不到合并提交」。
    每条都断言**库里到底有没有多出记录**、**工作树与分支还在不在**：
    工具说「成功」不算证据，证据是那两件事的状态。
    """

    def merged_without_record(self):
        """造出半截现场：真合一次，工作树与分支都留着（模拟断在写记录之前）。"""
        self.branch_work({"feature.txt": "feature\n"})
        self.git("merge", "--no-ff", self.BRANCH, "-m", f"Merge {self.BRANCH} into master（工单 {self.TICKET}）")
        commit = self.head()
        self.git("worktree", "add", str(self.repo / ".worktrees" / self.TICKET), self.BRANCH)
        return commit

    def worktree_dir(self):
        return self.repo / ".worktrees" / self.TICKET

    def branch_exists(self, name=None):
        proc = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{name or self.BRANCH}"],
            cwd=str(self.repo), capture_output=True, text=True,
            env={**os.environ, **self.env},
        )
        return proc.returncode == 0

    def test_records_then_cleans_up(self):
        """(a) 已合并且无记录：跑测试 → 写记录 → 工作树与分支都清掉。"""
        commit = self.merged_without_record()
        self.assertTrue(self.worktree_dir().is_dir())
        code, out = self.run_merge(record_only=True)
        self.assertEqual(0, code, out)
        self.assertIn(commit[:12], out, "输出要点名那次真实的合并提交")
        self.assertEqual(1, len(self.records), out)
        self.assertEqual(commit, self.records[0]["commit"])
        self.assertEqual("master", self.records[0]["target_branch"])
        self.assertEqual("p-test", self.records[0]["project_id"])
        self.assertIn("OK", self.records[0]["tests"], "tests 要取这次实跑的汇总行")
        self.assertEqual(commit, self.head(), "--record-only 不许动目标分支")
        self.assertFalse(self.worktree_dir().exists(), "工作树没清掉")
        self.assertFalse(self.branch_exists(), "分支没清掉")
        self.assertIn("清理：已删除工作树", out)
        self.assertIn("清理：已删除分支", out)

    def test_branch_still_ahead_is_refused(self):
        """(b) 分支还领先（其实是没合）：拒绝，什么都不动。"""
        self.branch_work({"feature.txt": "feature\n"})
        before = self.head()
        code, out = self.run_merge(record_only=True)
        self.assertEqual(1, code, out)
        self.assertIn("第 2 步", out)
        self.assertIn("已经全在", out)
        self.assertEqual(before, self.head())
        self.assertEqual([], self.records)
        self.assertTrue(self.branch_exists())

    def test_existing_record_reports_already_merged(self):
        """(c) 已有记录：报 ALREADY_MERGED，不重复写、不清场。"""
        commit = self.merged_without_record()
        self.ticket_info["merges"] = [{"commit_sha": commit, "target_branch": "master"}]
        code, out = self.run_merge(record_only=True)
        self.assertEqual(1, code, out)
        self.assertIn("第 1 步", out)
        self.assertIn("ALREADY_MERGED", out)
        self.assertEqual([], self.records)
        self.assertTrue(self.worktree_dir().is_dir(), "拒绝时不许清场")
        self.assertTrue(self.branch_exists())

    def test_red_tests_leave_worktree_and_branch_alone(self):
        """(d) 测试红：非零退出，merge 行数不变，工作树与分支都还在。"""
        commit = self.merged_without_record()
        # 合并之后 master 上再落一个必然红的用例：这就是「收口时测试不过」的现场。
        self.write("tests/test_bad.py", FAILING)
        self.commit("red on master")
        red = self.head()
        code, out = self.run_merge(record_only=True)
        self.assertEqual(1, code, out)
        self.assertIn("第 5 步", out)
        self.assertIn("测试失败", out)
        self.assertIn("没有写合并记录", out)
        self.assertEqual([], self.records, "红的时侯一条记录都不许写")
        self.assertEqual(red, self.head(), "测试红时目标分支也不许动")
        self.assertTrue(self.worktree_dir().is_dir(), "红的时侯不许清场")
        self.assertTrue(self.branch_exists())
        # 目标分支已经前进过：要找的仍然必须是那次合并提交，不是现在的 HEAD。
        self.assertNotEqual(commit, red)
        self.assertIn(commit[:12], out, "要找的是那次合并提交，不是当前 HEAD")

    def test_fast_forward_history_is_refused(self):
        """没有合并提交（快进）时不写记录：记录里的 commit 不能拿 HEAD 顶替。"""
        self.branch_work({"feature.txt": "feature\n"})
        self.git("merge", "--ff-only", self.BRANCH, "-m", "fast forward")
        before = self.head()
        code, out = self.run_merge(record_only=True)
        self.assertEqual(1, code, out)
        self.assertIn("找合并提交", out)
        self.assertIn("parent2", out)
        self.assertEqual([], self.records)
        self.assertEqual(before, self.head())
        self.assertTrue(self.branch_exists())


if __name__ == "__main__":
    unittest.main()

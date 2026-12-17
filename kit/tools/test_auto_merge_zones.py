"""核心合并路径、回退点/旧提交、schema 迁移闸门与收尾包读取钉住用例（合并大模块）。"""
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
import project_doctor  # noqa: E402

from auto_merge_test_support import (  # noqa: E402
    FAILING,
    FakeCenter,
    PASSING,
    REAL_RUN_TESTS,
    RepoFixture,
)


class TempRepoCase(RepoFixture):
    def test_not_ahead_is_refused(self):
        """源分支没领先：拒绝，master 不动，连 tag 都不打。"""
        self.git("branch", self.BRANCH, "master")
        before = self.head()
        code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertIn("第 2 步", out)
        self.assertIn("没有领先", out)
        self.assertEqual(before, self.head())
        self.assertIsNone(self.tag_sha())
        self.assertEqual([], self.records)

    def test_missing_source_branch_names_the_convention_not_a_traceback(self):
        """源分支不存在：报第 2 步与补救句，不许崩成 NameError。

        2026-11-22 AW-114 演练时撞到的现场：`_step_checks` 拼那句补救话时引用了它
        没有的 `ticket_id`，人看到的是 Python traceback，而它本来要说的是「先用
        --branch 指定真实分支；约定是 ticket/<工单号>」。
        """
        before = self.head()
        code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertIn("第 2 步", out)
        self.assertIn("源分支", out)
        self.assertIn("--branch", out)
        self.assertIn(f"ticket/{self.TICKET}", out, "补救句要给出分支命名约定")
        self.assertNotIn("NameError", out)
        self.assertNotIn("Traceback", out)
        self.assertEqual(before, self.head(), "这一步一步都没动，master 不许变")
        self.assertIsNone(self.tag_sha())
        self.assertEqual([], self.records)

    def test_head_on_a_ticket_branch_is_refused_in_the_right_direction(self):
        """C2：主检出被切到 ticket/AW-021 时，合并不许跑。

        否则 `git merge --no-ff source` 会把 master 合进 ticket/AW-021：目标分支没
        前进，工单分支被改了，而且看起来像一次成功的合并。这里断言两边 commit 都没变。
        """
        self.branch_work({"feature.txt": "feature\n"})
        self.git("branch", "ticket/AW-021", "master")
        self.git("checkout", "ticket/AW-021")
        master_before = self.head("master")
        current_before = self.head()
        code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertIn("第 2 步", out)
        self.assertIn("git switch master", out)
        self.assertEqual(master_before, self.head("master"), "master 不许动")
        self.assertEqual(current_before, self.head(), "当前分支也不许动")
        self.assertIsNone(self.tag_sha(), "这一步不该打回退点")
        self.assertEqual([], self.records)
        self.assertEqual(1, self.worktree_count())

    def test_dirty_checkout_is_refused(self):
        """检出脏：拒绝，master 不动。"""
        self.branch_work({"feature.txt": "feature\n"})
        before = self.head()
        self.write("notes.txt", "uncommitted local edit\n")
        code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertIn("第 2 步", out)
        self.assertIn("未提交改动", out)
        self.assertEqual(before, self.head())
        self.assertIsNone(self.tag_sha())
        self.assertEqual([], self.records)

    def test_staged_tracked_change_is_refused(self):
        """C1：已跟踪文件有已暂存改动，仍然拒绝，master 不动。

        只放未跟踪文件时不该拦，但把改动 git add 进暂存区就是「要进这次提交」
        的信号，合并会把别人的改动一起带进去，所以照样拒绝。
        """
        self.branch_work({"feature.txt": "feature\n"})
        before = self.head()
        self.write("notes.txt", "staged local edit\n")
        self.git("add", "notes.txt")
        code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertIn("第 2 步", out)
        self.assertIn("未提交改动", out)
        self.assertEqual(before, self.head(), "已跟踪文件有改动时 master 不许动")
        self.assertIsNone(self.tag_sha())
        self.assertEqual([], self.records)

    def test_untracked_files_do_not_block_and_are_reported(self):
        """C2：只有未跟踪文件时照常合并，且输出列出它们、说明没被合进去。

        并行开发线（.agents/skills/skill-routing/、PRD-004、plan-005）留在工作区
        里是常态，它们不参与这次合并，却曾经把合并整体拦住。
        """
        self.branch_work({"feature.txt": "feature\n"})
        self.write("scratch/notes.md", "local only\n")
        self.write("PRD-999-local.md", "local only\n")
        before = self.head()
        code, out = self.run_merge()
        self.assertEqual(0, code, out)
        after = self.head()
        self.assertNotEqual(before, after, "未跟踪文件不许拦住合并")
        self.assertEqual(before, self.head("HEAD^1"))
        self.assertEqual(before, self.tag_sha())
        self.assertEqual(1, len(self.records))
        # 输出要点名列出，并说清它们没有进这次合并
        # （`git status` 默认把未跟踪目录集成为一行，所以这里断言的是目录本身）
        self.assertIn("scratch/", out)
        self.assertIn("PRD-999-local.md", out)
        self.assertIn("没有被合进去", out)
        # 文件本身仍在工作区，且不在合并结果里
        self.assertTrue((self.repo / "scratch/notes.md").is_file(), "未跟踪文件不该被删")
        merged_files = self.git("ls-tree", "-r", "--name-only", after).stdout.split()
        self.assertNotIn("scratch/notes.md", merged_files)
        self.assertNotIn("PRD-999-local.md", merged_files)

    def test_conflict_aborts_without_touching_target(self):
        """两边改同一个文件：中止并列出文件，master 不动，回退点还没建。"""
        self.branch_work({"notes.txt": "branch side\n"})
        self.write("notes.txt", "master side\n")
        self.commit("master side")
        before = self.head()
        code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertIn("第 3 步", out)
        self.assertIn("冲突", out)
        self.assertIn("notes.txt", out)
        self.assertEqual(before, self.head())
        self.assertIsNone(self.tag_sha())
        self.assertEqual(1, self.worktree_count())

    def test_failing_tests_leave_target_and_tag_intact(self):
        """C2：测试失败时 master 指向不变、tag 还在、临时 worktree 删干净。"""
        self.branch_work({"tests/test_bad.py": FAILING})
        before = self.head()
        code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertIn("第 5 步", out)
        self.assertIn("测试失败", out)
        self.assertEqual(before, self.head(), "测试失败时 master 不许动")
        self.assertEqual(before, self.tag_sha(), "回退点必须还在")
        self.assertEqual([], self.records, "失败时不许写合并记录")
        self.assertEqual(1, self.worktree_count(), "临时 worktree 必须删干净")

    def test_success_creates_merge_commit_and_record(self):
        """C3：master 前进一个 --no-ff 合并提交，并把合并记录写回工单。"""
        self.branch_work({"feature.txt": "feature\n"})
        before = self.head()
        # 先把分支 tip 抓下来：合并成功之后清理会把这个分支删掉（见下一个用例）。
        tip_before = self.head(f"refs/heads/{self.BRANCH}")
        code, out = self.run_merge()
        self.assertEqual(0, code, out)
        after = self.head()
        self.assertNotEqual(before, after)
        self.assertEqual(before, self.head("HEAD^1"), "第一个父提交应是合并前的 master")
        parents = self.git("rev-list", "--parents", "-n", "1", after).stdout.split()
        self.assertEqual(3, len(parents), "合并提交必须有两个父提交（--no-ff）")
        self.assertEqual(before, self.tag_sha(), "回退点指向合并前的 master")
        self.assertEqual(1, len(self.records))
        self.assertEqual(after, self.records[0]["commit"])
        self.assertEqual("master", self.records[0]["target_branch"])
        self.assertIn("OK", self.records[0]["tests"], "测试结论取汇总行")
        # 合并记录里要写下「被验收的那棵树」：登记时传的就是分支 tip。
        self.assertEqual(tip_before, self.records[0]["reviewed_sha"])
        self.assertEqual(1, self.worktree_count())


class TempRepoCaseTail(RepoFixture):
    """TempRepoCase 后半段：冲突/失败/成功路径、回退点、新旧提交与拒绝分支。"""

    def test_cleanup_runs_on_normal_merge_path(self):
        """C2：真合并成功之后，`.worktrees/<单号>` 与 `ticket/<单号>` 都要没了。

        以前只有 `--record-only` 调 `cleanup_after_record`，正常合并路径录完记录就
        收工，工作树与分支留在原地：一个已经合进 master 的分支还挂在 `.worktrees/` 下面，
        看起来像「这单还在做」。这里跑一次真合并，然后去 git 里核两样东西都没了。
        """
        self.branch_work({"feature.txt": "feature\n"})
        worktree = self.repo / ".worktrees" / self.TICKET
        worktree.parent.mkdir(parents=True, exist_ok=True)
        self.git("worktree", "add", str(worktree), self.BRANCH)
        self.assertTrue(worktree.is_dir(), "夹具前提：工作树真的建出来了")
        self.assertEqual(2, self.worktree_count(), "夹具前提：主检出 + 工单工作树")
        code, out = self.run_merge()
        self.assertEqual(0, code, out)
        self.assertEqual("master", self.git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip())
        self.assertFalse(worktree.exists(), f"合并成功后工作树应该没了：{out}")
        listed = self.git("worktree", "list", "--porcelain").stdout
        self.assertNotIn(".worktrees", listed, f"git worktree 清单里不该再有它：{listed}")
        branch = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{self.BRANCH}"],
            cwd=str(self.repo), capture_output=True, text=True,
            env={**os.environ, **self.env},
        )
        self.assertNotEqual(0, branch.returncode, "合并成功后工单分支应该被删除")
        # 清理真的发生了，而不是「本来就没有」：记录也在。
        self.assertEqual(1, len(self.records))

    # --repo 指向工作树（AW-131） ------------------------------------------

    def test_repo_pointing_at_a_worktree_cleans_up_the_ticket_worktree(self):
        """C1：`--repo` 指向工作树时，清理也要找到出单工作树与分支。

        CH-096 现场：`--repo .worktrees/master` 时，清理按 `--repo` 拼成
        `.worktrees/master/.worktrees/CH-096`，报「工作树不存在，跳过」；随后
        `git branch -d` 因为分支还被那条工作树占着而失败，只能人工收尾。
        这里断言合并成功之后，出单工作树与分支都没了。
        """
        self.branch_work({"feature.txt": "feature\n"})
        # 同一分支只能被一处检出：主检出让开到占位分支，master 就能单独检出到工作树。
        worktree_master = self.repo / ".worktrees" / "master"
        worktree_master.parent.mkdir(parents=True, exist_ok=True)
        self.git("checkout", "-b", "holding", "master")
        self.git("worktree", "add", str(worktree_master), "master")
        ticket_worktree = self.repo / ".worktrees" / self.TICKET
        self.git("worktree", "add", str(ticket_worktree), self.BRANCH)
        self.assertEqual(3, self.worktree_count(), "夹具前提：主检出 + master 工作树 + 出单工作树")
        before = self.head("master")
        code, out = self.run_merge(repo=worktree_master)
        self.assertEqual(0, code, out)
        self.assertNotEqual(before, self.head("master"), "合并应让 master 前进")
        self.assertFalse(ticket_worktree.exists(), f"出单工作树应该被删掉：{out}")
        self.assertTrue(worktree_master.is_dir(), "不能删掉跑合并的那个工作树")
        self.assertNotIn("清理要靠人了", out, "清理不该落到人工")
        self.assertIn("清理：已删除工作树", out)
        self.assertIn("清理：已删除分支", out)
        self.assertEqual(1, len(self.records))

    def test_rerun_after_failing_preview_is_not_blocked_by_the_tag(self):
        """C2：第 5 步测试红之后再跑同一条命令，不被「回退点已存在」挡住。

        以前第 4 步不分情形地把已有 tag 当成「之前合过」，重跑必须先人工
        `git tag -d pre-merge-<单号>`。回退点指向当前目标 head 时它只是上一轮的
        遗留，沿用即可；这项断言同时钉住「沿用之后回退点仍指向合并前的 master」。
        """
        self.branch_work({"tests/test_bad.py": FAILING})
        before = self.head()
        code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertIn("第 5 步", out)
        self.assertEqual(before, self.head(), "夹具前提：目标分支一动未动")
        self.assertEqual(before, self.tag_sha(), "夹具前提：回退点已经打好了")

        # 修好测试，直接重跑同一条命令。
        self.git("checkout", self.BRANCH)
        self.git("rm", "-q", "tests/test_bad.py")
        self.git("commit", "-m", "修好测试")
        self.git("checkout", "master")
        code, out = self.run_merge()
        self.assertEqual(0, code, out)
        self.assertIn("沿用", out, "重跑应说明回退点是沿用的，不是覆盖旧的")
        self.assertEqual(before, self.tag_sha(), "回退点仍指向合并前的 master")
        self.assertEqual(1, len(self.records))

    def test_existing_tag_pointing_elsewhere_still_refuses(self):
        """回退点指向别处时照旧拒：不覆盖旧回退点，目标分支不被动。

        与上一条是一对：放行只给「tag 指向当前目标 head」那一种现场，
        否则两次合并会混成一个回退位置。
        """
        self.branch_work({"feature.txt": "feature\n"})
        old_master = self.head()
        self.write("later.txt", "later\n")
        self.commit("master 又往前走了")
        self.git("tag", self.TAG, old_master)
        self.branch_work({"feature2.txt": "feature 2\n"}, message="分支再提交一次")
        before = self.head()
        code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertIn("第 4 步", out)
        self.assertIn("已存在", out)
        self.assertEqual(before, self.head(), "被拒时目标分支不许动")
        self.assertEqual(old_master, self.tag_sha(), "旧回退点不许被覆盖")
        self.assertEqual([], self.records)

    # 被验收的树与要合的树 ------------------------------------------------

    def test_tip_moved_after_review_is_refused_before_any_write(self):
        """C5：验收之后又提交一次，合并必须一步不动地失败，并打出两个 sha。

        这就是这张单存在的缝：以前 `merges` 只记「合到了哪个提交」，不记「验收的是哪棵树」，
        于是验收后又提交一次也照样合得进去，而库里查不出来。断言的是四样没动：
        master、回退点 tag、临时工作树、合并记录。
        """
        self.branch_work({"feature.txt": "feature\n"})
        reviewed = self.head(f"refs/heads/{self.BRANCH}")
        self.reviewed_head = reviewed
        self.branch_work({"feature2.txt": "after the review\n"}, message="提交发生在验收之后")
        tip = self.head(f"refs/heads/{self.BRANCH}")
        self.assertNotEqual(reviewed, tip)
        master_before = self.head()
        code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertIn("第 2 步", out)
        self.assertIn(f"被验收的 {reviewed}", out)
        self.assertIn(f"现在要合的 {tip}", out)
        self.assertEqual(master_before, self.head(), "master 一指头都不许动")
        self.assertIsNone(self.tag_sha(), "这一步不该打回退点")
        self.assertEqual([], self.records, "不许写合并记录")
        self.assertEqual(1, self.worktree_count(), "连临时工作树都不该建")
        # 回退到被验收的那个提交就能合：判的是两棵树是否相同，不是「有没有人再提交过」。
        self.git("checkout", "-B", self.BRANCH, reviewed)
        self.git("checkout", "master")
        code, out = self.run_merge()
        self.assertEqual(0, code, out)
        self.assertEqual(reviewed, self.records[0]["reviewed_sha"])

    def test_legacy_submission_without_a_sha_merges_as_unverified(self):
        """老提交（head_sha 为 NULL）不静默放行，也不全堵死：按 unverified 落库。"""
        self.branch_work({"feature.txt": "feature\n"})
        self.reviewed_head = None
        code, out = self.run_merge()
        self.assertEqual(0, code, out)
        self.assertIn("没有记录 head sha", out)
        self.assertEqual("unverified", self.records[0]["reviewed_sha"])

    def test_record_only_also_compares_the_merged_tree(self):
        """--record-only 比的是那次合并合进来的那一支：不等同样拒绝，不写记录。"""
        self.branch_work({"feature.txt": "feature\n"})
        self.git("merge", "--no-ff", self.BRANCH, "-m", "merge")
        merged_tip = self.head(f"refs/heads/{self.BRANCH}")
        self.reviewed_head = "0" * 40
        code, out = self.run_merge(record_only=True)
        self.assertEqual(1, code, out)
        self.assertIn("被验收的", out)
        self.assertEqual([], self.records)
        # 改成真实 tip 就能收口，写下的 reviewed_sha 就是那一支。
        self.reviewed_head = merged_tip
        code, out = self.run_merge(record_only=True)
        self.assertEqual(0, code, out)
        self.assertEqual(merged_tip, self.records[0]["reviewed_sha"])

    def test_dry_run_does_not_touch_target(self):
        """dry-run 跑到预演就停：master 不动、不打 tag、不写记录。"""
        self.branch_work({"feature.txt": "feature\n"})
        before = self.head()
        code, out = self.run_merge(dry_run=True)
        self.assertEqual(0, code, out)
        self.assertIn("dry-run", out)
        self.assertEqual(before, self.head())
        self.assertIsNone(self.tag_sha())
        self.assertEqual([], self.records)
        self.assertEqual(1, self.worktree_count())

    # 第 1 步的两道门 ------------------------------------------------------

    def test_ticket_not_done_is_refused(self):
        self.branch_work({"feature.txt": "feature\n"})
        self.ticket_info["state"] = "awaiting_review"
        before = self.head()
        code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertIn("第 1 步", out)
        self.assertIn("done", out)
        self.assertEqual(before, self.head())
        self.assertIsNone(self.tag_sha())

    def test_ticket_already_merged_is_refused(self):
        """第 1 步的「已有合并记录」提示要印出真实 commit_sha 与 target_branch。

        行的形状照 get_ticket 的真实回执来：merges 表的字段是 commit_sha，不是
        commit。旧用例写成 {"commit": ...}，于是提示读 .get("commit") 永远拿到
        None，而测试只断言「不报错、文案里有那四个字」——两个错互相掩盖（AW-024）。
        所以这里既用真实键名，也真的断言提交号出现在文案里。
        """
        self.branch_work({"feature.txt": "feature\n"})
        sha = "7adcfaf0c547bf10e27651d824af6c2971694361"
        self.ticket_info["merges"] = [{"commit_sha": sha, "target_branch": "master"}]
        before = self.head()
        code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertIn("第 1 步", out)
        self.assertIn("已有合并记录", out)
        self.assertIn(sha, out, f"提示里应出现真实提交号，实际输出：{out}")
        self.assertIn("master", out, f"提示里应出现目标分支，实际输出：{out}")
        self.assertNotIn("None", out, f"提示不许把读不到的字段印成 None：{out}")
        self.assertEqual(before, self.head())
        self.assertIsNone(self.tag_sha())



SCHEMA_STUB_12 = """SCHEMA_VERSION = 12
"""
SCHEMA_STUB_13 = """SCHEMA_VERSION = 13
"""

class SchemaGateTest(RepoFixture):
    """第 7 步的 schema 闸门（AW-104）：先对齐库，再写记录。

    这一段的起因是今天三次 schema 迁移全是手工做的：`auto_merge` 的顺序是
    「合并 → 跑测试 → 写记录」，而写记录用的是合并后的代码——代码已经升到新 schema、
    库还在旧的，`merge_ticket` 直接 `SCHEMA_MISMATCH`；更隐的一次是写记录居然成功了，
    因为进程里那份 `task_center` 是启动时载入的旧模块，它看到「库 11、我期待 11」一路绿灯。

    所以这两条用例断言的不是「迁移被调用了」，而是两个世界对齐后的现场：
    库里到底停在哪一代、记录写下的那一刻库里是哪一代、失败时记录在不在、快照在不在。
    迁移本身在这里用替身（把 `PRAGMA user_version` 写高一格）：真实的迁移链属于
    `task_center` 自己的用例，这一段只负责「该不该跑、先跑还是后跑」。
    """

    def setUp(self):
        super().setUp()
        # 合并前仓库里就有一份 task_center/db.py：闸门只读它的 SCHEMA_VERSION 那一行。
        self.write("task_center/db.py", SCHEMA_STUB_12)
        self.commit("task_center stub")
        self.db = self.root / "center.sqlite3"
        self.make_database(12)
        self.migrated = []
        self.versions_at_record = []
        self.bumped = []

    def make_database(self, version):
        conn = sqlite3.connect(self.db)
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS marker(id INTEGER PRIMARY KEY, note TEXT)")
            conn.execute("INSERT OR REPLACE INTO marker(id, note) VALUES(1, 'before migrate')")
            conn.execute(f"PRAGMA user_version={version}")
            conn.commit()
        finally:
            conn.close()

    def user_version(self, path=None):
        conn = sqlite3.connect(path or self.db)
        try:
            return conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()

    def marker(self, path):
        conn = sqlite3.connect(path)
        try:
            return conn.execute("SELECT note FROM marker WHERE id=1").fetchone()[0]
        finally:
            conn.close()

    def migrator(self, *, ok=True, to_version=13):
        def migrate(*, repo, db_path, python, env):
            self.migrated.append(str(db_path))
            if not ok:
                return False, '{"ok": false, "error": {"code": "SCHEMA_MISMATCH", "message": "Unsupported schema version"}}'
            conn = sqlite3.connect(db_path)
            try:
                conn.execute(f"PRAGMA user_version={to_version}")
                conn.commit()
            finally:
                conn.close()
            return True, json.dumps({"ok": True, "result": {"from_version": to_version - 1, "schema_version": to_version}})

        return migrate

    def record(self, payload):
        # 记录落库的那一刻，库里是第几代？这一句就是「先迁移、后记录」的直接证据。
        self.versions_at_record.append(self.user_version())
        return super().record(payload)

    def gate(self, **kwargs):
        return auto_merge.SchemaGate(repo=self.repo, db_path=self.db, migrator=self.migrator(**kwargs))

    def snapshots(self):
        return sorted(self.root.glob(f"{self.db.name}.pre-migrate-*"))

    def test_auto_merge_migrates_before_record(self):
        """合并改了 SCHEMA_VERSION：先文件层快照 → migrate → 再写记录，不必人工 --record-only。"""
        self.branch_work({"task_center/db.py": SCHEMA_STUB_13}, "bump schema to 13")
        code, out = self.run_merge(db_path=self.db, schema_gate=self.gate())
        self.assertEqual(0, code, out)
        self.assertEqual([str(self.db)], self.migrated, out)
        self.assertEqual(13, self.user_version(), "库要跟上合并后的代码")
        self.assertEqual([13], self.versions_at_record, "记录必须写在迁移之后")
        self.assertEqual(1, len(self.records), out)
        snapshots = self.snapshots()
        self.assertEqual(1, len(snapshots), out)
        self.assertEqual(12, self.user_version(snapshots[0]), "快照是迁移前的那一代")
        self.assertEqual("before migrate", self.marker(snapshots[0]), "快照要带上原有数据")
        self.assertIn(str(snapshots[0]), out, "输出要打印快照路径")

    def test_auto_merge_refuses_when_migrate_fails(self):
        """migrate 失败：不写记录、不回滚代码、报明确状态并打印快照路径。"""
        self.branch_work({"task_center/db.py": SCHEMA_STUB_13}, "bump schema to 13")
        before = self.head()
        code, out = self.run_merge(db_path=self.db, schema_gate=self.gate(ok=False))
        self.assertEqual(1, code, out)
        self.assertEqual([], self.records, "迁移失败时一条合并记录都不许写")
        self.assertEqual(12, self.user_version(), "迁移失败不许动库")
        self.assertIn("SCHEMA_MIGRATE_FAILED", out)
        snapshots = self.snapshots()
        self.assertEqual(1, len(snapshots), out)
        self.assertEqual(12, self.user_version(snapshots[0]))
        self.assertIn(str(snapshots[0]), out, "失败时要打印快照路径")
        # 不回滚代码：那次合并提交还在目标分支上（要修的是迁移，不是把合并抹掉）。
        self.assertNotEqual(before, self.head(), "合并提交不许被撤掉")
        self.assertIn(
            f"Merge {self.BRANCH} into master",
            self.git("log", "-1", "--pretty=%s").stdout,
        )

    def test_record_is_written_after_reloading_the_module(self):
        """写记录前要按磁盘重新载入 task_center：长命进程里那份是合并前的旧模块。"""
        self.branch_work({"task_center/db.py": SCHEMA_STUB_13}, "bump schema to 13")
        used = []

        def reload_recorder(expected_version):
            self.bumped.append(expected_version)

            def recorder(payload):
                used.append(payload)
                return {"merge_id": "merge-reloaded", **payload}

            return recorder

        code, out = self.run_merge(db_path=self.db, schema_gate=self.gate(), reload_recorder=reload_recorder)
        self.assertEqual(0, code, out)
        self.assertEqual([13], self.bumped, "重新载入要在迁移之后、写记录之前")
        self.assertEqual(1, len(used), out)
        self.assertEqual([], self.records, "写记录必须用重新载入后的那份，不是原地闭包")


    def test_stale_database_is_migrated_before_the_ticket_is_read(self):
        """库落后于磁盘上的代码时，先迁移再读工单：否则 --record-only 连第 1 步都进不去。

        这是「迁移失败之后修好、再收口」那条路：代码已经在目标分支上（schema 13），
        库还停在 12。不先把库迁过去，按新代码打开中心库就是 SCHEMA_MISMATCH——
        连工单读不出来，谈不上找合并提交、补记录。
        """
        self.branch_work({"task_center/db.py": SCHEMA_STUB_13}, "bump schema to 13")
        self.git(
            "merge", "--no-ff", self.BRANCH,
            "-m", f"Merge {self.BRANCH} into master（工单 {self.TICKET}）",
        )
        self.assertEqual(13, auto_merge.schema_version_on_disk(self.repo))
        self.assertEqual(12, self.user_version())
        seen_at_read = []
        ticket = self.ticket()

        def reader(ticket_id):
            seen_at_read.append(self.user_version())
            return ticket

        code, out = self.run_merge(
            record_only=True,
            db_path=self.db,
            schema_gate=self.gate(),
            ticket_reader=reader,
        )
        self.assertEqual(0, code, out)
        self.assertEqual([13], seen_at_read, "读工单之前库就得是 13（否则按新代码读不动旧库）")
        self.assertEqual(13, self.user_version())
        self.assertEqual(1, len(self.records), out)

    def test_schema_version_probe_accepts_a_relative_db(self):
        """AW-142：`--db .data/task-center.sqlite3` 是相对路径，`Path.as_uri()` 不接它。

        起点是那个人人能跑出来的命令：在仓库根用相对 `--db` 跑 `--dry-run`，闸门第一句
        就读库，`as_uri()` 抛 `ValueError: relative paths can't be expressed as file URIs`
        ——一条 traceback，而不是文档化的退出码。
        """
        nested = self.root / "nested"
        nested.mkdir()
        cwd = Path.cwd()
        os.chdir(nested)
        self.addCleanup(os.chdir, cwd)
        rel = os.path.relpath(self.db, Path.cwd())
        self.assertFalse(Path(rel).is_absolute(), f"用例本身没造出相对路径：{rel}")
        self.assertEqual(12, auto_merge.schema_version_in_database(rel))


PIN_MARKER = "没有测试读取收尾包"
PIN_GUARD = "AW123_CLOSING_READ_PIN"


class ClosingPackageReadByTestsTest(unittest.TestCase):
    """钉住放行的代价：测试不许读工作区里的那三个收尾包文件。

    `auto_merge` 合完之后会在**真实检出**上再跑一遍全量测试，而收尾包那时可能
    正写了一半。只要有测试去读它，脏内容就能让这一场测试变红，于是合并被
    `git reset --hard` 回滚——放行等于白放，还多一次假失败。

    做法是拿 `sys.addaudithook` 拦 `open`：先按文件名筛出**提到这三个文件名**
    的测试文件（导入时也挂着钩子），再只跑其中源码里提到这三个名字的测试方法
    （不读它们的模块与方法不可能读到它们），断言没有一次 open 落在仓库根的
    `tasks/round.md` / `tasks/rounds.md` / `tasks/closing-*.md` 上。
    不再重跑三个完整测试模块（PRD-017 R4）：筛选按文件内容即时算，新增一个读
    收尾包的测试方法仍会被选中并判红；一条方法都没选中则直接失败，不报绿。

    整个 test_auto_merge*.py 家族被排除在外（AW-186 拆分后包括本模块与各兄弟
    模块）：它们的用例都在临时仓库里造这三个文件，自己提到这些名字却并不读
    工作区里的收尾包；「跑自己」还会无限递归。这条排除写在用例里，不藏在实现上。
    """

    # 审计钩子装上就摘不掉，所以必须另起一个进程；子进程里用这个开关让本用例
    # 自己跳过，否则「跑候选模块」会把本用例再跑一遍。
    PIN_DRIVER = '''
import ast
import importlib.util
import os
import sys
import unittest
from pathlib import Path

repo = Path(sys.argv[1]).resolve()
tasks = (repo / "tasks").resolve()
markers = ("round.md", "rounds.md", "closing-")
violations = []


def is_closing_package(path):
    name = path.name.casefold()
    if path.parent != tasks:
        return False
    return name in ("round.md", "rounds.md") or (
        name.startswith("closing-") and name.endswith(".md")
    )


def hook(event, args):
    if event != "open":
        return
    target = args[0]
    try:
        text = os.fsdecode(target) if isinstance(target, bytes) else str(target)
        path = Path(text).resolve()
    except Exception:
        return
    if is_closing_package(path):
        violations.append(str(path))


sys.addaudithook(hook)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass
if str(repo) not in sys.path:
    sys.path.insert(0, str(repo))

bad = 0
ran = 0
for spec in sys.argv[2:]:
    suite_dir, filename = spec.split("::")
    where = repo / suite_dir
    path = where / filename
    if str(where) not in sys.path:
        sys.path.insert(0, str(where))
    module_name = "pin_" + suite_dir.strip("/").replace("/", "_") + "_" + path.stem
    module_spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(module_spec)
    sys.modules[module_name] = module
    module_spec.loader.exec_module(module)

    source = path.read_text(encoding="utf-8", errors="replace")
    lines = source.splitlines()
    tree = ast.parse(source)

    def node_text(node):
        return chr(10).join(lines[node.lineno - 1:node.end_lineno])

    names = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test"):
            if any(marker in node_text(node) for marker in markers):
                names.append(node.name)
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name.startswith("test"):
                    if any(marker in node_text(item) for marker in markers):
                        names.append(f"{node.name}.{item.name}")

    if not names:
        continue
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for name in names:
        suite.addTests(loader.loadTestsFromName(f"{module_name}.{name}"))
    ran += len(names)
    result = unittest.TextTestRunner(stream=sys.stdout, verbosity=1).run(suite)
    if not result.wasSuccessful():
        bad = 1

if violations:
    print("违规：这些测试读了工作区里的收尾包：")
    for item in sorted(set(violations)):
        print("  " + item)
    raise SystemExit(1)
if ran == 0:
    print("没有选到任何一条提到收尾包的测试方法：候选集为空，这条用例什么也没查")
    raise SystemExit(1)
print("%s")
raise SystemExit(bad)
''' % PIN_MARKER

    def candidates(self):
        """仓库里提到这三个文件名的测试文件；test_auto_merge*.py 家族不进去（见类说明）。

        文件级只做粗筛，子进程再按 AST 把范围缩到提到这三个名字的测试方法；
        拆出来的各 auto_merge 测试模块都提到这三个名字（在临时仓库里造它们），
        若不按前缀排除会把兄弟们收进候选并在子进程里重跑。
        """
        markers = ("round.md", "rounds.md", "closing-")
        found = []
        for suite in ("tests", "tools"):
            for path in sorted((HERE.parent / suite).glob("test_*.py")):
                if path.name.startswith("test_auto_merge") and path.name.endswith(".py"):
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                if any(marker in text for marker in markers):
                    found.append(f"{suite}::{path.name}")
        return found

    def test_no_test_reads_the_working_tree_closing_package(self):
        if os.environ.get(PIN_GUARD):
            self.skipTest("已在钉住用例的子进程里，跳过自己")
        if not project_doctor.is_repository(HERE.parent):
            # 这条用例要拿各处用例真跑一遍：它自己起子进程，把提到三个收尾包文件的测试
            # 模块导进来跑。源码包（Release 的 source.zip）解压出来的目录不是 git 工作树，
            # 被它拉起来的那些模块里有靠 `git diff --cached` 的前提，在那里只会跳过——
            # 跑出来的结论不完整，不如直接说清这里判不了（AWK-115）。
            self.skipTest(
                f"不在 git 工作树里（{HERE.parent}）：被这条用例拉起来跑的各处用例里，"
                "有的前提是暂存区，这里判不全。想看它真跑，先在这个目录 `git init` 并提交一次。"
            )
        candidates = self.candidates()
        self.assertTrue(candidates, "至少该扫到几个提到收尾包的测试模块，否则这条用例什么也没查")

        with tempfile.TemporaryDirectory() as tmp:
            driver = Path(tmp) / "pin_closing_reads.py"
            driver.write_text(self.PIN_DRIVER, encoding="utf-8")
            env = {**os.environ, PIN_GUARD: "1", "PYTHONIOENCODING": "utf-8"}
            proc = subprocess.run(
                [sys.executable, str(driver), str(HERE.parent), *candidates],
                cwd=str(HERE.parent),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
            )
        self.assertEqual(0, proc.returncode, proc.stdout + proc.stderr)
        self.assertIn(PIN_MARKER, proc.stdout, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()

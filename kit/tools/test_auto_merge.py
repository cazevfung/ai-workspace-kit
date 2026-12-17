"""tools/auto_merge.py 自己的用例：五种情况都要断言「目标分支到底动没动」。

AW-018 的验收条件不是「能合并」，而是「不该合并的时候 master 一指头都不能动」。
所以每种情况都用临时 git 仓库跑真实流程，断言的是 commit sha，不是输出里有没有
「失败」两个字：

1. 源分支没领先 → 拒绝；
2. 已跟踪文件有改动（未暂存或已暂存）→ 拒绝；只有未跟踪文件 → 照常合并，
   且输出列出这些文件、说明它们没被合进去（AW-023）；
3. 有冲突 → 中止，master 不动，tag 都还没打；
4. 测试失败 → master 不动，tag 还在，临时 worktree 删干净；
5. 全部通过 → master 前进一个 --no-ff 合并提交，且调用了（假的）merge_ticket；
6. 主检出停在 ticket/AW-0xx → 拒绝（否则 `git merge` 会把 master 合进那条工单分支，
   方向反了），master 与当前分支的 commit 都不变，tag 不打；
7. 锁（AW-027）与锁的作用域（AW-029）：锁在 git 公共目录里，主检出与工作树共用
   同一把——工作树里占着锁时主检出的合并被拒，反过来也一样；
8. 环境异常（AW-032）：git 不在 PATH 里、git 超时、锁目录写不进去，都收成工具
   自己的三行 Fail，且「找不到 git 命令」与「不是 git 仓库」是两句不同的说法。

9. 分支要新增的路径撞上工作区未跟踪文件（AW-050）：在**真合并之前**就停下，
   指名文件、给出补救，master / 回退点 / 合并记录一指头不动，用户文件不删不搬。

10. 半截合并（AW-059）：`git merge` 已经成功、合并记录还没写时，`--record-only`
   把第 2 步的判据反过来问（源分支必须已经全在目标里），在目标的祖先里按
   `parent2` 找那次合并提交，跑全绿才写记录，写成功才清工作树与分支。
   分支还领先、已有记录、测试红、快进历史没有合并提交——四种情形各自拒绝，
   且拒绝时工作树、分支、`merges` 行数都原样。正常合并路径另外写一份
   `.data/merge-journal/<工单号>.json`，写记录成功后删掉。

11. 回执预检（AW-062）：`notices` 为空时正常合并**一步都不动**就退出（`NO_NOTICE`），
   而不是 `git merge` 已经落进目标分支、到第 7 步才被 `merge_ticket` 拒。
   断言的是五样：master、回退点 tag、journal、临时工作树与分支都没变。
   `failed` 也算走过，照样合得下去；`--record-only` 不受这道前置影响。

12. 预演与提示的边界（AW-064）：`--dry-run` 不再被回执预检就地终止，零回执的单
   照样能走到冲突预演与临时 worktree 测试（而同一个单真合并仍被拒）；
   `--record-only` 撞 `NO_NOTICE` 时提示指向「补一条回执」，不再指回命令自己。

13. 收尾包与合并不互斥（AW-123）：`tasks/closing-*.md` / `tasks/round.md` /
   `tasks/rounds.md` 是收尾包的三个路径，它们天然写在合并之前——没写完时既不能
   提交也不能丢。第 2 步对这**三个路径**放行，其它已跟踪文件照旧一步不动地拒，
   并在结尾固定打一行「收尾包仍待提交」。放行的代价由一条用例钉住：测试不许读
   这三个文件，否则合并后在真实检出上跑的那一场测试会被脏内容改判。

临时仓库里放的是真实的 `tools/run_tests.py` 副本，所以「测试失败」这一条跑的是
真的全量测试闸门，不是桩。测试不碰真实仓库、不联网，也不依赖当前分支名。
"""

"""拆分说明（AW-186）：本模块仍是 auto_merge 用例的一部分，按主题拆出的兄弟模块
tools/test_auto_merge_*.py 通过 tools/auto_merge_test_support.py 复用本文件里的夹具；
用例与断言一条未删。"""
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

REAL_RUN_TESTS = HERE / "run_tests.py"

PASSING = """import unittest


class Ok(unittest.TestCase):
    def test_ok(self):
        self.assertTrue(True)
"""

FAILING = """import unittest


class Bad(unittest.TestCase):
    def test_bad(self):
        self.fail("这个用例故意失败，用来验证合并前必须跑绿")
"""

class FakeCenter:
    def __init__(self, replies):
        self.replies = replies
        self.calls = []

    def execute(self, operation, payload, request_id=None):
        self.calls.append((operation, payload, request_id))
        return self.replies[operation]


class RepoFixture(unittest.TestCase):
    """每个用例一个独立的临时仓库：master + ticket/AW-900 分支。

    这里只放夹具与跑流程的小工具，不放用例：继承它的两个类各有用例，
    夹具类自己带用例的话，子类会把它们重跑一遍。
    """

    TICKET = "AW-900"
    BRANCH = "ticket/AW-900"
    TAG = "pre-merge-AW-900"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

        # 空全局配置，避免读进本机 core.hooksPath / 默认分支名之类的东西。
        config = self.root / "gitconfig"
        config.write_text("", encoding="utf-8")
        self.env = {
            "GIT_AUTHOR_NAME": "auto merge test",
            "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "auto merge test",
            "GIT_COMMITTER_EMAIL": "test@example.invalid",
            "GIT_CONFIG_GLOBAL": str(config),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
        }

        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-b", "master")
        self.write("tools/run_tests.py", REAL_RUN_TESTS.read_text(encoding="utf-8"))
        # 两处测试目录里的模块名不能重复：unittest discover 按文件名当模块名，
        # 两个 test_ok.py 会让第二处报 ImportError（真实仓库里也是各不重名）。
        self.write("tools/test_gate.py", PASSING)
        self.write("tests/test_sample.py", PASSING)
        self.write("notes.txt", "base\n")
        self.commit("base")

        self.ticket_info = {
            "id": self.TICKET,
            "project_id": "p-test",
            "title": "测试用合并工单",
            "state": "done",
            "merges": [],
            # 回执默认给一条：库里 merge_ticket 本来就要求 notices 非空，夹具单也得有，
            # 否则以后每个「正常路径」用例都在测另一件事（AW-062）。
            "notices": [{"status": "sent", "detail": "已把回执发回原会话"}],
        }
        self.records = []
        # `--fix-provenance` 只交 source / note，单独记一份，免得与合并记录混在一起。
        self.repairs = []
        # 「被验收的那棵树」的 sha：默认跟着分支 tip 走（正常路径），用例可以改成某个固定
        # 值造「验收后又提交」的现场，或改成 None 造 schema 9 之前的老提交。
        self.reviewed_head = "tip"
        # 这条提交从哪分叉出来（AW-148）：默认也跟 tip 走，于是「head_sha == base_sha」=
        # 这次尝试没造出提交。用例要造「真造过提交」的现场时把它改成别的 sha。
        self.reviewed_base = "tip"

    def ticket(self):
        """工单视图，等价于 `get_ticket`：提交数组里带两个 sha，最新一条在最后。"""
        head = self.reviewed_head
        if head == "tip":
            head = self.branch_tip() or None
        base = self.reviewed_base
        if base == "tip":
            base = self.branch_tip() or None
        return {**self.ticket_info, "submissions": [{"head_sha": head, "base_sha": base}]}

    # --- 临时仓库的小工具 -------------------------------------------------

    def git(self, *args, cwd=None):
        return subprocess.run(
            ["git", *args],
            cwd=str(cwd or self.repo),
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, **self.env},
        )

    def write(self, relpath, text):
        path = self.repo / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-m", message)

    def head(self, ref="HEAD"):
        return self.git("rev-parse", ref).stdout.strip()

    def branch_tip(self):
        """源分支 tip；分支还不存在时返回空串（合并流程自己会在第 2 步拒绝）。"""
        proc = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{self.BRANCH}"],
            cwd=str(self.repo), capture_output=True, text=True,
            env={**os.environ, **self.env},
        )
        return proc.stdout.strip() if proc.returncode == 0 else ""

    def tag_sha(self):
        proc = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"refs/tags/{self.TAG}"],
            cwd=str(self.repo), capture_output=True, text=True,
            env={**os.environ, **self.env},
        )
        return proc.stdout.strip() if proc.returncode == 0 else None

    def worktree_count(self):
        listing = self.git("worktree", "list", "--porcelain").stdout
        return len([line for line in listing.splitlines() if line.startswith("worktree ")])

    def branch_work(self, files, message="branch work"):
        """在 ticket/AW-900 上提交改动，再切回 master。"""
        self.git("checkout", "-B", self.BRANCH, "master")
        for relpath, text in files.items():
            self.write(relpath, text)
        self.commit(message)
        self.git("checkout", "master")

    def merge_left_unrecorded(self, *, by_hand=False):
        """造出「已经合了、记录没写」的半截现场；工作树与分支都留着。

        `by_hand=True` 用 `git commit` 落下合并提交（reflog 是 `commit (merge)`），
        这是「别人手工合的」那种现场（AWK-121）；不给时走 `git merge`，是工具自己
        合过、只是记录没写的那种现场（AWK-122）。
        """
        self.branch_work({"feature.txt": "feature\n"})
        if by_hand:
            self.git("merge", "--no-ff", "--no-commit", self.BRANCH)
            self.git("commit", "--no-verify", "-m",
                     f"Merge {self.BRANCH} into master（工单 {self.TICKET}）")
        else:
            self.git("merge", "--no-ff", self.BRANCH, "-m",
                     f"Merge {self.BRANCH} into master（工单 {self.TICKET}）")
        commit = self.head()
        self.git("worktree", "add", str(self.repo / ".worktrees" / self.TICKET), self.BRANCH)
        return commit

    # --- 跑一遍流程 -------------------------------------------------------

    def record(self, payload):
        self.records.append(payload)
        return {"merge_id": "merge-1", **payload}

    def record_repair(self, payload):
        self.repairs.append(payload)
        return {"merge_id": "merge-1", "changed": True, **payload}

    def failure_text(self, exc):
        """`main` 把 Fail 转成的三行（含可选的状态名）；两个跑流程的入口共用。"""
        chunks = [f"合并中止 · {exc.step}\n"]
        if getattr(exc, "code", ""):
            chunks.append(f"状态：{exc.code}\n")
        chunks.append(f"原因：{exc.reason}\n")
        if exc.fix:
            chunks.append(f"怎么补：{exc.fix}\n")
        return "".join(chunks)

    def run_repair(self):
        """只跑 `--fix-provenance` 那一条：读已有记录 → 按证据推来源 → 交 source/note。"""
        chunks = []
        try:
            code = auto_merge.repair_provenance(
                self.repo,
                self.TICKET,
                ticket_reader=lambda ticket_id: self.ticket(),
                repair_recorder=self.record_repair,
                emit=chunks.append,
                env=self.env,
            )
        except auto_merge.Fail as exc:
            chunks.append(self.failure_text(exc))
            code = 1
        return code, "".join(chunks)

    def run_merge(self, **kwargs):
        chunks = []
        # 默认用夹具自带的读卡函数；个别用例要监视「读工单那一刻库里是第几代」，可以换掉。
        reader = kwargs.pop("ticket_reader", None) or (lambda ticket_id: self.ticket())
        # `repo` 默认是主检出；AW-131 的用例要把 --repo 指向一个工作树。
        repo = kwargs.pop("repo", self.repo)
        try:
            code = auto_merge.run_merge(
                repo,
                self.TICKET,
                branch=self.BRANCH,
                target="master",
                ticket_reader=reader,
                merge_recorder=self.record,
                out=chunks.append,
                env=self.env,
                **kwargs,
            )
        except auto_merge.Fail as exc:
            # run_merge 用异常表达「哪一步没过」，main 负责转成退出码并打印补救；这里照做。
            chunks.append(f"合并中止 · {exc.step}\n")
            if getattr(exc, "code", ""):
                # main 会多印一行状态名；这里也必须印，否则用例断言不到「报的是哪个状态」。
                chunks.append(f"状态：{exc.code}\n")
            chunks.append(f"原因：{exc.reason}\n")
            if exc.fix:
                chunks.append(f"怎么补：{exc.fix}\n")
            code = 1
        return code, "".join(chunks)


class UntrackedOverlapTest(unittest.TestCase):
    """纯函数部分（AW-050）：分隔符与大小写不是差别，不同路径要放过。"""

    def test_separator_and_case_are_not_a_difference(self):
        """反斜杠与大小写都是同一个人在 Windows 上写同一个路径的两种写法。"""
        added = ["PRD/PRD-008-批量迁移技能内容.md"]
        untracked = ["prd\\PRD-008-批量迁移技能内容.MD"]
        self.assertEqual(untracked, auto_merge.untracked_overlap(added, untracked))

    def test_hit_is_reported_with_the_name_in_the_worktree(self):
        """报给用户的得是工作区里那个名字——他要按它去挪文件。"""
        hits = auto_merge.untracked_overlap(["PRD/A.md"], ["PRD/a.md"])
        self.assertEqual(["PRD/a.md"], hits)

    def test_different_paths_are_untouched(self):
        self.assertEqual([], auto_merge.untracked_overlap(
            ["feature.txt", "PRD/a.md"], ["notes.txt", "PRD/b.md", ".data/x"],
        ))

    def test_leading_dot_slash_and_trailing_slash_are_normalised(self):
        self.assertEqual(
            ["./PRD/a.md"],
            auto_merge.untracked_overlap(["PRD/a.md"], ["./PRD/a.md"]),
        )

    def test_duplicate_hits_are_collapsed(self):
        hits = auto_merge.untracked_overlap(["a.md", "./A.MD"], ["a.md"])
        self.assertEqual(["a.md"], hits)


class CenterBridgeTest(unittest.TestCase):
    """默认的工单读取与合并记录写入：只验 envelope，不连真实库。"""

    def test_reader_returns_ticket_and_reports_missing(self):
        center = FakeCenter({"get_ticket": {"ok": True, "result": {"id": "AW-900", "state": "done"}}})
        read = auto_merge.center_ticket_reader(center, "p-test")
        self.assertEqual("AW-900", read("AW-900")["id"])
        self.assertEqual("get_ticket", center.calls[0][0])
        self.assertEqual({"project_id": "p-test", "ticket_id": "AW-900"}, center.calls[0][1])

        missing = FakeCenter({"get_ticket": {"ok": False, "error": {"code": "NOT_FOUND", "message": "x"}}})
        read = auto_merge.center_ticket_reader(missing, "p-test")
        with self.assertRaises(auto_merge.Fail) as caught:
            read("AW-900")
        self.assertEqual(auto_merge.STEP_TICKET, caught.exception.step)

    def test_recorder_writes_merge_ticket_envelope(self):
        center = FakeCenter({"merge_ticket": {"ok": True, "result": {"merge_id": "m-1"}}})
        record = auto_merge.center_merge_recorder(center)
        payload = {
            "project_id": "p-test", "ticket_id": "AW-900", "commit": "a" * 40,
            "target_branch": "master", "tests": "tests/ 1 OK | 合计 1 项",
        }
        self.assertEqual("m-1", record(payload)["merge_id"])
        operation, sent, request_id = center.calls[0]
        self.assertEqual("merge_ticket", operation)
        self.assertEqual(payload, sent)
        self.assertEqual("auto-merge-AW-900", request_id)

    def test_recorder_reports_refusal_as_step_seven(self):
        center = FakeCenter({"merge_ticket": {"ok": False, "error": {"code": "ALREADY_MERGED", "message": "已有"}}})
        with self.assertRaises(auto_merge.Fail) as caught:
            auto_merge.center_merge_recorder(center)({"ticket_id": "AW-900"})
        self.assertEqual(auto_merge.STEP_RECORD, caught.exception.step)
        self.assertIn("ALREADY_MERGED", caught.exception.reason)


class ListUnmergedTest(unittest.TestCase):
    def exemptions(self, entries):
        """写一份临时豁免清单，返回路径。"""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "exemptions.json"
        path.write_text(json.dumps({"entries": entries}, ensure_ascii=False), encoding="utf-8")
        return path

    def ticket_reply(self, ticket_id, head_sha):
        return {"ok": True, "result": {"submissions": [{"head_sha": head_sha}],
                                       "notices": [], "attempts": []}}

    def test_splits_real_pending_from_historical_exemptions(self):
        """C4：真待合并与历史豁免分两栏，历史那栏带原因。"""
        center = FakeCenter({
            "list_unmerged": {"ok": True, "result": {"items": [
                {"id": "AW-014", "project_id": "ai-workspace", "title": "历史直做"},
                {"id": "AW-107", "project_id": "ai-workspace", "title": "刚验收完"},
            ], "count": 2}},
            "get_ticket": self.ticket_reply("AW-014", None),
        })
        path = self.exemptions([{"ticket_id": "AW-014", "project_id": "ai-workspace",
                                 "reason": "no_head_sha", "reason_text": "没有 head_sha"}])
        chunks = []
        auto_merge.list_unmerged_rows(center, chunks.append, exemptions_path=path)
        text = "".join(chunks)
        self.assertIn("真待合并（1 张）", text)
        self.assertIn("历史豁免（1 张", text)
        real, historical = text.split("历史豁免", 1)
        self.assertIn("AW-107", real)
        self.assertNotIn("AW-014", real.split("真待合并", 1)[1])
        self.assertIn("AW-014", historical)
        self.assertIn("no_head_sha", historical)

    def test_missing_exemption_file_lists_everything_as_real(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        center = FakeCenter({"list_unmerged": {"ok": True, "result": {"items": [
            {"id": "AW-014", "project_id": "ai-workspace", "title": "历史直做"},
        ], "count": 1}}})
        chunks = []
        auto_merge.list_unmerged_rows(center, chunks.append, exemptions_path=Path(tmp.name) / "absent.json")
        text = "".join(chunks)
        self.assertIn("真待合并（1 张）", text)
        self.assertIn("没有豁免清单", text)
        self.assertNotIn("历史豁免（", text)

    def test_exemption_that_now_has_a_head_sha_is_warned_and_listed_as_real(self):
        """C4 的反例：清单说它没有证据，现场却已经有 head_sha —— 不能靠旧清单把它藏起来。"""
        center = FakeCenter({
            "list_unmerged": {"ok": True, "result": {"items": [
                {"id": "AW-014", "project_id": "ai-workspace", "title": "历史直做"},
            ], "count": 1}},
            "get_ticket": self.ticket_reply("AW-014", "a" * 40),
        })
        path = self.exemptions([{"ticket_id": "AW-014", "project_id": "ai-workspace",
                                 "reason": "no_head_sha", "reason_text": "没有 head_sha"}])
        chunks = []
        auto_merge.list_unmerged_rows(center, chunks.append, exemptions_path=path)
        text = "".join(chunks)
        self.assertIn("真待合并（1 张）", text)
        self.assertIn("与现场不符", text)
        self.assertIn("AW-014", text)

    def test_lists_done_but_unmerged(self):
        center = FakeCenter({"list_unmerged": {"ok": True, "result": {"items": [
            {"id": "AW-014", "project_id": "ai-workspace", "title": "某工单"},
        ], "count": 1}}})
        chunks = []
        # 显式指向不存在的清单：用例不依赖仓库里那份生成出来的豁免清单。
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        items = auto_merge.list_unmerged_rows(center, chunks.append,
                                              exemptions_path=Path(tmp.name) / "absent.json")
        text = "".join(chunks)
        self.assertEqual(1, len(items))
        self.assertIn("AW-014", text)
        self.assertIn("auto_merge.py --ticket", text)

    def test_empty_list_still_reports_the_exemption_column(self):
        """AW-130：没有任何待合并单时，豁免那一栏也要打出来，与清单文件说同一件事。

        以前 `list_unmerged` 为空时整段提前 return，豁免那一栏根本不打——于是仓库里
        那份列着 51 张的旧清单没有任何一处被命令输出纠正。
        """
        center = FakeCenter({"list_unmerged": {"ok": True, "result": {"items": [], "count": 0}}})
        path = self.exemptions([{"ticket_id": "AW-004", "project_id": "ai-workspace",
                                 "reason": "no_head_sha", "reason_text": "没有 head_sha"}])
        chunks = []
        auto_merge.list_unmerged_rows(center, chunks.append, exemptions_path=path)
        text = "".join(chunks)
        self.assertIn("已验收但没有合并记录的工单（0 张）", text)
        self.assertIn("历史豁免（0 张", text)
        # 旧快照要说明去哪了：含 archived 的那句话就是文件与命令的同一件事。
        self.assertIn("archived", text)
        self.assertIn("backfill_merges.py --apply", text)

    def test_empty_exemption_file_says_zero_and_why(self):
        """清单本身就是空的时候：同样打「0 张」，并且不是「旧快照」那句。"""
        center = FakeCenter({"list_unmerged": {"ok": True, "result": {"items": [], "count": 0}}})
        chunks = []
        auto_merge.list_unmerged_rows(center, chunks.append, exemptions_path=self.exemptions([]))
        text = "".join(chunks)
        self.assertIn("历史豁免（0 张", text)
        self.assertIn("archived", text)
        self.assertNotIn("旧快照", text)

    def test_empty_list_says_so(self):
        center = FakeCenter({"list_unmerged": {"ok": True, "result": {"items": [], "count": 0}}})
        chunks = []
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.assertEqual([], auto_merge.list_unmerged_rows(
            center, chunks.append, exemptions_path=Path(tmp.name) / "absent.json"))
        self.assertIn("没有", "".join(chunks))


class ClosingPackagePathTest(unittest.TestCase):
    """纯函数：哪三个路径算收尾包。"""

    def test_round_and_rounds_and_closing_are_allowed(self):
        for path in (
            "tasks/round.md",
            "tasks/rounds.md",
            "tasks/closing-R-017.md",
            "tasks\\round.md",
            "./tasks/round.md",
            "Tasks/Round.md",
        ):
            self.assertTrue(auto_merge.closing_package_path(path), path)

    def test_other_paths_are_not(self):
        for path in (
            "tasks/plan-900-something.md",
            "tasks/round.md.bak",
            "notes/round.md",
            "tasks/sub/round.md",
            "tasks/closing-",
            "task_center/core.py",
            "docs/closing.md",
        ):
            self.assertFalse(auto_merge.closing_package_path(path), path)


class TestPlanResolutionTest(unittest.TestCase):
    """配置解析自己的用例：写错形状要在跑测试之前就报出来。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "merge-projects.json"

    def write(self, payload):
        self.path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def test_missing_file_means_every_project_uses_the_default(self):
        plan = auto_merge.resolve_test_plan("p-test", config_path=Path(self.tmp.name) / "nope.json")
        self.assertEqual("default", plan.kind)

    def test_each_kind_is_recognised(self):
        self.write({"projects": {
            "a": {"test_command": "python tools/run_tests.py"},
            "b": {"test_command": ["node", "--test"]},
            "c": {"test_glob": "tests/*.test.mjs", "test_argv": ["node"]},
        }})
        self.assertEqual("command", auto_merge.resolve_test_plan("a", config_path=self.path).kind)
        self.assertEqual("command", auto_merge.resolve_test_plan("b", config_path=self.path).kind)
        self.assertEqual("glob", auto_merge.resolve_test_plan("c", config_path=self.path).kind)
        self.assertEqual("default", auto_merge.resolve_test_plan("d", config_path=self.path).kind)

    def test_the_workspace_config_file_registers_harmony_and_leaves_the_default_alone(self):
        """真实那份配置的用例：鸿蒙那条能解出来，且本仓库仍走缺省。

        这条不跑真命令（它要 node 与那个仓库），只钉住形状：配置文件写坏时
        闸门会在每个人合并时当场报错，而那已经是别人的活。
        """
        plan = auto_merge.resolve_test_plan("cindy-harmony")
        self.assertEqual("glob", plan.kind)
        self.assertTrue(plan.glob.endswith(".test.mjs"), plan.glob)
        self.assertTrue(plan.base_argv, "glob 型必须带 test_argv")
        self.assertEqual("default", auto_merge.resolve_test_plan("ai-workspace").kind)

    def test_the_workspace_config_registers_cutout_lab_from_its_readme_entry(self):
        """cutout-lab 在真实那份配置里解出来的是它 README 那条命令，不再回缺省。

        AW-136 的现场：这张表里没有 cutout-lab，缺省的 `python tools/run_tests.py`
        在 D:/cutout-lab 又不存在，于是第 5 步报 NO_TEST_COMMAND，两张已验收的单
        （CL-006 / CL-008）都合不进去。这条只读真实配置、不跑命令，也不碰
        D:/cutout-lab 的检出——那边经常有别人未提交的改动。
        """
        plan = auto_merge.resolve_test_plan("cutout-lab")
        self.assertEqual("command", plan.kind, "不能落到 default：那会去跑不存在的 tools/run_tests.py")
        self.assertEqual("python -m pytest tests -q", plan.command,
                         "必须与 D:/cutout-lab/README.md 里那条测试入口一字不差")
        self.assertIn("merge-projects.json", plan.origin)
        entry = auto_merge.load_merge_config()["projects"]["cutout-lab"]
        self.assertNotIn("test_glob", entry, "表头说两种写法只能选一种")
        self.assertNotIn("test_argv", entry, "表头说两种写法只能选一种")

    def test_the_other_project_entries_are_left_alone(self):
        """补 cutout-lab 不改别人的条目：鸿蒙那条与缺省行为都原样。"""
        projects = auto_merge.load_merge_config()["projects"]
        self.assertEqual(
            {"test_glob": "tests/*.test.mjs", "test_argv": ["node"]},
            {key: projects["cindy-harmony"][key] for key in ("test_glob", "test_argv")},
        )
        self.assertEqual("default", auto_merge.resolve_test_plan("ai-workspace").kind)

    def test_broken_shapes_are_refused_with_the_file_and_key(self):
        cases = [
            {"projects": {"a": {}}},
            {"projects": {"a": {"test_glob": "tests/*.mjs"}}},
            {"projects": {"a": {"test_command": []}}},
            {"projects": {"a": {"test_command": 42}}},
            {"projects": []},
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                self.write(payload)
                with self.assertRaises(auto_merge.Fail) as caught:
                    auto_merge.resolve_test_plan("a", config_path=self.path)
                self.assertIn("merge-projects.json", caught.exception.reason)
                self.assertEqual("MERGE_CONFIG_INVALID", caught.exception.code)


class ResolvedCommandExecutionTest(unittest.TestCase):
    """从表里解出来的命令要真的被执行，退出码要真的被采纳（AW-136）。

    这条链断在哪都不行：解出来了但没跑（空跑）、跑了但退出码被吞掉（红了也放行），
    两种都比没配更糟。所以断言的是子进程拿到的那条 argv 与被采纳的退出码，
    不是「输出里有没有成功两个字」。
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_the_cutout_lab_command_is_what_gets_executed(self):
        plan = auto_merge.resolve_test_plan("cutout-lab")
        completed = subprocess.CompletedProcess(args=[], returncode=0, stdout="汇总：33 passed\n", stderr="")
        with mock.patch.object(auto_merge.subprocess, "run", return_value=completed) as run:
            ok, summary, _ = auto_merge.run_tests_in(
                self.tmp.name, plan=plan, python=sys.executable, env={}, timeout=60,
            )
        argv = run.call_args[0][0]
        kwargs = run.call_args[1]
        self.assertEqual("python -m pytest tests -q", argv, "执行的必须是表里那条字符串，一个字不许改")
        self.assertTrue(kwargs["shell"], "字符串形式的 test_command 按当前平台默认 shell 跑")
        self.assertEqual(str(Path(self.tmp.name).resolve()), str(Path(kwargs["cwd"]).resolve()),
                         "命令要在项目的检出目录里跑")
        self.assertTrue(ok)
        self.assertEqual("33 passed", summary)

    def test_a_nonzero_exit_code_is_adopted_as_failure(self):
        """反例：配了命令但退出码没被采纳——红了也照样合。"""
        plan = auto_merge.resolve_test_plan("cutout-lab")
        completed = subprocess.CompletedProcess(args=[], returncode=1, stdout="汇总：1 failed\n", stderr="")
        with mock.patch.object(auto_merge.subprocess, "run", return_value=completed):
            ok, summary, output = auto_merge.run_tests_in(
                self.tmp.name, plan=plan, python=sys.executable, env={}, timeout=60,
            )
        self.assertFalse(ok, "退出码 1 必须被当成测试红")
        self.assertEqual("1 failed", summary)
        self.assertIn("1 failed", output)


class NoticeRecorderHintTest(unittest.TestCase):
    """`--record-only` 撞 `NO_NOTICE` 时，提示要指向「补回执」，不是指向自己（AW-064 C4）。

    拒绝逻辑本身一条都不改（还是库里那道 `NO_NOTICE`），改的只是那句话：人在这种
    现场本来就是因为跑了 `--record-only` 才看到它的，再让他去跑一遍等于没说。
    """

    def test_hint_points_at_notice_payload_instead_of_record_only(self):
        center = mock.Mock()
        center.execute.return_value = {
            "ok": False,
            "error": {"code": "NO_NOTICE", "message": "Ticket has no notice record"},
        }
        recorder = auto_merge.center_merge_recorder(center)
        with self.assertRaises(auto_merge.Fail) as caught:
            recorder({
                "project_id": "p-test", "ticket_id": "AW-900",
                "commit": "0" * 40, "target_branch": "master", "tests": "OK",
            })
        fix = caught.exception.fix
        self.assertIn("notice_payload.py", fix, fix)
        self.assertIn("--ticket AW-900", fix, fix)
        self.assertIn("failed", fix, "要说明 failed 也算走过回执")
        self.assertNotIn("再用 --record-only 收口", fix, "不许指回同一个命令")
        self.assertIn("NO_NOTICE", caught.exception.reason, "拒绝逻辑不改")

    def test_other_rejections_keep_the_record_only_hint(self):
        center = mock.Mock()
        center.execute.return_value = {
            "ok": False,
            "error": {"code": "ALREADY_MERGED", "message": "Already merged"},
        }
        recorder = auto_merge.center_merge_recorder(center)
        with self.assertRaises(auto_merge.Fail) as caught:
            recorder({"project_id": "p-test", "ticket_id": "AW-900", "commit": "0" * 40,
                      "target_branch": "master", "tests": "OK"})
        self.assertIn("--record-only", caught.exception.fix)


class GlobParallelTest(unittest.TestCase):
    """AW-182 / PRD-017 R2：`_run_glob` 按文件有界并发，失败归属与输出不交错。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cases = self.root / "cases"
        self.cases.mkdir()

    def write_case(self, name, body):
        path = self.cases / name
        path.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")
        return path

    def plan(self, pattern="cases/*.py", argv=None):
        return auto_merge.TestPlan(
            "p-test", "glob", origin="test", glob=pattern,
            base_argv=tuple(argv or (sys.executable,)),
        )

    def matches(self):
        return sorted(path for path in self.cases.glob("*.py") if path.is_file())

    def run_glob(self, *, workers=None, timeout=10, env=None, plan=None, matches=None):
        plan = plan or self.plan()
        return auto_merge._run_glob(
            self.root,
            plan,
            self.matches() if matches is None else matches,
            env={} if env is None else env,
            timeout=timeout,
            step=auto_merge.STEP_PREVIEW,
            workers=workers,
        )

    def test_run_glob_runs_files_concurrently(self):
        """并发确实发生：4 个文件互相等对方启动，串行或少于 4 worker 都会卡到失败。"""
        barrier = self.root / "barrier"
        barrier.mkdir()
        body = """
            import os, pathlib, time
            barrier = pathlib.Path(os.environ["AW182_BARRIER"])
            (barrier / pathlib.Path(__file__).name).write_text("1", encoding="utf-8")
            deadline = time.time() + 5
            while time.time() < deadline:
                if len(list(barrier.iterdir())) >= 4:
                    print("joined " + pathlib.Path(__file__).name)
                    raise SystemExit(0)
                time.sleep(0.02)
            print("only %d joined" % len(list(barrier.iterdir())))
            raise SystemExit(7)
        """
        for name in ("a.py", "b.py", "c.py", "d.py"):
            self.write_case(name, body)
        started = __import__("time").monotonic()
        ok, summary, output = self.run_glob(env={"AW182_BARRIER": str(barrier)})
        elapsed = __import__("time").monotonic() - started
        self.assertTrue(ok, summary + output)
        self.assertEqual("cases/*.py：4/4 个文件通过", summary)
        self.assertLess(elapsed, 3.0, "4 个文件应在 4 个 worker 下同时跑完")

    def test_run_glob_default_workers_is_fixed_four_and_overridable(self):
        """默认固定 4（不按 CPU 自适应），参数或环境变量可覆盖。"""
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(auto_merge.GLOB_WORKERS_ENV, None)
            self.assertEqual(4, auto_merge.GLOB_WORKERS_DEFAULT)
            self.assertEqual(4, auto_merge._resolve_glob_workers(None, {}, auto_merge.STEP_PREVIEW))
            self.assertEqual(4, auto_merge._resolve_glob_workers(None, None, auto_merge.STEP_PREVIEW))
        self.assertEqual(2, auto_merge._resolve_glob_workers(2, {}, auto_merge.STEP_PREVIEW))
        self.assertEqual(
            3,
            auto_merge._resolve_glob_workers(
                None, {auto_merge.GLOB_WORKERS_ENV: "3"}, auto_merge.STEP_PREVIEW
            ),
        )
        with self.assertRaises(auto_merge.Fail):
            auto_merge._resolve_glob_workers(0, {}, auto_merge.STEP_PREVIEW)
        with self.assertRaises(auto_merge.Fail):
            auto_merge._resolve_glob_workers("not-a-number", {}, auto_merge.STEP_PREVIEW)

    def test_run_glob_worker_override_runs_concurrently(self):
        """参数覆盖为 2 时两个文件确实并发；环境变量覆盖同样生效。"""
        barrier = self.root / "barrier2"
        barrier.mkdir()
        body = """
            import os, pathlib, time
            barrier = pathlib.Path(os.environ["AW182_BARRIER"])
            (barrier / pathlib.Path(__file__).name).write_text("1", encoding="utf-8")
            deadline = time.time() + 5
            while time.time() < deadline:
                if len(list(barrier.iterdir())) >= 2:
                    raise SystemExit(0)
                time.sleep(0.02)
            raise SystemExit(9)
        """
        for name in ("a.py", "b.py"):
            self.write_case(name, body)
        ok, summary, output = self.run_glob(workers=2, env={"AW182_BARRIER": str(barrier)})
        self.assertTrue(ok, summary + output)
        for item in list(barrier.iterdir()):
            item.unlink()
        ok, summary, output = self.run_glob(
            env={"AW182_BARRIER": str(barrier), auto_merge.GLOB_WORKERS_ENV: "2"}
        )
        self.assertTrue(ok, summary + output)

    def test_run_glob_names_failed_files_with_counts(self):
        """任一文件非零整体失败：点名失败文件与退出码，通过/失败数与匹配数一致。"""
        self.write_case("a.py", "print('a-1'); print('a-2')")
        self.write_case("b.py", "print('b-1'); print('b-2'); raise SystemExit(2)")
        self.write_case("c.py", "print('c-1'); print('c-2')")
        self.write_case("d.py", "print('d-1'); print('d-2'); raise SystemExit(3)")
        ok, summary, output = self.run_glob(workers=2)
        self.assertFalse(ok, "失败不能被吞成通过")
        self.assertIn("共 4 个文件", summary)
        self.assertIn("通过 2 个", summary)
        self.assertIn("失败 2 个", summary)
        self.assertIn("cases/b.py（退出码 2）", summary)
        self.assertIn("cases/d.py（退出码 3）", summary)
        self.assertLess(summary.index("cases/b.py"), summary.index("cases/d.py"), "失败名单要按文件排序")
        self.assertNotIn("失败文件：cases/a.py", summary)
        self.assertNotIn("失败文件：cases/c.py", summary)
        for token in ("a-1\na-2", "b-1\nb-2", "c-1\nc-2", "d-1\nd-2"):
            self.assertIn(token, output, "并行后每个文件的输出块要完整且不交错")

    def test_run_glob_output_order_follows_sorted_matches(self):
        """输出按匹配文件排序拼接，即使调用方传入的顺序是反的、并行完成的先后不同。"""
        self.write_case("a.py", "import time; time.sleep(0.15); print('A')")
        self.write_case("b.py", "print('B')")
        self.write_case("c.py", "print('C')")
        ok, summary, output = self.run_glob(matches=list(reversed(self.matches())))
        self.assertTrue(ok, summary + output)
        self.assertEqual("cases/*.py：3/3 个文件通过", summary)
        positions = [output.index(f"--- cases/{name}.py") for name in ("a", "b", "c")]
        self.assertEqual(sorted(positions), positions, "输出块必须按文件排序")
        self.assertLess(output.index("A"), output.index("B"))
        self.assertLess(output.index("B"), output.index("C"))

    def test_run_glob_isolates_each_file_temp_dir(self):
        """每个文件是独立进程且各自一个临时目录，不共用同一个临时目录互相污染。"""
        body = """
            import pathlib, tempfile, time
            me = pathlib.Path(__file__).name
            scratch = pathlib.Path(tempfile.gettempdir())
            (scratch / "shared.txt").write_text(me, encoding="utf-8")
            time.sleep(0.3)
            print("SCRATCH=" + str(scratch))
            print("READ=" + (scratch / "shared.txt").read_text(encoding="utf-8"))
        """
        self.write_case("a.py", body)
        self.write_case("b.py", body)
        ok, summary, output = self.run_glob()
        self.assertTrue(ok, summary + output)
        scratch_paths = [
            line.split("=", 1)[1] for line in output.splitlines() if line.startswith("SCRATCH=")
        ]
        self.assertEqual(2, len(scratch_paths), output)
        self.assertEqual(2, len(set(scratch_paths)), "两个文件不能用同一个临时目录: " + output)
        self.assertIn("READ=a.py", output)
        self.assertIn("READ=b.py", output)

    def test_run_glob_empty_glob_is_still_refused(self):
        """空 glob 仍报 TEST_GLOB_EMPTY，不许当通过。"""
        plan = self.plan(pattern="specs/*.py")
        with self.assertRaises(auto_merge.Fail) as caught:
            auto_merge.run_tests_in(
                self.root, plan=plan, python=sys.executable, env={}, timeout=10,
                step=auto_merge.STEP_PREVIEW,
            )
        self.assertEqual(auto_merge.TEST_GLOB_EMPTY, caught.exception.code)
        self.assertIn("specs/*.py", caught.exception.reason)

    def test_run_glob_timeout_keeps_its_fail_semantics(self):
        """超时仍报「跑 <文件> 超过 <秒> 秒没有返回」，不吞成普通失败或通过。"""
        self.write_case("hang.py", "import time; time.sleep(30)")
        plan = self.plan()
        with self.assertRaises(auto_merge.Fail) as caught:
            auto_merge.run_tests_in(
                self.root, plan=plan, python=sys.executable, env={}, timeout=0.5,
                step=auto_merge.STEP_PREVIEW,
            )
        self.assertIn("cases/hang.py", caught.exception.reason)
        self.assertIn("超过 0.5 秒", caught.exception.reason)
        self.assertIn("没有返回", caught.exception.reason)

    def test_run_glob_missing_command_keeps_its_fail_semantics(self):
        """命令缺失仍报 TEST_COMMAND_MISSING，并点名第一段可执行文件。"""
        self.write_case("a.py", "print('ok')")
        plan = self.plan(argv=("aw182-definitely-missing-command",))
        with self.assertRaises(auto_merge.Fail) as caught:
            auto_merge.run_tests_in(
                self.root, plan=plan, python=sys.executable, env={}, timeout=10,
                step=auto_merge.STEP_PREVIEW,
            )
        self.assertEqual(auto_merge.TEST_COMMAND_MISSING, caught.exception.code)
        self.assertIn("aw182-definitely-missing-command", caught.exception.reason)
        self.assertIn("找不到可执行文件", caught.exception.reason)


class SharedLockScopeTest(RepoFixture):
    """锁的作用域是整个仓库，不是「当前检出的仓库根」（AW-029）。

    AW-027 的锁按检出根算路径：主检出的 `.git` 是目录，工作树的 `.git` 是个文件，
    于是工作树里放一把活锁时，主检出的合并照样能取到自己的锁——两把互不拦，
    当时只靠「合并都从主检出发起」这个习惯在挡。这三条钉的就是这件事。
    """

    WT_BRANCH = "ticket/AW-901"

    def add_worktree(self):
        wt = self.root / "wt"
        self.git("worktree", "add", "-b", self.WT_BRANCH, str(wt), "master")
        self.addCleanup(self.drop_worktree, wt)
        return wt

    def drop_worktree(self, wt):
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(wt)],
            cwd=str(self.repo),
            capture_output=True,
            text=True,
            env={**os.environ, **self.env},
        )

    def now_iso(self):
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def hold_lock(self, where, ticket="AW-026"):
        """在 where 那把锁的位置放一把活锁：pid 是本进程，所以不会被判为残留。"""
        path = auto_merge.lock_path(where)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"pid": os.getpid(), "ticket": ticket, "started_at": self.now_iso()}),
            encoding="utf-8",
        )
        return path

    def run_merge_in(self, where):
        """在指定检出（主检出或工作树）上跑一遍合并流程，只看第 0 步的结论。"""
        chunks = []
        try:
            code = auto_merge.run_merge(
                where,
                self.TICKET,
                branch=self.BRANCH,
                target="master",
                dry_run=True,
                ticket_reader=lambda ticket_id: self.ticket(),
                merge_recorder=self.record,
                out=chunks.append,
                env=self.env,
            )
        except auto_merge.Fail as exc:
            chunks.append(f"合并中止 · {exc.step}\n原因：{exc.reason}\n")
            code = 1
        return code, "".join(chunks)

    def test_main_checkout_and_worktree_share_one_absolute_lock_path(self):
        """C2：主检出与工作树算出的锁路径必须是同一个绝对路径。"""
        wt = self.add_worktree()
        main_lock = auto_merge.lock_path(self.repo)
        wt_lock = auto_merge.lock_path(wt)
        self.assertTrue(main_lock.is_absolute(), main_lock)
        self.assertTrue(wt_lock.is_absolute(), wt_lock)
        self.assertEqual(main_lock, wt_lock, "两边必须是同一把锁，否则互斥是假的")
        self.assertNotEqual(self.repo / ".data" / "auto-merge.lock", main_lock,
                            "锁不该还留在检出根下")

    def test_lock_held_in_worktree_blocks_merge_from_main_checkout(self):
        """C1a：工作树里占着锁 → 主检出起合并被拒。

        主检出停在 master 上、源分支也领先，所以「被拒」只可能是因为锁：
        按检出根算路径时这条会失败，主检出的合并会真的跑下去（并成功）。
        """
        self.branch_work({"feature.txt": "feature\n"})
        wt = self.add_worktree()
        path = self.hold_lock(wt, ticket="AW-026")
        started = json.loads(path.read_text(encoding="utf-8"))["started_at"]
        before = self.head()

        code, out = self.run_merge_in(self.repo)

        self.assertEqual(1, code, out)
        self.assertIn("第 0 步", out, "拒绝必须发生在第 1 步之前")
        self.assertNotIn("第 1 步", out)
        self.assertIn("AW-026", out, "输出要点名占用者正在合哪张单")
        self.assertIn(str(os.getpid()), out, "输出要带占用者 pid")
        self.assertIn(started, out, "输出要带占用者开始时间")
        self.assertIn("已持续", out, "输出要带已持续多久")
        self.assertIn(path.as_posix(), out, "输出要带锁的绝对路径")
        self.assertTrue(path.is_file(), "被拒的一方不许动别人手里的锁")
        self.assertEqual(before, self.head(), "被拒时 master 不许动")
        self.assertIsNone(self.tag_sha(), "被拒时连回退点都不该打")
        self.assertEqual([], self.records)

    def test_lock_held_in_main_checkout_blocks_merge_from_worktree(self):
        """C1b：反方向——主检出占着锁 → 工作树起合并同样被拒。

        工作树停在 ticket/AW-901 上，如果锁没拦住，这里会撞到第 2 步的「不是目标
        分支」；断言停在第 0 步、且没有第 2 步，才说明拦住它的是锁而不是别的检查。
        """
        self.branch_work({"feature.txt": "feature\n"})
        wt = self.add_worktree()
        path = self.hold_lock(self.repo, ticket="AW-027")
        started = json.loads(path.read_text(encoding="utf-8"))["started_at"]

        code, out = self.run_merge_in(wt)

        self.assertEqual(1, code, out)
        self.assertIn("第 0 步", out)
        self.assertNotIn("第 2 步", out, "不该先撞上「检出不在目标分支」那一步")
        self.assertIn("AW-027", out)
        self.assertIn(str(os.getpid()), out)
        self.assertIn(started, out)
        self.assertIn(path.as_posix(), out)
        self.assertTrue(path.is_file(), "被拒的一方不许动别人手里的锁")


class EnvironmentFailureTest(RepoFixture):
    """环境异常时也要说人话：找不到 git、git 超时、公共目录不可写（AW-032）。

    AW-029 的独立验收实测出来：把 git 从 PATH 摘掉跑 --dry-run，第 0 步的
    `git_common_dir` 丢出一个没人接的 FileNotFoundError，打出一整段 traceback；
    更糟的是它原来那句提示会把「找不到 git」误诊成「不是 git 仓库」。

    这里钉两件事：异常要收成本工具那套三行 Fail（中止 · 原因 · 怎么补），
    以及「找不到 git 命令」与「不是 git 仓库」必须是两句不同的话、各有各的补救。
    """

    def three_lines(self, out):
        """三行 Fail 的形状：第一行说停在哪一步，第二行原因，第三行怎么补。"""
        lines = [line for line in out.splitlines() if line.strip()]
        self.assertTrue(lines and lines[0].startswith("合并中止 · "), out)
        self.assertTrue(any(line.startswith("原因：") for line in lines), out)
        self.assertTrue(any(line.startswith("怎么补：") for line in lines), out)
        return lines

    def run_merge_with_env(self, env):
        chunks = []
        try:
            code = auto_merge.run_merge(
                self.repo,
                self.TICKET,
                branch=self.BRANCH,
                target="master",
                dry_run=True,
                ticket_reader=lambda ticket_id: self.ticket(),
                merge_recorder=self.record,
                out=chunks.append,
                env=env,
            )
        except auto_merge.Fail as exc:
            chunks.append(f"合并中止 · {exc.step}\n原因：{exc.reason}\n怎么补：{exc.fix}\n")
            code = 1
        return code, "".join(chunks)

    def test_missing_git_gives_three_lines_not_a_traceback(self):
        """C1：git 不在 PATH 里时，跑 --dry-run 得到三行提示，不是 traceback。

        第 0 步要算锁放在哪里，一碰 git 就是 FileNotFoundError。断言：退出码非零、
        三行形状、说「找不到 git 命令」、没有 traceback；再加一条反向断言——不许
        说「不是 git 仓库」，那是把「没装 git」误诊成「目录选错」。

        改的是本进程的 PATH，不是子进程 env 里的 PATH：Windows 上 CreatProcess 用
        **调用方进程**的 PATH 找可执行文件，子进程环境块里的 PATH 改不掉这一点。
        """
        self.branch_work({"feature.txt": "feature\n"})
        empty_bin = self.root / "empty-bin"
        empty_bin.mkdir()
        before = self.head()

        with mock.patch.dict(os.environ, {"PATH": str(empty_bin)}):
            code, out = self.run_merge_with_env(self.env)

        self.assertEqual(1, code, out)
        self.three_lines(out)
        self.assertIn("找不到 git 命令", out)
        self.assertIn("PATH", out, "补救句要指向 PATH")
        self.assertIn("git --version", out, "补救句要能给出一条可执行的检查命令")
        self.assertNotIn("Traceback", out, "环境异常不许把 traceback 打在人脸上")
        self.assertNotIn("FileNotFoundError", out)
        self.assertNotIn("不是 git 仓库", out, "找不到 git 不等于目录选错，不许误诊")
        self.assertIn("第 0 步", out, "锁都算不出路径，就该停在第 0 步")
        self.assertEqual(before, self.head(), "环境异常时目标分支不许动")
        self.assertIsNone(self.tag_sha())
        self.assertEqual([], self.records)

    def test_not_a_repo_and_missing_git_are_two_different_sentences(self):
        """C2：两种情形可区分，且各有各的补救句。

        这两句话混用的后果不对称：把「没装 git」说成「不是 git 仓库」，人会去翻
        目录（翻不到）；反过来会把目录问题当成安装问题（重装也没用）。
        """
        not_repo = self.root / "plain-dir"
        not_repo.mkdir()
        # 不许 git 往上翻到别的仓库（临时目录可能在某个仓库里面）。
        env = {**self.env, "GIT_CEILING_DIRECTORIES": str(self.root)}
        with self.assertRaises(auto_merge.Fail) as caught:
            auto_merge.git_common_dir(not_repo, env=env)
        missing_dir = caught.exception
        self.assertIn("不是 git 仓库", missing_dir.reason)
        self.assertIn("在仓库根跑", missing_dir.fix)
        self.assertNotIn("找不到 git", missing_dir.reason)

        empty_bin = self.root / "empty-bin"
        empty_bin.mkdir()
        with mock.patch.dict(os.environ, {"PATH": str(empty_bin)}):
            with self.assertRaises(auto_merge.Fail) as caught:
                auto_merge.git_common_dir(not_repo, env=env)
        no_git = caught.exception
        self.assertIn("找不到 git 命令", no_git.reason)
        self.assertIn("PATH", no_git.fix)
        self.assertNotIn("不是 git 仓库", no_git.reason)

        self.assertNotEqual(no_git.reason, missing_dir.reason, "两种情形必须是两种说法")
        self.assertNotEqual(no_git.fix, missing_dir.fix, "补救句也不能共用")

    def test_missing_git_in_any_git_call_becomes_a_fail(self):
        """C1：第 0 步以外的 git 调用同样收口——不是只在算锁路径那一处挡一下。

        摘掉 git 后能跑到后面几步的情况是存在的（比如锁已经在手上），所以 `git()`
        自己也必须把 FileNotFoundError 转成三行 Fail，而不是让它冒到 main 外面。
        """
        boom = FileNotFoundError(2, "The system cannot find the file specified")
        with mock.patch.object(auto_merge.subprocess, "run", side_effect=boom):
            with self.assertRaises(auto_merge.Fail) as caught:
                auto_merge.git(self.repo, "status", "--porcelain", step=auto_merge.STEP_CHECKS)
        self.assertEqual(auto_merge.STEP_CHECKS, caught.exception.step)
        self.assertIn("找不到 git 命令", caught.exception.reason)
        self.assertIn("PATH", caught.exception.fix)

    def test_git_timeout_becomes_a_fail(self):
        """git 卡住不动：转成三行 Fail 并说明怎么查，不是等两个小时。"""
        expired = subprocess.TimeoutExpired(cmd="git status", timeout=600)
        with mock.patch.object(auto_merge.subprocess, "run", side_effect=expired):
            with self.assertRaises(auto_merge.Fail) as caught:
                auto_merge.git(self.repo, "status", step=auto_merge.STEP_CHECKS)
        self.assertIn("600", caught.exception.reason, "原因里要带上是等了多少秒")
        self.assertIn("没有返回", caught.exception.reason)
        self.assertIn("index.lock", caught.exception.fix)

    def test_unwritable_lock_dir_becomes_a_fail_not_a_traceback(self):
        """公共目录不可写：OSError 也要收成三行 Fail，并点名写不进哪条路径。

        注意这条只证明「转换」这一层（用打桩让 os.open 报权限错），没有真的把
        .git 设成只读——那件事本机复现不了，写在 risks 里。
        """
        denied = PermissionError(13, "Permission denied")
        chunks = []
        with mock.patch("auto_merge.os.open", side_effect=denied):
            with self.assertRaises(auto_merge.Fail) as caught:
                auto_merge.acquire_merge_lock(self.repo, self.TICKET, chunks.append, env=self.env)
        self.assertEqual(auto_merge.STEP_LOCK, caught.exception.step)
        self.assertIn("写不进去", caught.exception.reason)
        self.assertIn("auto-merge.lock", caught.exception.reason, "要点名是哪条路径")
        self.assertIn("可写", caught.exception.fix)


class MergeJournalTest(RepoFixture):
    """合并进程记录（`.data/merge-journal/<工单号>.json`）：断了能看出做到第几步。"""

    def test_steps_are_written_then_removed_on_success(self):
        self.branch_work({"feature.txt": "feature\n"})
        seen = []
        real_write = auto_merge.write_journal

        def spy(repo, ticket_id, payload, emit=None):
            seen.append(dict(payload))
            return real_write(repo, ticket_id, payload, emit=emit)

        with mock.patch.object(auto_merge, "write_journal", side_effect=spy):
            code, out = self.run_merge()
        self.assertEqual(0, code, out)
        self.assertEqual(["merged", "tests-passed"], [item["step"] for item in seen], out)
        first = seen[0]
        self.assertEqual(self.head(), first["commit"])
        self.assertEqual("master", first["target_branch"])
        self.assertEqual(self.BRANCH, first["source_branch"])
        self.assertEqual(self.TAG, first["tag"])
        self.assertIn("started_at", first)
        self.assertFalse(
            auto_merge.journal_path(self.repo, self.TICKET).exists(),
            "写记录成功后进程记录必须删掉",
        )

    def test_clear_journal_marks_rolled_back_before_deleting(self):
        auto_merge.write_journal(self.repo, self.TICKET, {"step": "merged", "commit": "x"})
        path = auto_merge.journal_path(self.repo, self.TICKET)
        self.assertTrue(path.is_file())
        seen = []
        real_write = auto_merge.write_journal

        def spy(repo, ticket_id, payload, emit=None):
            seen.append(dict(payload))
            return real_write(repo, ticket_id, payload, emit=emit)

        with mock.patch.object(auto_merge, "write_journal", side_effect=spy):
            auto_merge.clear_journal(self.repo, self.TICKET, mark="rolled-back")
        self.assertFalse(path.exists(), "回滚后进程记录也要删掉")
        self.assertEqual("rolled-back", seen[-1]["step"])

    def test_failing_preview_never_writes_journal(self):
        """预演就红时根本没合，也就没有进程记录——它不是「合并失败」记录。"""
        self.branch_work({"tests/test_bad.py": FAILING})
        code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertFalse(auto_merge.journal_path(self.repo, self.TICKET).exists())


class MergeLockTest(RepoFixture):
    """合并互斥：同一时刻只允许一次合并（AW-027）。

    这三条都跑真实的 run_merge：锁是流程的一部分，抽出来测「函数返回什么」
    证明不了「第二个进程会被拦住」，也证明不了失败路径上锁真被释放。
    """

    # 进程表里一定不存在的 pid：Windows 上 OpenProcess 报参数无效，
    # POSIX 上 os.kill 抛 OverflowError（超出 pid_t 范围）。用临时进程的真实
    # pid 反而不稳——它可能立刻被系统复用，测试就会偶发变绿或变红。
    DEAD_PID = 4_000_000_000

    def lock_path(self):
        # 锁在 git 公共目录里，不在检出根——按检出根算会让工作树与主检出各持一把。
        return auto_merge.lock_path(self.repo)

    def write_lock(self, *, pid, ticket, started_at):
        path = self.lock_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"pid": pid, "ticket": ticket, "started_at": started_at}),
            encoding="utf-8",
        )
        return path

    def now_iso(self, *, minutes_ago=0):
        stamp = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
        return stamp.strftime("%Y-%m-%dT%H:%M:%SZ")

    def test_second_concurrent_merge_is_refused_and_names_the_occupant(self):
        """C1：已有一次合并在跑时，第二次必须被拒，且输出能直接看出占用者。

        断言的是四样东西：非零退出、工单号、pid、开始时间与已持续多久。
        还要断言它**不是**撞在第 1、2 步上——那说明锁根本没拦住，只是恰好被
        别的检查挡下了，看起来一样但下次就不一定。
        """
        self.branch_work({"feature.txt": "feature\n"})
        started = self.now_iso(minutes_ago=3)
        self.write_lock(pid=os.getpid(), ticket="AW-026", started_at=started)
        before = self.head()

        code, out = self.run_merge(dry_run=True)

        self.assertEqual(1, code, out)
        self.assertIn("第 0 步", out, "拒绝必须发生在第 1 步之前")
        self.assertNotIn("第 1 步", out, "不该先撞上读工单那一步")
        self.assertIn("AW-026", out, "输出要点名占用者正在合哪张单")
        self.assertIn(str(os.getpid()), out, "输出要带占用者 pid")
        self.assertIn(started, out, "输出要带占用者开始时间")
        self.assertIn("已持续", out, "输出要带已持续多久")
        self.assertEqual(before, self.head(), "被拒时 master 不许动")
        self.assertIsNone(self.tag_sha(), "被拒时连回退点都不该打")
        self.assertEqual([], self.records)

    def test_stale_lock_is_taken_over_and_reported(self):
        """C2：锁的持有者已经不在了，下一次合并要接管它并说明接的是哪把锁。

        残留锁是自己造成的麻烦：进程被强杀时 finally 跑不到，锁就留在那里。
        不接管就等于「一次崩溃让合并永久停摆」，这与「锁不永久残留」相矛盾。
        """
        self.branch_work({"feature.txt": "feature\n"})
        old_started = "2026-11-16T01:02:03Z"
        path = self.write_lock(pid=self.DEAD_PID, ticket="AW-026", started_at=old_started)
        before = self.head()

        code, out = self.run_merge(dry_run=True)

        self.assertEqual(0, code, out)
        self.assertIn("接管", out, "输出要写明接管了残留锁")
        self.assertIn("AW-026", out, "要说明接的是哪张单留下的锁")
        self.assertIn(str(self.DEAD_PID), out, "要说明那把锁的 pid")
        self.assertIn(old_started, out, "要说明那把锁的开始时间")
        self.assertEqual(before, self.head())
        self.assertFalse(path.exists(), "接管之后旧锁文件必须换成本进程的新锁，再被释放")

    def test_lock_is_released_when_merge_fails(self):
        """C2 的另一半：异常路径也要释放，否则一次红灯就永久占住合并。"""
        self.branch_work({"tests/test_bad.py": FAILING})

        code, out = self.run_merge()

        self.assertEqual(1, code, out)
        self.assertIn("取到锁", out, "先确认这次确实取过锁，否则「没残留」是空的")
        self.assertFalse(self.lock_path().exists(), "失败时也要释放互斥锁")


class UntrackedOverwriteTest(RepoFixture):
    """C2：分支要新增的路径与工作区未跟踪文件撞名时，**在合并之前**就停下。

    AW-049 实况：那份未跟踪文件与分支上的新文件逐字节相同，git merge 仍拒绝。
    所以这里也拿相同内容造场景——靠比内容放过是错的。
    """

    NAME = "PRD/PRD-008-批量迁移技能内容.md"

    def make_collision(self, untracked_name=None):
        self.branch_work({self.NAME: "同样的内容\n"})
        self.write(untracked_name or self.NAME, "同样的内容\n")

    def test_identical_untracked_file_stops_before_merge(self):
        self.make_collision()
        before = self.head()
        code, out = self.run_merge()
        self.assertEqual(1, code, out)
        # 停在预检，不是停在真合并
        self.assertIn(auto_merge.STEP_UNTRACKED, out)
        self.assertNotIn("第 6 步", out)
        # 指名那个文件（而不是一句原始 git 报错）
        self.assertIn(self.NAME, out)
        # 补救得能照做，且不许把人推向系统 Temp
        self.assertIn(".data/", out)
        self.assertIn("evidence", out)
        self.assertIn("Temp", out)
        self.assertIn("只看只报", out)
        # 仓库一指头没动：master 不动、回退点没打、没写记录、没留临时 worktree
        self.assertEqual(before, self.head())
        self.assertIsNone(self.tag_sha())
        self.assertEqual([], self.records)
        self.assertEqual(1, self.worktree_count())
        # 只看只报：用户的文件原地不动，内容也不变
        kept = self.repo / self.NAME
        self.assertTrue(kept.is_file(), "不允许删或搬用户的未跟踪文件")
        self.assertEqual("同样的内容\n", kept.read_text(encoding="utf-8"))

    def test_case_variant_untracked_file_also_stops(self):
        """Windows 上不分大小写：`prd-008.md` 也是同一个路径。"""
        self.make_collision("PRD/prd-008-批量迁移技能内容.md")
        before = self.head()
        code, out = self.run_merge()
        self.assertEqual(1, code, out)
        self.assertIn(auto_merge.STEP_UNTRACKED, out)
        self.assertIn("prd-008", out.lower())
        self.assertEqual(before, self.head())
        self.assertIsNone(self.tag_sha())

    def test_directory_neighbours_do_not_collide(self):
        """同一个目录里的别的未跟踪文件不算撞名：合并照常成功，两边文件都在。"""
        self.branch_work({"PRD/a.md": "branch\n"})
        self.write("PRD/b.md", "local only\n")
        before = self.head()
        code, out = self.run_merge()
        self.assertEqual(0, code, out)
        after = self.head()
        self.assertNotEqual(before, after)
        merged = self.git("ls-tree", "-r", "--name-only", after).stdout.split()
        self.assertIn("PRD/a.md", merged)
        self.assertNotIn("PRD/b.md", merged)
        self.assertTrue((self.repo / "PRD/b.md").is_file(), "未跟踪文件不该被删")


class NoRepoChangeColumnTest(RepoFixture):
    """C1/C2：没有可合的树的单单独一栏，依据写在同一行（AW-147，判据 AW-148 换过）。

    判据是两条不属于 master 的事实：提交的 `head_sha` 与 `base_sha` 相同（这次尝试没
    造出提交），且 `ticket/<单号>` 分支不存在。在库上加一个标记是做不到这件事的：
    连库本身都分不出「分支丢了」与「从来就没有分支」。
    """

    PROJECT = "p-test"

    def center(self, head_sha, base_sha=None):
        return FakeCenter({
            "list_unmerged": {"ok": True, "result": {"items": [
                {"id": self.TICKET, "project_id": self.PROJECT, "title": "只改本机配置"},
            ], "count": 1}},
            "get_ticket": {"ok": True, "result": {"submissions": [
                {"head_sha": head_sha,
                 "base_sha": head_sha if base_sha is None else base_sha},
            ]}},
        })

    def show(self, head_sha, base_sha=None, roots=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        chunks = []
        auto_merge.list_unmerged_rows(
            self.center(head_sha, base_sha), chunks.append,
            exemptions_path=Path(tmp.name) / "absent.json",
            roots=roots if roots is not None else {self.PROJECT: self.repo},
        )
        return "".join(chunks)

    def test_same_head_and_base_with_no_branch_gets_its_own_column(self):
        """head_sha == base_sha 且分支不存在 → 进「仓库无改动」，依据在同一行。"""
        base = self.head("master")
        text = self.show(base)
        self.assertIn("真待合并（0 张）", text)
        self.assertIn("仓库无改动（1 张）", text)
        basis_line = next(line for line in text.splitlines() if self.TICKET in line)
        # 两条依据都要在同一行里能读到：两个 sha 相同 + 分支不存在。
        self.assertIn(base[:8], basis_line)
        self.assertIn("相同", basis_line)
        self.assertIn("base_sha", basis_line)
        self.assertIn(self.BRANCH, basis_line)
        self.assertIn("没有", basis_line)
        # 归了新的那一栏，就不该再出现在真待合并那一段里。
        real_part = text.split("仓库无改动", 1)[0].split("真待合并", 1)[1]
        self.assertNotIn(self.TICKET, real_part)

    def test_master_moving_forward_does_not_regress_to_real_pending(self):
        """C2①：head_sha == base_sha、无分支，之后 master 又往前走了几张单 → 仍是该栏。

        这是 AW-146 的退化路径：当时判据拿 `head_sha` 与 master 的 head 比，AW-147 一合
        进 master（head 变 5aa136d）它就退回「真待合并」，`next_action` 又开始派那个永远
        走不通的动作。
        """
        base = self.head("master")
        # 三张「后来合进来的单」：每个都让 master 往前走一个提交。
        for name in ("one.txt", "two.txt", "three.txt"):
            self.write(name, name + "\n")
            self.commit(f"later merge {name}")
        self.assertNotEqual(self.head("master"), base, "夹具前提：master 已经往前走了")
        text = self.show(base)
        self.assertIn("真待合并（0 张）", text)
        self.assertIn("仓库无改动（1 张）", text)
        self.assertIn("相同", next(line for line in text.splitlines() if self.TICKET in line))

    def test_different_base_with_branch_deleted_stays_real_pending(self):
        """C2②：head_sha ≠ base_sha（真造过提交）、分支被删 → 不得归「仓库无改动」。

        放宽成「只要没有分支就算仓库无改动」，一张真的提交过、只是分支被误删的单就会
        被藏进那一栏，真失败从此看不见。
        """
        text = self.show("a" * 40, base_sha=self.head("master"))
        self.assertIn("真待合并（1 张）", text)
        self.assertIn("仓库无改动（0 张）", text)

    def test_missing_base_sha_stays_real_pending(self):
        """没有 base_sha（schema 10 之前的老提交）→ 说不清有没有造过提交，归真待合并。"""
        text = self.show(self.head("master"), base_sha="")
        self.assertIn("真待合并（1 张）", text)
        self.assertIn("仓库无改动（0 张）", text)

    def test_different_head_stays_real_pending(self):
        """提交的树与分叉点不同 → 真待合并（库里还有一棵没合进去的树）。"""
        text = self.show("a" * 40, base_sha="b" * 40)
        self.assertIn("真待合并（1 张）", text)
        self.assertIn("仓库无改动（0 张）", text)

    def test_existing_branch_stays_real_pending(self):
        """分支还在（且领先）→ 真待合并：这不是「本来就不在仓库里」，是「还没合」。"""
        self.branch_work({"feature.txt": "branch work\n"})
        text = self.show(self.branch_tip())
        self.assertIn("真待合并（1 张）", text)
        self.assertIn("仓库无改动（0 张）", text)

    def test_unknown_repo_root_stays_real_pending(self):
        """项目根拿不到 → 判不出来就不判：宁可多列一行，不把单藏起来。"""
        text = self.show(self.head("master"), roots={self.PROJECT: str(self.root / "not-a-repo")})
        self.assertIn("真待合并（1 张）", text)
        self.assertIn("仓库无改动（0 张）", text)

    def test_non_git_project_without_a_tree_is_not_real_pending(self):
        """AW-151：项目根是真实非 git 目录、两棵树都是 NULL → 归「仓库无改动」。

        与「拿不到根」不是一回事：后者是 unknown，仍归真待合并；这里是 git 当面
        确认「not a git repository」，且提交按协议没有树，那里从来没有可合的东西。
        """
        plain = self.root / "plain"
        plain.mkdir()
        text = self.show(None, roots={self.PROJECT: str(plain)})
        self.assertIn("真待合并（0 张）", text)
        self.assertIn("仓库无改动（1 张）", text)
        line = next(line for line in text.splitlines() if self.TICKET in line)
        self.assertIn("不是 git 仓库", line)
        self.assertIn("NULL", line)
        self.assertIn(str(plain), line)

    def test_non_git_project_with_a_sha_stays_real_pending(self):
        """非 git 项目却带着 sha（编的占位值）→ 仍归真待合并，不把它藏进「仓库无改动」。"""
        plain = self.root / "plain"
        plain.mkdir()
        text = self.show(self.head("master"), roots={self.PROJECT: str(plain)})
        self.assertIn("真待合并（1 张）", text)
        self.assertIn("仓库无改动（0 张）", text)

    def test_git_repo_without_head_stays_real_pending(self):
        """同样是 NULL 的 head_sha，但项目根是 git 仓库 → 不能借「非 git」藏单。"""
        text = self.show(None)
        self.assertIn("真待合并（1 张）", text)
        self.assertIn("仓库无改动（0 张）", text)

    def test_merge_tool_names_the_column_instead_of_the_branch_convention(self):
        """对这类单跑 `--ticket` 也不能只说「分支不存在」：要说清它根本没有可合的树。"""
        self.assertFalse(self.branch_tip(), "夹具前提：ticket 分支一开始不存在")
        self.reviewed_head = self.head("master")
        self.reviewed_base = self.head("master")
        code, text = self.run_merge()
        self.assertEqual(code, 1)
        self.assertIn("没有可合的树", text)
        self.assertIn("仓库无改动", text)
        self.assertIn("archived", text)
        self.assertNotIn("先用 --branch 指定真实分支", text)


if __name__ == "__main__":
    unittest.main()

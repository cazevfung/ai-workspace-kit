"""`behind` 的并行取数：并发只改取数时机，不改取值、顺序与 `?` 语义（PRD-016 R1 / R4 / R5）。

这一列的成本是「进程启动次数 × 每次启动的固定开销」，不是「算得慢」（PRD-016 §1 实测：
`git rev-parse HEAD` 24 ms、`git rev-list --count` 27 ms）。所以提速只有两条路：让这些进程
同时跑，或少起几个；选的是前者，代价是必须当场钉住三件事，否则「快了」会把语义换掉：

1. **结果按入参原序回填**——线程池的完成顺序不是 page 的顺序，错位后每张单的 `behind`
   都会落到别人头上，而列表看起来一样整齐。
2. **同一批里同一个 `(root, head_sha)` 只跑一次**——去重是护栏，不是提速来源（本库命中 0 次），
   但删掉它就会在「两单共用一棵 head」时把同一件事问两遍。
3. **单条失败只让该条变 `?`**——「失败被吞成 0」与「一条失败把整页掀掉」是同一个病灶的
   两面：前者让 `?` 变成假话，后者让整页读不出来（PRD-016 R4）。

用例把 `task_center.core.subprocess.run` 换成受控桩：不起真 git、也不依赖本机仓库状态，
所以「完成顺序被打乱」这件事可以确定性复现（真 git 下 8 个线程谁先回来是偶然的）。
"""
import subprocess
import threading
import unittest
from unittest import mock

from task_center import core


class Recorder:
    """假的 `subprocess.run`：按命令记一笔，并按 head 的前缀决定耗时与成败。"""

    def __init__(self, delays=None, failures=(), answers=None):
        self.delays = delays or {}
        self.failures = set(failures)
        self.answers = answers or {}
        self.commands = []
        self.lock = threading.Lock()

    def __call__(self, command, **kwargs):
        with self.lock:
            self.commands.append(list(command))
        head = next((part.split("..")[0] for part in command if ".." in str(part)), "")
        # 让耗时与入参顺序相反：先提交的任务后完成。串行实现无所谓，并行实现回填错位就会露馅。
        waited = self.delays.get(head, 0)
        if waited:
            threading.Event().wait(waited)
        if head in self.failures:
            return subprocess.CompletedProcess(command, 1, stdout="", stderr="fatal: bad object")
        raw = self.answers.get(head, "1")
        return subprocess.CompletedProcess(command, 0, stdout=f"{raw}\n", stderr="")

    def heads(self):
        return [part.split("..")[0] for command in self.commands for part in command if ".." in str(part)]


SHA_A = "a" * 40
SHA_B = "b" * 40
SHA_C = "c" * 40
SHA_D = "d" * 40


class BehindCountsTest(unittest.TestCase):
    """`behind_counts()` 的契约：原序、去重、失败隔离。"""

    def setUp(self):
        self.root = "D:/临时/repo"
        self.recorder = Recorder(
            delays={SHA_A: 0.06, SHA_B: 0.04, SHA_C: 0.02},
            answers={SHA_A: "3", SHA_B: "7", SHA_C: "0", SHA_D: "5"})

    def run_counts(self, pairs):
        with mock.patch.object(core.subprocess, "run", self.recorder):
            return core.behind_counts(pairs)

    def test_results_come_back_in_input_order(self):
        """完成顺序与入参顺序相反时，回填的仍是入参顺序（每张单拿自己的数）。"""
        pairs = [(self.root, SHA_A), (self.root, SHA_B), (self.root, SHA_C)]
        self.assertEqual([3, 7, 0], self.run_counts(pairs))

    def test_same_head_in_one_batch_runs_git_once(self):
        """同一个 `(root, head_sha)` 只起一个进程，两单拿到同一个数。"""
        pairs = [(self.root, SHA_A), (self.root, SHA_B), (self.root, SHA_A)]
        self.assertEqual([3, 7, 3], self.run_counts(pairs))
        self.assertEqual(2, len(self.recorder.commands), "两条不同的 head 只该起两个进程")
        self.assertEqual(1, self.recorder.heads().count(SHA_A))

    def test_same_head_under_different_roots_runs_twice(self):
        """去重按 `(root, head_sha)` 一对判：换一个项目根就得重算。"""
        pairs = [(self.root, SHA_A), ("D:/另一个/repo", SHA_A)]
        self.assertEqual([3, 3], self.run_counts(pairs))
        self.assertEqual(2, len(self.recorder.commands))

    def test_missing_head_stays_a_question_mark_without_calling_git(self):
        """没有 `head_sha` 的老提交不跑 git，仍是 `?` 而不是 0。"""
        self.assertEqual(["?", 3], self.run_counts([(self.root, None), (self.root, SHA_A)]))
        self.assertEqual([SHA_A], self.recorder.heads())

    def test_one_failure_only_takes_its_own_row_down(self):
        """单条 git 失败只让该条变 `?`，同批其余照常返回，函数自己不抛。"""
        recorder = Recorder(failures={SHA_B}, answers={SHA_A: "3", SHA_C: "0"})
        with mock.patch.object(core.subprocess, "run", recorder):
            values = core.behind_counts([(self.root, SHA_A), (self.root, SHA_B), (self.root, SHA_C)])
        self.assertEqual([3, "?", 0], values)

    def test_garbage_output_is_a_question_mark_not_zero(self):
        """rc=0 但输出不是一个数字（空串 / 非数字）同样算「算不出来」= `?`。"""
        recorder = Recorder(answers={SHA_A: "", SHA_B: "fatal: not a number"})
        with mock.patch.object(core.subprocess, "run", recorder):
            self.assertEqual(["?", "?"],
                             core.behind_counts([(self.root, SHA_A), (self.root, SHA_B)]))

    def test_single_worker_matches_parallel_result(self):
        """并发度退化成 1 时结果一模一样：并发只是取数时机，不是另一种算法。"""
        pairs = [(self.root, SHA_A), (self.root, SHA_B), (self.root, SHA_A)]
        parallel = self.run_counts(pairs)
        self.recorder.commands.clear()
        with mock.patch.object(core.subprocess, "run", self.recorder):
            self.assertEqual(parallel, core.behind_counts(pairs, jobs=1))

    def test_worker_count_defaults_to_eight_and_takes_a_positive_override(self):
        """默认 8（与 `probe.DEFAULT_JOBS` 同源），环境变量只收正整数。"""
        self.assertEqual(8, core.BEHIND_JOBS)
        with mock.patch.dict(core.os.environ, {}, clear=False):
            core.os.environ.pop(core.BEHIND_JOBS_ENV, None)
            self.assertEqual(8, core.behind_workers())
            core.os.environ[core.BEHIND_JOBS_ENV] = "3"
            self.assertEqual(3, core.behind_workers())
            for bad in ("", "0", "-2", "many"):
                core.os.environ[core.BEHIND_JOBS_ENV] = bad
                self.assertEqual(8, core.behind_workers(), f"{bad!r} 不该被当成并发度")


class ListTicketsBehindShapeTest(unittest.TestCase):
    """`list_tickets` 的 `behind` 键位置与表头不许因为并行而挪动（PRD-016 R3 / AC05）。"""

    def test_list_columns_are_unchanged(self):
        self.assertEqual(("id", "project_id", "title", "state", "revision", "criteria_v",
                          "behind", "created_at"), core.LIST_COLUMNS)
        self.assertEqual(("claimable", "blocked_by", "criteria_n"), core.PLANNED_COLUMNS)


if __name__ == "__main__":
    unittest.main()

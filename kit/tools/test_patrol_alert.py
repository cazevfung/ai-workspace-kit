#!/usr/bin/env python
"""`tools/patrol_alert.py` 的用例（PRD-001 v0.27 §24 / AC39，AW-241）。

覆盖告警去重与冷却的完整契约：

- 首次 key -> notify；record 后同一 key 同一 fingerprint 冷却内 -> silence 且带
  next_allowed_at；fingerprint 变化、冷却到期、不同 key -> notify；
- `check` 只读（不建文件、不改台账）；`record` 原子写入（不留临时文件、旧文件可读）；
- `--cooldown-hours` 可覆盖且默认值只有一处常量；`--now` 可用于确定性回放；
- 参数错误退出 1、stdout 为空、stderr 点名；状态文件损坏或读不出时退出 2 并点名路径
  与错误，不静默当首次、不覆盖损坏文件；不碰中心库。

跑法：

    python tools/test_patrol_alert.py     # 单独跑
    python tools/run_tests.py             # 随主线套件跑
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import patrol_alert


def run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = patrol_alert.main(argv)
    return code, out.getvalue(), err.getvalue()


class PatrolAlertTest(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.state = self.root / "patrol-alerts.json"
        self.key = "ticket:CH-242"
        self.fp = "rework|dispatch_execute|5KPBB 锁屏"

    def check(self, *extra, key=None, fingerprint=None, now="2026-12-22T00:00:00+08:00"):
        argv = [
            "check", "--key", key or self.key,
            "--fingerprint", fingerprint or self.fp,
            "--state-file", str(self.state), "--now", now, "--json",
        ]
        return run_main(argv + list(extra))

    def record(self, *extra, key=None, fingerprint=None, now="2026-12-22T00:00:00+08:00"):
        argv = [
            "record", "--key", key or self.key,
            "--fingerprint", fingerprint or self.fp,
            "--state-file", str(self.state), "--now", now, "--json",
        ]
        return run_main(argv + list(extra))

    def test_first_seen_is_notify_and_check_does_not_write(self):
        code, out, _ = self.check()
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["decision"], "notify")
        self.assertEqual(payload["reason"], "first_seen")
        self.assertTrue(payload["next_allowed_at"])
        self.assertFalse(self.state.exists())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_record_then_same_fingerprint_silenced_with_next_allowed_at(self):
        code, out, _ = self.record(now="2026-12-22T00:00:00+08:00")
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["recorded"])
        self.assertTrue(self.state.is_file())

        code, out, _ = self.check(now="2026-12-22T03:00:00+08:00")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["decision"], "silence")
        self.assertEqual(payload["reason"], "cooldown_active")
        self.assertEqual(payload["next_allowed_at"], "2026-12-21T22:00:00+00:00")

    def test_fingerprint_change_notifies_even_inside_cooldown(self):
        self.assertEqual(self.record()[0], 0)
        code, out, _ = self.check(
            now="2026-12-22T01:00:00+08:00",
            fingerprint="blocked|dispatch_execute|设备离线且等待人工",
        )
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["decision"], "notify")
        self.assertEqual(payload["reason"], "fingerprint_changed")

    def test_cooldown_expiry_notifies(self):
        self.assertEqual(self.record(now="2026-12-22T00:00:00+08:00")[0], 0)
        code, out, _ = self.check(now="2026-12-22T06:00:00+08:00")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["decision"], "notify")
        self.assertEqual(payload["reason"], "cooldown_expired")

    def test_different_key_is_independent(self):
        self.assertEqual(self.record()[0], 0)
        code, out, _ = self.check(key="ticket:CH-243", now="2026-12-22T01:00:00+08:00")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["decision"], "notify")
        self.assertEqual(payload["reason"], "first_seen")
        # 原 key 仍然 silence
        code, out, _ = self.check(now="2026-12-22T01:00:00+08:00")
        self.assertEqual(json.loads(out)["decision"], "silence")

    def test_cooldown_override_controls_silence(self):
        self.assertEqual(self.record()[0], 0)
        code, out, _ = self.check("--cooldown-hours", "2", now="2026-12-22T03:00:00+08:00")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["decision"], "notify")
        # 默认 6 小时常量只在一处：2 小时覆盖不影响默认常量
        self.assertEqual(patrol_alert.DEFAULT_COOLDOWN_HOURS, 6.0)

    def test_check_does_not_overwrite_existing_state_and_record_is_atomic(self):
        self.assertEqual(self.record()[0], 0)
        before = self.state.read_text(encoding="utf-8")
        self.assertEqual(self.check(now="2026-12-22T01:00:00+08:00")[0], 0)
        self.assertEqual(self.state.read_text(encoding="utf-8"), before)
        # record 后目录里只留状态文件，不留临时文件
        self.assertEqual([p.name for p in self.root.iterdir()], ["patrol-alerts.json"])

    def test_corrupt_state_exits_2_names_path_and_is_not_overwritten(self):
        broken = "{not json"
        self.state.write_text(broken, encoding="utf-8")
        code, out, err = self.check()
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn(str(self.state), err)
        self.assertIn("STATE_ERROR", err)
        self.assertEqual(self.state.read_text(encoding="utf-8"), broken)

        code, out, err = self.record()
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn(str(self.state), err)
        self.assertEqual(self.state.read_text(encoding="utf-8"), broken)

    def test_wrong_shape_state_exits_2(self):
        self.state.write_text(json.dumps({"alerts": "oops"}), encoding="utf-8")
        code, out, err = self.check()
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn(str(self.state), err)

    def test_argument_errors_exit_1_with_name(self):
        code, out, err = run_main(["check", "--key", self.key, "--state-file", str(self.state)])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("fingerprint", err)

        code, out, err = run_main(["check", "--key", " ", "--fingerprint", self.fp,
                                   "--state-file", str(self.state)])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("--key", err)

        code, out, err = self.check("--cooldown-hours", "0")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("--cooldown-hours", err)

        code, out, err = self.check(now="not-a-date")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("--now", err)

    def test_human_output_and_state_json(self):
        code, out, _ = self.record()
        self.assertEqual(code, 0)
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(state["alerts"][self.key]["fingerprint"], self.fp)
        self.assertEqual(state["alerts"][self.key]["last_notified_at"],
                         "2026-12-21T16:00:00+00:00")

        code, out, _ = run_main([
            "check", "--key", self.key, "--fingerprint", self.fp,
            "--state-file", str(self.state), "--now", "2026-12-22T01:00:00+08:00",
        ])
        self.assertEqual(code, 0)
        self.assertIn("decision: silence", out)
        self.assertIn("下一次允许提醒", out)


if __name__ == "__main__":
    unittest.main()

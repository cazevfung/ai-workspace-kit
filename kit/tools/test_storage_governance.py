"""`tools/storage_governance.py` 的 R7 判据：默认只清点、归档可逆、账本有来源去向、无永久删除。"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import storage_governance as store  # noqa: E402


def run_cli(argv):
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = store.main(argv)
    return code, out.getvalue(), err.getvalue()


class StorageGovernanceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.untracked = self.root / ".data" / "untracked"
        self.sessions = self.root / "sessions"
        self.archive = self.root / ".data" / store.ARCHIVE_DIRNAME
        self.ledger = self.root / ".data" / store.LEDGER_FILENAME
        self.untracked.mkdir(parents=True)
        self.sessions.mkdir(parents=True)
        self.files = {
            self.untracked / "AW-001" / "output.txt": b"untracked-output",
            self.sessions / "session-abc.jsonl": b'{"id":1,"text":"hello"}\n',
        }
        for path, data in self.files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        # 这些文件不在清点/归档范围里，必须原样保留。
        self.protected = {
            self.root / ".data" / "task-center.sqlite3": b"db-bytes",
            self.root / ".git" / "HEAD": b"ref: refs/heads/master\n",
        }
        for path, data in self.protected.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def common(self):
        return [
            "--root", str(self.root),
            "--sessions-dir", str(self.sessions),
            "--untracked-dir", str(self.untracked),
            "--archive-dir", str(self.archive),
            "--ledger", str(self.ledger),
        ]

    def snapshot(self):
        return {
            str(p.relative_to(self.root)): p.read_bytes()
            for p in self.root.rglob("*") if p.is_file()
        }

    def ledger_rows(self):
        if not self.ledger.is_file():
            return []
        return [json.loads(line) for line in
                self.ledger.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_default_and_dry_run_only_inventory_without_touching_files(self):
        before = self.snapshot()
        code, out, _ = run_cli(self.common())
        self.assertEqual(0, code)
        self.assertEqual(before, self.snapshot())
        self.assertFalse(self.archive.exists())
        self.assertFalse(self.ledger.exists())
        self.assertIn("output.txt", out)
        self.assertIn("session-abc.jsonl", out)
        self.assertNotIn("task-center.sqlite3", out)

        code, out2, _ = run_cli(self.common() + ["--dry-run"])
        self.assertEqual(0, code)
        self.assertEqual(before, self.snapshot())
        self.assertIn("合计：2 个文件", out2)

    def test_manifest_then_archive_then_restore_roundtrip(self):
        code, out, _ = run_cli(self.common() + ["--manifest"])
        self.assertEqual(0, code)
        manifest_path = next((self.archive / store.MANIFEST_DIRNAME).glob("manifest-*.json"))
        # 写清单阶段不移动任何文件。
        for path, data in self.files.items():
            self.assertTrue(path.is_file())
            self.assertEqual(data, path.read_bytes())
        self.assertFalse(self.ledger.exists())

        # 先清点→清单→归档：按已有清单归档。
        code, _, _ = run_cli(self.common() + ["--archive", "--manifest", str(manifest_path)])
        self.assertEqual(0, code)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertFalse(manifest["permanent_delete"])
        self.assertEqual(2, len(manifest["entries"]))
        rows = self.ledger_rows()
        self.assertEqual(2, len(rows))
        for path, data in self.files.items():
            self.assertFalse(path.exists())
        for row in rows:
            self.assertEqual("archive", row["action"])
            self.assertEqual(str(Path(row["source"])), row["source"])
            self.assertTrue(Path(row["destination"]).is_file())
            self.assertIn("manifest", row)
            self.assertIn("sha256", row)
        # 两个被挪动的文件都能按清单找到去向。
        destinations = {Path(r["source"]).name: Path(r["destination"]) for r in rows}
        self.assertTrue(destinations["output.txt"].is_file())
        self.assertTrue(destinations["session-abc.jsonl"].is_file())

        # 按清单逐项找回。
        code, out, _ = run_cli(self.common() + ["--restore", str(manifest_path)])
        self.assertEqual(0, code)
        self.assertIn("合计找回 2 个文件", out)
        for path, data in self.files.items():
            self.assertTrue(path.is_file())
            self.assertEqual(data, path.read_bytes())
        for destination in destinations.values():
            self.assertFalse(destination.exists())
        # 工单库与仓库历史一个字节没动。
        for path, data in self.protected.items():
            self.assertEqual(data, path.read_bytes())
        # 账本同时记了 archive 与 restore 的来源、去向。
        actions = [row["action"] for row in self.ledger_rows()]
        self.assertEqual(["archive", "archive", "restore", "restore"], actions)

    def test_compress_is_reversible_and_verified(self):
        code, _, _ = run_cli(self.common() + ["--archive", "--compress"])
        self.assertEqual(0, code)
        manifest_path = next((self.archive / store.MANIFEST_DIRNAME).glob("manifest-*.json"))
        rows = self.ledger_rows()
        self.assertEqual(2, len(rows))
        for row in rows:
            self.assertEqual("compress", row["action"])
            destination = Path(row["destination"])
            self.assertTrue(destination.name.endswith(".gz"))
            self.assertTrue(destination.is_file())
        for path in self.files:
            self.assertFalse(path.exists())

        code, out, _ = run_cli(self.common() + ["--restore", str(manifest_path)])
        self.assertEqual(0, code)
        self.assertIn("合计找回 2 个文件", out)
        for path, data in self.files.items():
            self.assertTrue(path.is_file())
            self.assertEqual(data, path.read_bytes())
        self.assertEqual(0, sum(1 for _ in (self.archive / "files").rglob("*.gz")))

    def test_restore_refuses_to_overwrite_different_content(self):
        code, _, _ = run_cli(self.common() + ["--archive"])
        self.assertEqual(0, code)
        manifest_path = next((self.archive / store.MANIFEST_DIRNAME).glob("manifest-*.json"))
        target = next(iter(self.files))
        target.write_bytes(b"new-content-that-must-not-be-overwritten")
        code, _, err = run_cli(self.common() + ["--restore", str(manifest_path)])
        self.assertEqual(1, code)
        self.assertIn("拒绝覆盖", err)
        self.assertEqual(b"new-content-that-must-not-be-overwritten", target.read_bytes())

    def test_no_permanent_delete_action_exists_and_delete_request_only_records(self):
        self.assertNotIn("permanent-delete", store.ACTION_KINDS)
        self.assertNotIn("delete", " ".join(store.ACTION_KINDS))
        # 互斥参数：dry-run 不能和归档混用；compress 不能单独跑。
        code, _, _ = run_cli(self.common() + ["--dry-run", "--archive"])
        self.assertEqual(2, code)
        code, _, _ = run_cli(self.common() + ["--compress"])
        self.assertEqual(2, code)

        target = next(iter(self.files))
        before = target.read_bytes()
        code, out, _ = run_cli(self.common() + [
            "--request-deletion", str(target), "--reason", "测试诉求",
        ])
        self.assertEqual(0, code)
        self.assertIn("未删除任何文件", out)
        self.assertEqual(before, target.read_bytes())
        rows = self.ledger_rows()
        self.assertEqual(1, len(rows))
        self.assertEqual("deletion-request", rows[0]["action"])
        self.assertEqual("pending-confirmation", rows[0]["status"])

    def test_scan_ignores_protected_paths_and_age_filter(self):
        old = self.untracked / "ancient" / "old.txt"
        old.parent.mkdir(parents=True)
        old.write_bytes(b"old")
        import os
        old_time = old.stat().st_mtime - 30 * 86400
        os.utime(old, (old_time, old_time))
        entries = store.scan_inventory(
            self.root, self.sessions, self.untracked,
            older_than_days=7,
        )
        by_name = {Path(e["path"]).name: e for e in entries}
        self.assertTrue(by_name["old.txt"]["eligible"])
        self.assertFalse(by_name["output.txt"]["eligible"])
        self.assertNotIn("task-center.sqlite3", by_name)
        self.assertNotIn("HEAD", by_name)
        code, out, _ = run_cli(self.common() + ["--manifest", "--older-than-days", "7"])
        self.assertEqual(0, code)
        manifest_path = next((self.archive / store.MANIFEST_DIRNAME).glob("manifest-*.json"))
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(1, len(manifest["entries"]))
        self.assertEqual("old.txt", Path(manifest["entries"][0]["source"]).name)


if __name__ == "__main__":
    unittest.main()

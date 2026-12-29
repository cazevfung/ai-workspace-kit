#!/usr/bin/env python
"""`tools/dispatch_ledger.py` 与 `tools/check_dispatch_packs.py` 用例（AW-244）。

覆盖超时/断言解析、台账生成、落点实测复用既有核验口径、历史派发包无台账跳过、
超期未回执与取不到/不可达/不符三类区分，以及 patrol_alert 冷却判定复用。
"""
import hashlib
import json
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import check_dispatch_packs
import dispatch_ledger
import patrol_alert

FIELDS = {
    "target": "D:/out/成片.txt",
    "method": "本地文件存在、期望 11 字节、SHA-256 核对",
    "failure": "回报主持并重传",
    "timeout": "15 分钟",
    "timeout_check": "查上传目录与文件",
    "escalation": "催办并通知用户",
    "long_check": "cindy_scheduler 每 30 分钟检查",
}


def make_pack(root: Path, slug: str, record):
    pack = root / slug
    pack.mkdir(parents=True, exist_ok=True)
    (pack / "dispatch.md").write_text("派发包", encoding="utf-8")
    (pack / "dispatch.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return pack / "dispatch.json"


def ledger(slug, target, *, dispatched_at_ms, timeout_seconds=900,
           expect_size=None, expect_sha256=None, kind="local",
           target_session_id=None, receipt_at=None, raw_target=None):
    return {
        "version": 1,
        "slug": slug,
        "dispatch_target": target_session_id or f"派发包：{slug}",
        "target_session_id": target_session_id,
        "dispatched_at": dispatch_ledger.iso_from_ms(dispatched_at_ms),
        "dispatched_at_ms": dispatched_at_ms,
        "wait_timeout_raw": "15 分钟",
        "wait_timeout_seconds": timeout_seconds,
        "timeout_at": dispatch_ledger.iso_from_ms(dispatched_at_ms + timeout_seconds * 1000),
        "receipt_at": receipt_at,
        "delivery": {
            "raw_target": target if raw_target is None else raw_target,
            "target": target,
            "kind": kind,
            "verification_method": "",
            "failure_handling": "",
            "timeout_check": "",
            "escalation": "",
            "long_check": "",
            "expect_size": expect_size,
            "expect_length": expect_size,
            "expect_sha256": expect_sha256,
            "expect_status": 200,
            "expect_contains": None,
        },
        "message_sha256": "0" * 64,
    }


class ParseAndBuildTest(unittest.TestCase):
    def test_timeout_parse_units_and_invalid(self):
        self.assertEqual(15 * 60, dispatch_ledger.parse_timeout_seconds("15 分钟"))
        self.assertEqual(2 * 3600, dispatch_ledger.parse_timeout_seconds("2 小时"))
        self.assertEqual(30, dispatch_ledger.parse_timeout_seconds("30秒"))
        self.assertIsNone(dispatch_ledger.parse_timeout_seconds("尽快"))
        self.assertIsNone(dispatch_ledger.parse_timeout_seconds("无期限"))
        self.assertIsNone(dispatch_ledger.parse_timeout_seconds(""))

    def test_assertions_parse_local_and_http(self):
        local = dispatch_ledger.parse_assertions(FIELDS)
        self.assertEqual("local", local["kind"])
        self.assertEqual("D:/out/成片.txt", local["target"])
        self.assertEqual(11, local["expect_size"])

        digest = "a" * 64
        http_fields = {
            "target": "http://127.0.0.1:8765/a.txt",
            "method": f"HTTP GET 状态码 200、长度 123 字节、SHA-256 {digest}、包含 v5OK",
            "failure": "回报并重传", "timeout": "10 分钟", "timeout_check": "GET",
            "escalation": "催办", "long_check": "定时检查",
        }
        http = dispatch_ledger.parse_assertions(http_fields)
        self.assertEqual("http", http["kind"])
        self.assertEqual(123, http["expect_length"])
        self.assertEqual(digest, http["expect_sha256"])
        self.assertEqual(200, http["expect_status"])
        self.assertEqual("v5OK", http["expect_contains"])

        broken = dispatch_ledger.parse_assertions({
            **FIELDS, "target": "已经上传了"})
        self.assertEqual("unknown", broken["kind"])
        self.assertIsNone(broken["target"])

    def test_extract_target_truncates_chinese_comments_and_fullwidth_punctuation(self):
        raw = (
            "http://172.26.234.212:18766/upload/stage10-parity.zip（母机收件落点为 "
            "D:/ws/.data/untracked/_session-a3e1/aaa-skill-sync/uploads/stage10-parity.zip）"
            "与 http://172.26.234.212:18766/upload/heartopia-community-graphics.zip"
        )
        self.assertEqual(
            "http://172.26.234.212:18766/upload/stage10-parity.zip",
            dispatch_ledger.extract_target(raw))
        for stopped in (
            "http://example.com/a.zip（注释）",
            "http://example.com/a.zip【说明】",
            "http://example.com/a.zip「注」",
            "http://example.com/a.zip；后续",
            "http://example.com/a.zip，后续",
            "http://example.com/a.zip。",
            "http://example.com/a.zip.",
            "http://example.com/a.zip）",
        ):
            self.assertEqual("http://example.com/a.zip",
                             dispatch_ledger.extract_target(stopped), stopped)
        self.assertEqual(
            "D:/out/成片.zip",
            dispatch_ledger.extract_target("D:/out/成片.zip（母机收件落点为本地）"))
        parsed = dispatch_ledger.parse_assertions({
            **FIELDS, "target": raw})
        self.assertEqual("local", parsed["kind"])
        self.assertEqual(
            "D:/ws/.data/untracked/_session-a3e1/aaa-skill-sync/uploads/stage10-parity.zip",
            parsed["target"])

    def test_extract_target_strips_markdown_wrappers_and_warm_target(self):
        url = "http://172.26.234.212:8765/upload/xindong_2027_warm_preview_v3_720p.mp4"
        raw = (
            f"`{url}`（落盘 `D:/ws/.data/untracked/_session-7ee8/planv2-serve/uploads/xindong_2027_warm_preview_v3_720p.mp4`）"
            "、`http://172.26.234.212:8765/upload/xindong_2027_warm_v3_notes.md`"
        )
        self.assertEqual(url, dispatch_ledger.extract_target(raw))
        for wrap in ("`{}", "'{}'", '"{}"', "“{}”", "‘{}’", "<{}>"):
            self.assertEqual(url, dispatch_ledger.extract_target(wrap.format(url)))
            local = wrap.format("D:/out/成片.mp4")
            self.assertEqual("D:/out/成片.mp4", dispatch_ledger.extract_target(local))

    def test_extract_target_keeps_spaces_in_wrapped_and_unwrapped_local_paths(self):
        path = (
            "D:/home/demo/Documents/Heartopia/PGC UGC数据看板/"
            "mcp/src/worker.js"
        )
        wrapped = (
            f"本机 `{path}`、打包产物 `mcp/publish/index.js`、skill 真源 "
            "`D:/skill-studio/cindy-skills/skills/heartopia-video-data/SKILL.md`；回执。"
        )
        self.assertEqual(path, dispatch_ledger.extract_target(wrapped))
        self.assertEqual(
            path,
            dispatch_ledger.extract_target(f"交付落点 {path}、打包产物 mcp/publish/index.js"))
        self.assertEqual(
            path,
            dispatch_ledger.extract_target(f"交付落点 {path}，说明"))
        self.assertEqual(
            path,
            dispatch_ledger.extract_target(f"交付落点 {path}（说明）"))
        for wrap in ("`{}`", "'{}'", '"{}"', "“{}”", "‘{}’", "<{}>"):
            self.assertEqual(path, dispatch_ledger.extract_target(wrap.format(path)))
        # URL 后中文注释与全角标点仍截断，不被含空格路径逻辑破坏。
        for stopped in (
            "http://example.com/a.zip（注释）",
            "http://example.com/a.zip【说明】",
            "http://example.com/a.zip，后续",
            "http://example.com/a.zip。",
        ):
            self.assertEqual(
                "http://example.com/a.zip",
                dispatch_ledger.extract_target(stopped), stopped)
        parsed = dispatch_ledger.parse_assertions({
            **FIELDS, "target": wrapped})
        self.assertEqual("local", parsed["kind"])
        self.assertEqual(path, parsed["target"])

    def test_declared_path_argument_selects_local_and_ignores_sha256_size(self):
        method = (
            "协调方用 `python {{WORKSPACE}}/tools/verify_delivery.py --path "
            "D:/ws/.data/untracked/_session-7ee8/planv2-serve/uploads/a.mp4 "
            "--expect-size 实际字节数` 核存在/字节数/SHA-256；示例不要用 --path 相对路径"
        )
        fields = {
            **FIELDS,
            "target": "`http://172.26.234.212:8765/upload/a.mp4`（落盘 `D:/ws/out/a.mp4`）",
            "method": method,
        }
        parsed = dispatch_ledger.parse_assertions(fields)
        self.assertEqual("local", parsed["kind"])
        self.assertEqual(
            "D:/ws/.data/untracked/_session-7ee8/planv2-serve/uploads/a.mp4",
            parsed["target"])
        self.assertIsNone(parsed["expect_size"])
        self.assertIsNone(parsed["expect_length"])

        numeric = dispatch_ledger.parse_assertions({
            **FIELDS,
            "target": "http://172.26.234.212:8765/upload/a.mp4",
            "method": "用 verify_delivery.py --path D:/out/a.mp4 --expect-size 123 核验，SHA-256 核对",
        })
        self.assertEqual("local", numeric["kind"])
        self.assertEqual("D:/out/a.mp4", numeric["target"])
        self.assertEqual(123, numeric["expect_size"])

        preferred = dispatch_ledger.parse_assertions({
            **FIELDS,
            "target": "`http://172.26.234.212:8765/upload/a.mp4`（落盘 `D:/out/a.mp4`）",
            "method": "服务器不支持 GET，以本地落盘为准",
        })
        self.assertEqual("local", preferred["kind"])
        self.assertEqual("D:/out/a.mp4", preferred["target"])

        stage10 = dispatch_ledger.parse_assertions({
            **FIELDS,
            "target": "http://172.26.234.212:18766/upload/stage10-parity.zip（母机收件落点为 D:/out/stage10-parity.zip）",
            "method": "母机用 verify_delivery.py 对上传落点核对文件存在、字节数与回执声明一致",
        })
        self.assertEqual("local", stage10["kind"])
        self.assertEqual("D:/out/stage10-parity.zip", stage10["target"])

    def test_build_record_contains_runtime_fields(self):
        record = dispatch_ledger.build_record(
            "demo", FIELDS, "完整消息", now_ms=1_700_000_000_000,
            target_session_id="sess-target", session_id="sess-self")
        self.assertEqual(1, record["version"])
        self.assertEqual("demo", record["slug"])
        self.assertEqual("sess-target", record["target_session_id"])
        self.assertEqual("sess-self", record["session_id"])
        self.assertEqual(900.0, record["wait_timeout_seconds"])
        self.assertEqual("D:/out/成片.txt", record["delivery"]["target"])
        self.assertEqual(11, record["delivery"]["expect_size"])
        self.assertEqual(
            hashlib.sha256("完整消息".encode("utf-8")).hexdigest(),
            record["message_sha256"])


class ScanPacksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.packs = self.root / "packs"
        self.packs.mkdir()
        self.now_ms = 1_700_000_000_000
        self.target = self.root / "成片.txt"
        self.target.write_bytes(b"hello world")
        self.sha = hashlib.sha256(b"hello world").hexdigest()

    def test_delivered_ok_and_legacy_skipped_are_not_findings(self):
        make_pack(self.packs, "ok", ledger(
            "ok", str(self.target), dispatched_at_ms=self.now_ms - 3600_000,
            expect_size=11, expect_sha256=self.sha))
        legacy = self.packs / "legacy"
        legacy.mkdir()
        (legacy / "dispatch.md").write_text("旧包", encoding="utf-8")
        result = dispatch_ledger.scan_packs(self.packs, now_ms=self.now_ms)
        self.assertEqual(0, result["exit_code"])
        self.assertEqual([], result["findings"])
        self.assertEqual([], result["errors"])
        self.assertEqual(1, result["legacy_skipped"])
        self.assertEqual(1, result["summary"]["delivered"])

    def test_overdue_missing_reports_category_missing(self):
        make_pack(self.packs, "missing", ledger(
            "missing", str(self.root / "不存在.txt"),
            dispatched_at_ms=self.now_ms - 3600_000, timeout_seconds=900))
        result = dispatch_ledger.scan_packs(self.packs, now_ms=self.now_ms)
        self.assertEqual(1, result["exit_code"])
        finding = result["findings"][0]
        self.assertEqual("overdue_no_receipt", finding["kind"])
        self.assertEqual("missing", finding["category"])
        self.assertEqual("NOT_FOUND", finding["verification"]["reason_code"])
        self.assertGreater(finding["waited_minutes"], 30)

    def test_hash_mismatch_is_delivery_failed_mismatch(self):
        make_pack(self.packs, "mismatch", ledger(
            "mismatch", str(self.target), dispatched_at_ms=self.now_ms - 60_000,
            expect_sha256="0" * 64))
        result = dispatch_ledger.scan_packs(self.packs, now_ms=self.now_ms)
        self.assertEqual(1, result["exit_code"])
        finding = result["findings"][0]
        self.assertEqual("delivery_failed", finding["kind"])
        self.assertEqual("mismatch", finding["category"])
        self.assertEqual("HASH_MISMATCH", finding["verification"]["reason_code"])
        self.assertFalse(finding["overdue"])

    def test_http_unreachable_is_distinguished_from_missing(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        make_pack(self.packs, "unreach", ledger(
            "unreach", f"http://127.0.0.1:{port}/x", kind="http",
            dispatched_at_ms=self.now_ms - 3600_000, timeout_seconds=900))
        result = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, http_timeout=0.5)
        self.assertEqual(1, result["exit_code"])
        finding = result["findings"][0]
        self.assertEqual("unreachable", finding["category"])
        self.assertEqual("UNREACHABLE", finding["verification"]["reason_code"])

    def test_receipt_with_missing_target_is_delivery_failed(self):
        make_pack(self.packs, "receipt-missing", ledger(
            "receipt-missing", str(self.root / "不存在.txt"),
            dispatched_at_ms=self.now_ms - 10_000,
            receipt_at=dispatch_ledger.iso_from_ms(self.now_ms - 5_000)))
        result = dispatch_ledger.scan_packs(self.packs, now_ms=self.now_ms)
        self.assertEqual(1, result["exit_code"])
        finding = result["findings"][0]
        self.assertEqual("delivery_failed", finding["kind"])
        self.assertEqual("missing", finding["category"])

    def test_old_stage10_ledger_target_is_normalized_without_editing_file(self):
        raw = (
            "http://172.26.234.212:18766/upload/stage10-parity.zip（母机收件落点为 "
            "D:/ws/.data/untracked/_session-a3e1/aaa-skill-sync/uploads/stage10-parity.zip）"
            "与 http://172.26.234.212:18766/upload/heartopia-community-graphics.zip"
        )
        path = make_pack(self.packs, "stage10", ledger(
            "stage10", "http://172.26.234.212:18766/upload/stage10-parity.zip（母机收件落点为",
            raw_target=raw, kind="http", dispatched_at_ms=self.now_ms - 60_000))
        before = path.read_bytes()
        calls = []

        def fake_http(url, **kwargs):
            calls.append(url)
            return dispatch_ledger.delivery_verification._result("http", url, "OK")

        with mock.patch.object(dispatch_ledger.delivery_verification,
                               "verify_http", side_effect=fake_http):
            result = dispatch_ledger.scan_packs(self.packs, now_ms=self.now_ms)
        self.assertEqual(0, result["exit_code"])
        self.assertEqual([], result["errors"])
        self.assertEqual(["http://172.26.234.212:18766/upload/stage10-parity.zip"], calls)
        self.assertEqual("http://172.26.234.212:18766/upload/stage10-parity.zip",
                         result["records"][0]["target"])
        self.assertEqual(before, path.read_bytes(), "不得修改历史台账文件")

    def test_warm_format_uses_declared_local_path_even_when_http_404(self):
        local = self.target
        raw = (
            "`http://172.26.234.212:8765/upload/a.mp4`（落盘 "
            f"`{local}`）、`http://172.26.234.212:8765/upload/a_notes.md`"
        )
        record = ledger(
            "warm", "http://172.26.234.212:8765/upload/a.mp4`",
            raw_target=raw, kind="http",
            dispatched_at_ms=self.now_ms - 60_000)
        record["delivery"]["expect_size"] = None
        record["delivery"]["expect_length"] = 256
        record["delivery"]["verification_method"] = (
            "协调方用 `python {{WORKSPACE}}/tools/verify_delivery.py --path "
            f"{local} --expect-size 实际字节数` 核存在/字节数/SHA-256；"
            "注意 GET /upload/ 返回404属服务器设计"
        )
        path = make_pack(self.packs, "warm", record)
        before = path.read_bytes()
        calls = []

        def fake_http(url, **kwargs):
            calls.append(url)
            return dispatch_ledger.delivery_verification._result(
                "http", url, "HTTP_STATUS", "GET 404")

        with mock.patch.object(dispatch_ledger.delivery_verification,
                               "verify_http", side_effect=fake_http):
            result = dispatch_ledger.scan_packs(self.packs, now_ms=self.now_ms)
        self.assertEqual(0, result["exit_code"])
        self.assertEqual([], calls, "声明 --path 时不应再发 HTTP GET")
        self.assertEqual([], result["errors"])
        self.assertEqual("delivered", result["records"][0]["state"])
        self.assertEqual(str(local), result["records"][0]["target"])
        self.assertEqual(before, path.read_bytes(), "不得修改历史台账文件")

    def test_warm_local_size_mismatch_and_missing_still_fail(self):
        record = ledger(
            "warm-size", "http://172.26.234.212:8765/upload/a.mp4",
            raw_target="`http://172.26.234.212:8765/upload/a.mp4`（落盘 `" + str(self.target) + "`）",
            kind="http", dispatched_at_ms=self.now_ms - 60_000)
        record["delivery"]["verification_method"] = (
            f"verify_delivery.py --path {self.target} --expect-size 999 核存在/字节数")
        make_pack(self.packs, "warm-size", record)
        missing_target = self.root / "不存在.mp4"
        missing = ledger(
            "warm-missing", "http://172.26.234.212:8765/upload/b.mp4",
            raw_target=f"`http://172.26.234.212:8765/upload/b.mp4`（落盘 `{missing_target}`）",
            kind="http", dispatched_at_ms=self.now_ms - 3600_000, timeout_seconds=900)
        missing["delivery"]["verification_method"] = (
            f"verify_delivery.py --path {missing_target} 核存在/字节数")
        make_pack(self.packs, "warm-missing", missing)
        result = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, include_alert=False)
        by_slug = {item["slug"]: item for item in result["findings"]}
        self.assertEqual("SIZE_MISMATCH", by_slug["warm-size"]["verification"]["reason_code"])
        self.assertEqual("mismatch", by_slug["warm-size"]["category"])
        self.assertEqual("NOT_FOUND", by_slug["warm-missing"]["verification"]["reason_code"])
        self.assertEqual("missing", by_slug["warm-missing"]["category"])

    def test_url_only_without_local_marker_still_uses_http_and_reports_404(self):
        record = ledger(
            "stage9-url-only", "http://172.26.234.212:18766/upload/stage9-summer-cover.zip",
            raw_target=(
                "http://172.26.234.212:18766/upload/stage9-summer-cover.zip 与 "
                "http://172.26.234.212:18766/upload/heartopia-community-graphics.zip"
            ), kind="http", dispatched_at_ms=self.now_ms - 60_000)
        record["delivery"]["verification_method"] = (
            "母机对上述 URL 执行 HTTP GET，期望状态 200，并核对响应字节数与提交回执声明的字节数一致")
        record["delivery"]["failure_handling"] = (
            "回报母机协调会话；404/长度不符/缺文件时按原 URL 重传并回执新的字节数与 sha256")
        make_pack(self.packs, "stage9-url-only", record)
        calls = []

        def fake_http(url, **kwargs):
            calls.append(url)
            return dispatch_ledger.delivery_verification._result(
                "http", url, "HTTP_STATUS", "GET 404")

        with mock.patch.object(dispatch_ledger.delivery_verification,
                               "verify_http", side_effect=fake_http):
            result = dispatch_ledger.scan_packs(self.packs, now_ms=self.now_ms)
        self.assertEqual(1, result["exit_code"])
        self.assertEqual(["http://172.26.234.212:18766/upload/stage9-summer-cover.zip"], calls)
        finding = result["findings"][0]
        self.assertEqual("mismatch", finding["category"])
        self.assertEqual("HTTP_STATUS", finding["verification"]["reason_code"])

    def test_declared_local_landing_selects_local_for_failure_and_machine_landing(self):
        cases = {
            "warm-failure": {
                "raw_target": (
                    "`http://172.26.234.212:8765/upload/a.mp4`（落盘 "
                    f"`{self.target}`）、`http://172.26.234.212:8765/upload/a_notes.md`"
                ),
                "method": "协调方用 verify_delivery.py 核存在/字节数/SHA-256",
                "failure": (
                    "PUT 错误、bytes 不符或落盘核验失败时重传；"
                    "GET /upload/ 返回404属服务器设计，以 PUT 返回 JSON 与协调方落盘为准。"),
            },
            "stage12-machine": {
                "raw_target": (
                    "http://172.26.234.212:18766/upload/a.zip（母机收件落点为 "
                    f"{self.target}）"
                ),
                "method": "母机用 verify_delivery.py 核对 uploads 落点文件存在、字节数与回执一致并核对 SHA-256",
                "failure": "字节数/哈希不符/缺文件时按原 URL 重传并回执新的字节数与 sha256，母机重新核验",
            },
        }
        for slug, fields in cases.items():
            record = ledger(
                slug, "http://172.26.234.212:18766/upload/a.zip",
                raw_target=fields["raw_target"], kind="http",
                dispatched_at_ms=self.now_ms - 60_000)
            record["delivery"]["verification_method"] = fields["method"]
            record["delivery"]["failure_handling"] = fields["failure"]
            path = make_pack(self.packs, slug, record)
            before = path.read_bytes()
            result = dispatch_ledger.scan_packs(
                self.packs, now_ms=self.now_ms, include_alert=False)
            self.assertEqual([], result["errors"])
            self.assertEqual(before, path.read_bytes(), "不得修改历史台账文件")
        # 逐个独立扫描确认目标与结果（同一目录两个包都应为本地 OK）
        with mock.patch.object(dispatch_ledger.delivery_verification,
                               "verify_http", side_effect=AssertionError("不应发 HTTP GET")):
            result = dispatch_ledger.scan_packs(
                self.packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual(0, result["exit_code"])
        self.assertEqual([], result["findings"])
        by_slug = {item["slug"]: item for item in result["records"]}
        for slug in cases:
            self.assertEqual(str(self.target), by_slug[slug]["target"])
            self.assertEqual("delivered", by_slug[slug]["state"])
            self.assertEqual("OK", by_slug[slug]["reason_code"])

    def test_declared_local_landing_missing_and_mismatch_stay_honest(self):
        missing_path = self.root / "不存在.mp4"
        for slug, local_path, expect_state, timeout_seconds, expect_size in (
            ("local-missing-pending", missing_path, "pending", 900, None),
            ("local-size-mismatch", self.target, "delivered", 900, 999),
        ):
            record = ledger(
                slug, "http://172.26.234.212:18766/upload/demo.zip",
                raw_target=(
                    "http://172.26.234.212:18766/upload/demo.zip（母机收件落点为 "
                    f"{local_path}）"
                ), kind="http", dispatched_at_ms=self.now_ms - 60_000,
                timeout_seconds=timeout_seconds)
            record["delivery"]["verification_method"] = (
                "母机用 verify_delivery.py 核对 uploads 落点文件存在、字节数与回执一致并核对 SHA-256")
            record["delivery"]["failure_handling"] = "缺文件或大小不符时按原 URL 重传"
            if expect_size is not None:
                record["delivery"]["expect_size"] = expect_size
            make_pack(self.packs, slug, record)
        result = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, include_alert=False)
        by_slug = {item["slug"]: item for item in result["records"]}
        findings = {item["slug"]: item for item in result["findings"]}
        self.assertEqual("pending", by_slug["local-missing-pending"]["state"])
        self.assertEqual("missing", by_slug["local-missing-pending"]["category"])
        self.assertEqual("NOT_FOUND", by_slug["local-missing-pending"]["reason_code"])
        self.assertNotIn("local-missing-pending", findings)
        self.assertEqual("mismatch", by_slug["local-size-mismatch"]["category"])
        self.assertEqual("SIZE_MISMATCH", by_slug["local-size-mismatch"]["reason_code"])
        self.assertEqual("delivery_failed", findings["local-size-mismatch"]["kind"])

    def test_real_materials_bot_remote_targets_are_manual_not_local_not_found(self):
        real = {
            "materials-bot-thread-context": (
                "A-AAA 远端 D:/heartopia-materials/REPORT.md 本轮记录与相关代码/测试；"
                "gogogo（oc_57748b98a207bfe819d55f8e3bcd1876）新测试话题的 bot 回复"
                "（提供 thread_id、各消息 message_id）；父会话回执。",
                "协调侧读取 gogogo 新测试话题完整消息链，确认：核对 REPORT.md 更新、"
                "回归测试全部通过输出；若有归档产物给文件路径/大小/哈希。",
                "回报父会话说明卡在哪一步和证据；读取话题接口缺权限时报具体 scope/错误。",
            ),
            "materials-bot-partner-pilot": (
                "A-AAA 本机的伙伴配置/会话与技能绑定；A-AAA 的 D:/heartopia-materials "
                "相关文档/报告（如需）；父会话回执（伙伴 id、技能清单、只读验证证据、切换方案）。",
                "父会话核对伙伴 id/canonical session/工作区关联/启用技能清单/记忆条目存在且有具体输出；"
                "若涉及文件校验，要求给出文件存在、字节大小与 sha-256。",
                "回报父会话说明卡点，不用「建好了」代替可用验证。",
            ),
            "materials-bot-partner-bind-check": (
                "A-AAA 远端 D:/heartopia-materials/PARTNER_VERIFY.md（若有更新）与父会话回执",
                "核验回执结论明确（绑定成功/未成功/走错页面），给出 A-AAA 侧存在证据；"
                "核对不含 App Secret，未改绑定、未停旧 bot。",
                "说明卡在哪一步并回报父会话。",
            ),
        }
        pack_paths = {}
        for slug, (raw, method, failure) in real.items():
            record = ledger(
                slug, "/会话与技能绑定", raw_target=raw, kind="local",
                dispatched_at_ms=self.now_ms - 3600_000, timeout_seconds=900)
            record["delivery"]["verification_method"] = method
            record["delivery"]["failure_handling"] = failure
            pack_paths[slug] = make_pack(self.packs, slug, record)
        with mock.patch.object(dispatch_ledger.delivery_verification, "verify_local",
                               side_effect=AssertionError("远端/人工包不得调用 verify_local")), \
                mock.patch.object(dispatch_ledger.delivery_verification, "verify_http",
                                  side_effect=AssertionError("远端/人工包不得调用 verify_http")):
            result = dispatch_ledger.scan_packs(
                self.packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual(1, result["exit_code"])
        self.assertEqual([], result["errors"])
        self.assertEqual(3, len(result["findings"]))
        for finding in result["findings"]:
            self.assertEqual("overdue_no_receipt", finding["kind"])
            self.assertEqual("manual", finding["category"])
            self.assertEqual("MANUAL_VERIFY", finding["verification"]["reason_code"])
            self.assertEqual("remote", finding["verification"]["kind"])
            self.assertNotEqual("/会话与技能绑定", finding["target"])
            self.assertNotIn("本轮记录与相关代码/测试", finding["target"] or "")
            self.assertNotIn("不存在", finding["message"])
        by_slug = {item["slug"]: item for item in result["records"]}
        self.assertEqual("D:/heartopia-materials/REPORT.md",
                         by_slug["materials-bot-thread-context"]["target"])
        self.assertEqual("remote",
                         by_slug["materials-bot-partner-pilot"]["verification_kind"])
        # receipt.json 侧车登记后按既有 RECEIPT_REGISTERED 消除 finding，其他两包仍 manual。
        dispatch_ledger.write_receipt_sidecar(pack_paths["materials-bot-partner-pilot"].parent, {
            "receipt_at": dispatch_ledger.iso_from_ms(self.now_ms - 60_000),
            "note": "AAA 第一阶段完成，回执已登记",
            "recorded_at": dispatch_ledger.iso_from_ms(self.now_ms - 30_000),
        })
        result_after = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, include_alert=False)
        after = {item["slug"]: item for item in result_after["records"]}
        self.assertEqual("RECEIPT_REGISTERED",
                         after["materials-bot-partner-pilot"]["reason_code"])
        self.assertEqual("delivered", after["materials-bot-partner-pilot"]["state"])
        self.assertEqual("MANUAL_VERIFY",
                         after["materials-bot-thread-context"]["reason_code"])
        self.assertEqual("MANUAL_VERIFY",
                         after["materials-bot-partner-bind-check"]["reason_code"])

    def test_remote_declaration_with_explicit_local_marker_stays_local(self):
        raw = (
            "A-AAA 远端 D:/heartopia-materials/REPORT.md；"
            f"母机收件落点为 `{self.target}`"
        )
        record = ledger(
            "remote-decl-local-marker", str(self.target), raw_target=raw, kind="local",
            dispatched_at_ms=self.now_ms - 60_000, expect_size=11)
        record["delivery"]["verification_method"] = (
            "父会话核对；核对本地收件文件存在、字节数与 SHA-256")
        record["delivery"]["failure_handling"] = "回报父会话并重传"
        make_pack(self.packs, "remote-decl-local-marker", record)
        result = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual(0, result["exit_code"])
        detail = result["records"][0]
        self.assertEqual("local", detail["verification_kind"])
        self.assertEqual("OK", detail["reason_code"])
        self.assertEqual(str(self.target), detail["target"])

    def test_remote_manual_declaration_skips_local_and_is_manual_not_missing(self):
        raw = "`Z:\\remote\\xdt`（远端选定盘上的仓库绝对路径）"
        record = ledger(
            "remote-manual", "Z:\\remote\\xdt", raw_target=raw, kind="local",
            dispatched_at_ms=self.now_ms - 60_000, timeout_seconds=900)
        record["delivery"]["verification_method"] = (
            "远端回执给出仓库绝对路径、安装日志；协调侧核对远端回执与路径")
        record["delivery"]["failure_handling"] = (
            "缺权限时先把已完成项与阻塞原因回报；协调侧核对后通知用户补权限，再重发续做")
        path = make_pack(self.packs, "remote-manual", record)
        before = path.read_bytes()
        with mock.patch.object(dispatch_ledger.delivery_verification, "verify_local",
                               side_effect=AssertionError("远端包不得调用本机 verify_local")), \
                mock.patch.object(dispatch_ledger.delivery_verification, "verify_http",
                                  side_effect=AssertionError("远端包不得调用 verify_http")):
            result = dispatch_ledger.scan_packs(
                self.packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual(0, result["exit_code"])
        self.assertEqual([], result["findings"])
        self.assertEqual([], result["errors"])
        record_detail = result["records"][0]
        self.assertEqual("pending", record_detail["state"])
        self.assertEqual("manual", record_detail["category"])
        self.assertEqual("MANUAL_VERIFY", record_detail["reason_code"])
        self.assertEqual("remote", record_detail["verification_kind"])
        self.assertEqual(before, path.read_bytes(), "不得修改历史台账文件")

        parsed = dispatch_ledger.parse_assertions({
            **FIELDS,
            "target": raw,
            "method": "远端回执给出仓库绝对路径；协调侧核对远端回执与路径",
        })
        self.assertEqual("remote", parsed["kind"])
        validated = dispatch_ledger.validate_record(json.loads(path.read_text(encoding="utf-8")), path)
        self.assertEqual("remote", validated["delivery"]["kind"])

    def test_remote_manual_overdue_is_manual_verify_not_not_found(self):
        raw = "`Z:\\remote\\xdt`（远端选定盘上的仓库绝对路径）"
        record = ledger(
            "remote-overdue", "Z:\\remote\\xdt", raw_target=raw, kind="local",
            dispatched_at_ms=self.now_ms - 3600_000, timeout_seconds=900)
        record["delivery"]["verification_method"] = (
            "远端回执给出仓库绝对路径；协调侧核对远端回执与路径")
        make_pack(self.packs, "remote-overdue", record)
        with mock.patch.object(dispatch_ledger.delivery_verification, "verify_local",
                               side_effect=AssertionError("远端包不得调用本机 verify_local")):
            result = dispatch_ledger.scan_packs(
                self.packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual(1, result["exit_code"])
        finding = result["findings"][0]
        self.assertEqual("overdue_no_receipt", finding["kind"])
        self.assertEqual("manual", finding["category"])
        self.assertEqual("MANUAL_VERIFY", finding["verification"]["reason_code"])
        self.assertIn("远端/人工核验", finding["message"])
        self.assertIn("超时未登记回执", finding["message"])
        self.assertNotIn("不存在", finding["message"])
        self.assertNotIn("NOT_FOUND", json.dumps(finding, ensure_ascii=False))

    def test_remote_sidecar_receipt_registration_clears_finding_and_writes_only_sidecar(self):
        raw = "`Z:\\remote\\xdt`（远端选定盘上的仓库绝对路径）"
        record = ledger(
            "remote-receipt", "Z:\\remote\\xdt", raw_target=raw, kind="local",
            dispatched_at_ms=self.now_ms - 3600_000, timeout_seconds=900)
        record["delivery"]["verification_method"] = (
            "远端回执给出仓库绝对路径；协调侧核对远端回执与路径")
        ledger_path = make_pack(self.packs, "remote-receipt", record)
        ledger_before = ledger_path.read_bytes()
        alert_file = self.root / "patrol-alerts.json"
        proc = subprocess.run(
            [sys.executable, str(TOOLS / "record_dispatch_receipt.py"),
             "--pack-dir", str(ledger_path.parent),
             "--receipt-at", "2026-12-22T19:59:00+08:00",
             "--note", "工具已补，卡 GitHub 登录 / xdt 权限，未克隆"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(0, proc.returncode, proc.stderr)
        sidecar_path = ledger_path.parent / "receipt.json"
        self.assertTrue(sidecar_path.is_file())
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        self.assertEqual("2026-12-22T11:59:00+00:00", sidecar["receipt_at"])
        self.assertIn("GitHub 登录", sidecar["note"])
        self.assertTrue(sidecar["recorded_at"])
        self.assertEqual(ledger_before, ledger_path.read_bytes(), "不得改写 dispatch.json")
        self.assertFalse(alert_file.exists(), "登记命令不得写告警状态文件")

        result = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual(0, result["exit_code"])
        self.assertEqual([], result["findings"])
        self.assertEqual([], result["errors"])
        detail = result["records"][0]
        self.assertEqual("delivered", detail["state"])
        self.assertEqual("ok", detail["category"])
        self.assertEqual("RECEIPT_REGISTERED", detail["reason_code"])
        self.assertTrue(detail["receipt_present"])
        self.assertTrue(detail["receipt_registered"])
        self.assertEqual("sidecar", detail["receipt_source"])
        self.assertEqual("2026-12-22T11:59:00+00:00", detail["receipt_at"])

    def test_local_and_http_with_sidecar_receipt_still_fail_by_real_target(self):
        missing = ledger(
            "local-sidecar-missing", str(self.root / "不存在.txt"),
            dispatched_at_ms=self.now_ms - 10_000, timeout_seconds=900)
        path = make_pack(self.packs, "local-sidecar-missing", missing)
        dispatch_ledger.write_receipt_sidecar(path.parent, {
            "receipt_at": dispatch_ledger.iso_from_ms(self.now_ms - 5_000),
            "note": "对方说已交付", "recorded_at": dispatch_ledger.iso_from_ms(self.now_ms),
        })
        http_record = ledger(
            "http-sidecar-mismatch", "http://127.0.0.1:9/upload/a.zip", kind="http",
            dispatched_at_ms=self.now_ms - 10_000, timeout_seconds=900)
        http_record["delivery"]["verification_method"] = (
            "母机对上述 URL 执行 HTTP GET，期望状态 200，并核对响应字节数")
        http_path = make_pack(self.packs, "http-sidecar-mismatch", http_record)
        dispatch_ledger.write_receipt_sidecar(http_path.parent, {
            "receipt_at": dispatch_ledger.iso_from_ms(self.now_ms - 5_000),
            "note": "对方说已交付", "recorded_at": dispatch_ledger.iso_from_ms(self.now_ms),
        })

        def fake_http(url, **kwargs):
            return dispatch_ledger.delivery_verification._result(
                "http", url, "HTTP_STATUS", "GET 404")

        with mock.patch.object(dispatch_ledger.delivery_verification,
                               "verify_http", side_effect=fake_http):
            result = dispatch_ledger.scan_packs(
                self.packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual(1, result["exit_code"])
        findings = {item["slug"]: item for item in result["findings"]}
        self.assertEqual("missing", findings["local-sidecar-missing"]["category"])
        self.assertEqual("NOT_FOUND", findings["local-sidecar-missing"]["verification"]["reason_code"])
        self.assertEqual("mismatch", findings["http-sidecar-mismatch"]["category"])
        self.assertEqual("HTTP_STATUS", findings["http-sidecar-mismatch"]["verification"]["reason_code"])
        self.assertEqual("delivery_failed", findings["local-sidecar-missing"]["kind"])
        self.assertEqual("delivery_failed", findings["http-sidecar-mismatch"]["kind"])

    def test_corrupt_sidecar_receipt_is_error_not_silent_no_receipt(self):
        raw = "`Z:\\remote\\xdt`"
        record = ledger(
            "remote-bad-sidecar", "Z:\\remote\\xdt", raw_target=raw, kind="local",
            dispatched_at_ms=self.now_ms - 60_000, timeout_seconds=900)
        record["delivery"]["verification_method"] = (
            "远端回执给出仓库绝对路径；协调侧核对远端回执与路径")
        path = make_pack(self.packs, "remote-bad-sidecar", record)
        (path.parent / "receipt.json").write_text("{bad", encoding="utf-8")
        result = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual(2, result["exit_code"])
        self.assertEqual(1, len(result["errors"]))
        self.assertIn("receipt.json", result["errors"][0]["path"])

    def test_single_pack_verify_exception_is_recorded_and_scan_continues(self):
        good = self.root / "good.txt"
        good.write_bytes(b"ok")
        make_pack(self.packs, "bad", ledger(
            "bad", str(good), dispatched_at_ms=self.now_ms - 60_000))
        make_pack(self.packs, "good", ledger(
            "good", str(good), dispatched_at_ms=self.now_ms - 60_000))
        real_verify = dispatch_ledger.verify_record

        def flaky(record, **kwargs):
            if record.get("slug") == "bad":
                raise RuntimeError("boom")
            return real_verify(record, **kwargs)

        with mock.patch.object(dispatch_ledger, "verify_record", side_effect=flaky):
            result = dispatch_ledger.scan_packs(self.packs, now_ms=self.now_ms)
        self.assertEqual(2, result["exit_code"])
        self.assertEqual(2, result["scanned"])
        self.assertEqual(1, len(result["errors"]))
        self.assertEqual("bad", result["errors"][0]["slug"])
        self.assertIn("RuntimeError: boom", result["errors"][0]["reason"])
        by_slug = {item["slug"]: item for item in result["records"]}
        self.assertEqual("delivered", by_slug["good"]["state"])
        self.assertEqual("failed", by_slug["bad"]["category"])

    def test_multi_file_local_dir_pending_ok_missing_and_mismatch(self):
        uploads = self.root / "multi-uploads"
        uploads.mkdir()
        file_a = uploads / "a.zip"
        file_b = uploads / "b.zip"
        file_a.write_bytes(b"aaa")
        raw = (
            "http://172.26.234.212:18766/upload/a.zip、"
            "http://172.26.234.212:18766/upload/b.zip（母机收件目录为 "
            f"{uploads}/）"
        )
        method = (
            "母机用 verify_delivery.py --path 逐一核对母机 uploads 目录下上述 zip "
            "存在、字节数与回执一致并核对 SHA-256"
        )
        base = ledger(
            "multi", "http://172.26.234.212:18766/upload/a.zip",
            raw_target=raw, kind="http", dispatched_at_ms=self.now_ms - 60_000,
            timeout_seconds=900)
        base["delivery"].pop("expect_size", None)
        base["delivery"].pop("expect_length", None)
        base["delivery"]["verification_method"] = method
        base["delivery"]["failure_handling"] = "缺文件时按原 URL 重传并回执新字节数与 sha256"
        ledger_path = make_pack(self.packs, "multi", base)
        before = ledger_path.read_bytes()

        with mock.patch.object(dispatch_ledger.delivery_verification,
                               "verify_http", side_effect=AssertionError("不得发 HTTP GET")):
            result = dispatch_ledger.scan_packs(
                self.packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual(0, result["exit_code"])
        self.assertEqual([], result["errors"])
        detail = result["records"][0]
        self.assertEqual("local_dir", detail["verification_kind"])
        self.assertEqual("pending", detail["state"])
        self.assertEqual("missing", detail["category"])
        self.assertEqual("NOT_FOUND", detail["reason_code"])
        self.assertEqual(str(uploads), detail["target"])
        self.assertEqual([], result["findings"])
        self.assertEqual(before, ledger_path.read_bytes(), "不得修改历史台账文件")

        # 目录存在但文件缺失且超时后，finding 点明缺失文件。
        base_overdue = json.loads(json.dumps(base))
        base_overdue["dispatched_at_ms"] = self.now_ms - 3600_000
        base_overdue["wait_timeout_seconds"] = 900
        make_pack(self.packs, "multi", base_overdue)
        with mock.patch.object(dispatch_ledger.delivery_verification,
                               "verify_http", side_effect=AssertionError("不得发 HTTP GET")):
            overdue = dispatch_ledger.scan_packs(
                self.packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual(1, overdue["exit_code"])
        finding = overdue["findings"][0]
        self.assertEqual("missing", finding["category"])
        self.assertEqual("NOT_FOUND", finding["verification"]["reason_code"])
        self.assertIn("b.zip", finding["message"])
        self.assertNotIn("HTTP_STATUS", json.dumps(finding, ensure_ascii=False))

        # 四个预期文件齐全时为 OK。
        file_b.write_bytes(b"bbb")
        raw_three = (
            "http://172.26.234.212:18766/upload/a.zip、"
            "http://172.26.234.212:18766/upload/b.zip（母机收件目录为 "
            f"{uploads}/）"
        )
        ok_record = json.loads(json.dumps(base))
        ok_record["delivery"]["raw_target"] = raw_three
        make_pack(self.packs, "multi", ok_record)
        with mock.patch.object(dispatch_ledger.delivery_verification,
                               "verify_http", side_effect=AssertionError("不得发 HTTP GET")):
            ok = dispatch_ledger.scan_packs(
                self.packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual(0, ok["exit_code"])
        self.assertEqual("delivered", ok["records"][0]["state"])
        self.assertEqual("ok", ok["records"][0]["category"])
        self.assertEqual("OK", ok["records"][0]["reason_code"])

        # 大小或哈希不符如实 mismatch，不会被目录 / 齐全掩盖。
        bad_size = json.loads(json.dumps(ok_record))
        bad_size["delivery"]["expect_size"] = 2
        make_pack(self.packs, "multi", bad_size)
        size_result = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual(1, size_result["exit_code"])
        self.assertEqual("SIZE_MISMATCH",
                         size_result["findings"][0]["verification"]["reason_code"])
        self.assertEqual("mismatch", size_result["findings"][0]["category"])
        bad_hash = json.loads(json.dumps(ok_record))
        bad_hash["delivery"]["expect_sha256"] = "0" * 64
        make_pack(self.packs, "multi", bad_hash)
        hash_result = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual(1, hash_result["exit_code"])
        self.assertEqual("HASH_MISMATCH",
                         hash_result["findings"][0]["verification"]["reason_code"])

    def test_text_expected_local_dir_ok_pending_timeout_mismatch_and_self_chosen(self):
        uploads = self.root / "text-uploads"
        uploads.mkdir()
        file_a = uploads / "A.zip"
        file_b = uploads / "B.zip"
        file_a.write_bytes(b"aaa")
        raw_expected = (
            f"`{uploads}/`（母机收件目录，预期 `A.zip` 与 `B.zip`；"
            "预览 http://172.26.148.100:8799/）"
        )
        method = "逐一核对目录下 zip 存在；按回执核字节数与 SHA-256，并解包核对"
        base = ledger(
            "text-dir", str(uploads), raw_target=raw_expected, kind="local",
            dispatched_at_ms=self.now_ms - 60_000, timeout_seconds=900)
        base["delivery"]["verification_method"] = method
        base["delivery"]["failure_handling"] = "缺文件时回报并重传"
        path = make_pack(self.packs, "text-dir", base)
        before = path.read_bytes()

        # 未齐全且未超时：pending / missing，无 finding、不报 NOT_A_FILE。
        result = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual(0, result["exit_code"])
        self.assertEqual([], result["findings"])
        detail = result["records"][0]
        self.assertEqual("local_dir", detail["verification_kind"])
        self.assertEqual("pending", detail["state"])
        self.assertEqual("missing", detail["category"])
        self.assertEqual("NOT_FOUND", detail["reason_code"])
        self.assertEqual(str(uploads), detail["target"])
        self.assertEqual(before, path.read_bytes(), "不得修改历史台账文件")
        self.assertNotIn("NOT_A_FILE", json.dumps(result, ensure_ascii=False))

        # 超时缺件：missing / overdue_no_receipt，message 点名缺哪个文件，不是 NOT_A_FILE。
        base_overdue = json.loads(json.dumps(base))
        base_overdue["dispatched_at_ms"] = self.now_ms - 3600_000
        make_pack(self.packs, "text-dir", base_overdue)
        overdue = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual(1, overdue["exit_code"])
        self.assertEqual(1, len(overdue["findings"]))
        finding = overdue["findings"][0]
        self.assertEqual("overdue_no_receipt", finding["kind"])
        self.assertEqual("missing", finding["category"])
        self.assertEqual("NOT_FOUND", finding["verification"]["reason_code"])
        self.assertIn("B.zip", finding["message"])
        self.assertNotIn("NOT_A_FILE", json.dumps(overdue, ensure_ascii=False))

        # 齐全即 OK；大小或哈希不符如实 mismatch（目录存在不能掩盖）。
        file_b.write_bytes(b"bbb")
        make_pack(self.packs, "text-dir", base)
        ok = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual(0, ok["exit_code"])
        self.assertEqual("delivered", ok["records"][0]["state"])
        self.assertEqual("OK", ok["records"][0]["reason_code"])
        self.assertEqual(["A.zip", "B.zip"], [
            Path(p).name for p in dispatch_ledger.validate_record(
                json.loads(path.read_text(encoding="utf-8")), path
            )["delivery"]["expect_files"]
        ])
        bad_size = json.loads(json.dumps(base))
        bad_size["delivery"]["expect_size"] = 2
        make_pack(self.packs, "text-dir", bad_size)
        size_result = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual("SIZE_MISMATCH",
                         size_result["findings"][0]["verification"]["reason_code"])
        self.assertEqual("mismatch", size_result["findings"][0]["category"])
        bad_hash = json.loads(json.dumps(base))
        bad_hash["delivery"]["expect_sha256"] = "0" * 64
        make_pack(self.packs, "text-dir", bad_hash)
        hash_result = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual("HASH_MISMATCH",
                         hash_result["findings"][0]["verification"]["reason_code"])

        # 自定文件名包：无回执不 NOT_A_FILE、未超时 pending、超时 missing。
        raw_custom = (
            f"`{uploads}/`（母机收件目录；新验证 zip 文件名自定并回执；"
            "预览 http://172.26.148.100:8799/）"
        )
        custom = ledger(
            "text-custom", str(uploads), raw_target=raw_custom, kind="local",
            dispatched_at_ms=self.now_ms - 60_000, timeout_seconds=900)
        custom["delivery"]["verification_method"] = "核对落点文件存在、字节数与 SHA-256"
        make_pack(self.packs, "text-custom", custom)
        custom_pending = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, include_alert=False)
        only = {row["slug"]: row for row in custom_pending["records"]}["text-custom"]
        self.assertEqual("local_dir", only["verification_kind"])
        self.assertEqual("pending", only["state"])
        self.assertEqual("missing", only["category"])
        self.assertNotEqual("NOT_A_FILE", only["reason_code"])
        self.assertEqual([], [f for f in custom_pending["findings"]
                              if f["slug"] == "text-custom"])
        custom_overdue = json.loads(json.dumps(custom))
        custom_overdue["dispatched_at_ms"] = self.now_ms - 3600_000
        make_pack(self.packs, "text-custom", custom_overdue)
        custom_result = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, include_alert=False)
        custom_finding = [f for f in custom_result["findings"]
                          if f["slug"] == "text-custom"][0]
        self.assertEqual("overdue_no_receipt", custom_finding["kind"])
        self.assertEqual("missing", custom_finding["category"])
        self.assertNotEqual("NOT_A_FILE",
                            custom_finding["verification"]["reason_code"])
        # 目录存在绝不算通过。
        self.assertFalse(custom_finding["verification"]["ok"])

        # 按 receipt.json 登记的文件名核验：登记了存在的 A.zip 则通过。
        dispatch_ledger.write_receipt_sidecar(self.packs / "text-custom", {
            "receipt_at": dispatch_ledger.iso_from_ms(self.now_ms - 5_000),
            "note": "已上传 A.zip 到 uploads，字节数与 SHA-256 待母机复核",
            "recorded_at": dispatch_ledger.iso_from_ms(self.now_ms - 5_000),
        })
        receipt_result = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, include_alert=False)
        receipt_detail = {row["slug"]: row for row in receipt_result["records"]}["text-custom"]
        self.assertEqual("delivered", receipt_detail["state"])
        self.assertEqual("OK", receipt_detail["reason_code"])
        self.assertEqual("local_dir", receipt_detail["verification_kind"])

    def test_real_packs_dir_has_no_not_a_file_findings(self):
        packs = dispatch_ledger.default_packs_dir()
        if not packs.is_dir():
            self.skipTest(f"真实派发包目录不存在：{packs}")
        result = dispatch_ledger.scan_packs(
            packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual([], result["errors"])
        not_a_file = [
            finding["slug"] for finding in result["findings"]
            if finding["verification"].get("reason_code") == "NOT_A_FILE"
            or "NOT_A_FILE" in json.dumps(finding, ensure_ascii=False)
        ]
        self.assertEqual([], not_a_file)
        by_slug = {row["slug"]: row for row in result["records"]}
        if "night-lf03-validation-r5" in by_slug:
            row = by_slug["night-lf03-validation-r5"]
            self.assertEqual("local_dir", row["verification_kind"])
            self.assertTrue(Path(row["target"]).is_dir())
            self.assertNotIn("（", row["target"])
            self.assertNotIn("NOT_A_FILE", row["reason_code"] or "")
        for slug in ("night-post-0547", "night-post-0603", "night-post-0618"):
            if slug in by_slug:
                self.assertNotEqual("NOT_A_FILE", by_slug[slug]["reason_code"] or "")

    def test_next_day_deadline_parsing_and_fallback(self):
        # 2026-12-22 22:26:29.753 Asia/Shanghai 派发，到次日 07:00。
        dispatched_ms = 1797949589753
        raw = "夜间格式学习到次日 07:00 截止；单格式每 2 小时无进展转下一个并记录缺口"
        seconds = dispatch_ledger.parse_deadline_seconds(raw, dispatched_ms)
        self.assertAlmostEqual(30810.247, seconds, places=3)
        record = ledger(
            "deadline", str(self.root / "x"), dispatched_at_ms=dispatched_ms,
            timeout_seconds=7200)
        record["wait_timeout_raw"] = raw
        got_seconds, source = dispatch_ledger.record_timeout_seconds(record)
        self.assertAlmostEqual(seconds, got_seconds, places=3)
        self.assertEqual("deadline", source)
        self.assertAlmostEqual(513.5, round(got_seconds / 60.0, 1))
        timeout_at = dispatch_ledger.iso_from_ms(
            dispatched_ms + int(round(got_seconds * 1000)))
        self.assertEqual("2026-12-22T23:00:00+00:00", timeout_at)
        # 新台账 build_record 也按截止时间写入。
        built = dispatch_ledger.build_record(
            "deadline-new", {**FIELDS, "timeout": raw}, "消息", now_ms=dispatched_ms)
        self.assertAlmostEqual(30810.247, built["wait_timeout_seconds"], places=3)
        self.assertEqual("2026-12-22T23:00:00+00:00", built["timeout_at"])

        # 无此类截止时间沿用既有 wait_timeout_seconds / 数字时长。
        old = ledger("old", str(self.root / "x"), dispatched_at_ms=dispatched_ms,
                     timeout_seconds=3600)
        old["wait_timeout_raw"] = "60 分钟"
        self.assertEqual((3600.0, "ledger"),
                         dispatch_ledger.record_timeout_seconds(old))
        self.assertEqual(3600.0,
                         dispatch_ledger.parse_timeout_seconds("60 分钟"))
        # 不支持的次日写法回退既有数字时长，不静默变默认 45 分钟。
        unsupported = ledger("unsupported", str(self.root / "x"),
                             dispatched_at_ms=dispatched_ms, timeout_seconds=7200)
        unsupported["wait_timeout_seconds"] = None
        unsupported["wait_timeout_raw"] = "到次日 25:00 截止；每 2 小时转下一个"
        got, src = dispatch_ledger.record_timeout_seconds(unsupported)
        self.assertEqual(7200.0, got)
        self.assertEqual("ledger", src)
        no_deadline = ledger("no-deadline", str(self.root / "x"),
                             dispatched_at_ms=dispatched_ms, timeout_seconds=900)
        no_deadline["wait_timeout_seconds"] = None
        no_deadline["wait_timeout_raw"] = "尽快完成"
        got, src = dispatch_ledger.record_timeout_seconds(no_deadline)
        self.assertEqual(45 * 60.0, got)
        self.assertEqual("default", src)

    def test_next_day_deadline_nearest_occurrence_across_midnight(self):
        # 本地 2026-12-23 01:32:28.509 派发（UTC 17:32:28.509），「到次日 03:00 截止」
        # 意图是最近一次 03:00（当天凌晨，约 88 分钟后），不是下一日历日、多算 24 小时。
        dispatched_ms = 1797960748509
        raw = "约 80 分钟（到次日 03:00 截止；当前约 01:40，预计 02:45 前交付；到点未见文件即主动检查）。"
        seconds = dispatch_ledger.parse_deadline_seconds(raw, dispatched_ms)
        self.assertIsNotNone(seconds)
        self.assertAlmostEqual(5251.491, seconds, places=3)
        self.assertAlmostEqual(88.0, round(seconds / 60.0, 1), delta=1.0)
        timeout_at = dispatch_ledger.iso_from_ms(
            dispatched_ms + int(round(seconds * 1000)))
        self.assertEqual("2026-12-22T19:00:00+00:00", timeout_at)
        record = ledger(
            "midnight", str(self.root / "x"), dispatched_at_ms=dispatched_ms,
            timeout_seconds=7200)
        record["wait_timeout_raw"] = raw
        got_seconds, source = dispatch_ledger.record_timeout_seconds(record)
        self.assertAlmostEqual(seconds, got_seconds, places=3)
        self.assertEqual("deadline", source)
        built = dispatch_ledger.build_record(
            "midnight-new", {**FIELDS, "timeout": raw}, "消息", now_ms=dispatched_ms)
        self.assertAlmostEqual(seconds, built["wait_timeout_seconds"], places=3)
        self.assertEqual("2026-12-22T19:00:00+00:00", built["timeout_at"])

        # 本地 2026-12-22 23:59 派发（UTC 15:59），「次日 03:00」取下一日 03:00，约 181 分钟。
        late_ms = dispatch_ledger.parse_iso_ms("2026-12-22T15:59:00+00:00")
        late_seconds = dispatch_ledger.parse_deadline_seconds(
            "到次日 03:00 截止", late_ms)
        self.assertAlmostEqual(181 * 60.0, late_seconds, places=3)
        self.assertAlmostEqual(181.0, round(late_seconds / 60.0, 1))
        self.assertEqual(
            "2026-12-22T19:00:00+00:00",
            dispatch_ledger.iso_from_ms(late_ms + int(round(late_seconds * 1000))))

        # 派发本地时刻恰好等于目标 HH:MM 时取下一日（不是 0 或回退）。
        exact_ms = dispatch_ledger.parse_iso_ms("2026-12-22T19:00:00+00:00")
        self.assertAlmostEqual(
            86400.0,
            dispatch_ledger.parse_deadline_seconds("次日 03:00 截止", exact_ms),
            places=3)

        # 文档只推荐「到次日 HH:MM 截止 / 次日 HH:MM 截止」：裸 HH:MM 与
        # 带日期时间均不被识别，回退既有台账秒数 / 数字时长 / 默认逻辑。
        self.assertIsNone(dispatch_ledger.parse_deadline_seconds(
            "03:00 截止", dispatched_ms))
        self.assertIsNone(dispatch_ledger.parse_deadline_seconds(
            "2026-12-23 03:00 截止", dispatched_ms))
        bare = ledger("bare-hhmm", str(self.root / "x"),
                      dispatched_at_ms=dispatched_ms, timeout_seconds=7200)
        bare["wait_timeout_raw"] = "约 80 分钟（03:00 截止）"
        self.assertEqual((7200.0, "ledger"),
                         dispatch_ledger.record_timeout_seconds(bare))
        bare["wait_timeout_seconds"] = None
        self.assertEqual((80 * 60.0, "ledger"),
                         dispatch_ledger.record_timeout_seconds(bare))
        datetime_raw = ledger("datetime-raw", str(self.root / "x"),
                              dispatched_at_ms=dispatched_ms, timeout_seconds=900)
        datetime_raw["wait_timeout_seconds"] = None
        datetime_raw["wait_timeout_raw"] = "2026-12-23 03:00 截止"
        self.assertEqual((45 * 60.0, "default"),
                         dispatch_ledger.record_timeout_seconds(datetime_raw))

    def test_real_packs_dir_scans_read_only_without_traceback(self):
        packs = dispatch_ledger.default_packs_dir()
        if not packs.is_dir():
            self.skipTest(f"真实派发包目录不存在：{packs}")

        ledger_bytes = {
            str(path): path.read_bytes() for path in sorted(packs.glob("*/dispatch.json"))
        }
        alert_state = dispatch_ledger.default_data_dir() / "patrol-alerts.json"
        alert_before = alert_state.read_bytes() if alert_state.is_file() else None

        http_calls = []

        def fake_http(url, **kwargs):
            http_calls.append(url)
            return dispatch_ledger.delivery_verification._result("http", url, "OK")

        with mock.patch.object(dispatch_ledger.delivery_verification,
                               "verify_http", side_effect=fake_http):
            result = dispatch_ledger.scan_packs(
                packs, now_ms=self.now_ms, include_alert=False)
        self.assertEqual(ledger_bytes, {
            str(path): path.read_bytes() for path in sorted(packs.glob("*/dispatch.json"))
        }, "不得修改历史 dispatch.json")
        if alert_before is not None:
            self.assertEqual(alert_before, alert_state.read_bytes(), "不得修改历史告警记录")
        self.assertIn(result["exit_code"], (0, 1))
        self.assertEqual([], result["errors"])
        self.assertGreater(result["scanned"], 0)
        targets = {item["slug"]: item["target"] for item in result["records"]}
        stage10 = targets.get("stage10-official-parity-rework")
        if stage10 is not None:
            self.assertEqual(
                "D:/ws/.data/untracked/_session-a3e1/aaa-skill-sync/uploads/stage10-parity.zip",
                stage10)
        warm = targets.get("warm-2027-production-v4-final")
        if warm is not None:
            expected_local = (
                "D:/ws/.data/untracked/_session-7ee8/planv2-serve/uploads/"
                "xindong_2027_warm_preview_v3_720p.mp4")
            self.assertEqual(expected_local, warm)
            self.assertNotIn("`", warm)
        warm5 = targets.get("warm-2027-production-v5-emotion")
        if warm5 is not None:
            self.assertNotIn("`", warm5)
            self.assertTrue(
                Path(warm5).is_absolute() or warm5.lower().startswith(("http://", "https://")),
                warm5)
        pgc = targets.get("pgc-mcp-query-guide")
        if pgc is not None:
            expected_pgc = (
                "D:/home/demo/Documents/Heartopia/PGC UGC数据看板/mcp/src/worker.js")
            self.assertEqual(expected_pgc, pgc)
            self.assertNotEqual("D:/home/demo/Documents/Heartopia/PGC", pgc)
            if Path(expected_pgc).is_file():
                by_slug = {item["slug"]: item for item in result["records"]}
                record = by_slug["pgc-mcp-query-guide"]
                self.assertEqual("delivered", record["state"])
                self.assertEqual("OK", record["reason_code"])
        by_slug = {item["slug"]: item for item in result["records"]}
        if "a-aaa-ugc-install" in by_slug:
            remote_record = by_slug["a-aaa-ugc-install"]
            self.assertEqual("remote", remote_record["verification_kind"])
            self.assertNotEqual("missing", remote_record["category"])
            self.assertNotEqual("NOT_FOUND", remote_record["reason_code"])
            if remote_record["receipt_present"]:
                self.assertEqual("delivered", remote_record["state"])
                self.assertEqual("RECEIPT_REGISTERED", remote_record["reason_code"])
            else:
                self.assertEqual("manual", remote_record["category"])
                self.assertEqual("MANUAL_VERIFY", remote_record["reason_code"])
        warm6_expected = (
            "D:/ws/.data/untracked/_session-7ee8/planv2-serve/uploads/"
            "xindong_2027_warm_preview_v5_720p.mp4")
        if "warm-2027-production-v6-subcuts" in by_slug:
            self.assertEqual(warm6_expected, by_slug["warm-2027-production-v6-subcuts"]["target"])
            if Path(warm6_expected).exists():
                self.assertEqual("delivered", by_slug["warm-2027-production-v6-subcuts"]["state"])
                self.assertEqual("OK", by_slug["warm-2027-production-v6-subcuts"]["reason_code"])
        stage12_pipeline = (
            "D:/ws/.data/untracked/_session-a3e1/aaa-skill-sync/uploads/"
            "stage12-title-pipeline-test.zip")
        if "stage12-title-pipeline-test" in by_slug:
            self.assertEqual(stage12_pipeline, by_slug["stage12-title-pipeline-test"]["target"])
            if Path(stage12_pipeline).exists():
                self.assertEqual("delivered", by_slug["stage12-title-pipeline-test"]["state"])
                self.assertEqual("OK", by_slug["stage12-title-pipeline-test"]["reason_code"])
        stage12_general = (
            "D:/ws/.data/untracked/_session-a3e1/aaa-skill-sync/uploads/"
            "stage12-title-generalization.zip")
        if "stage12-title-generalization" in by_slug:
            self.assertEqual(stage12_general, by_slug["stage12-title-generalization"]["target"])
            if not Path(stage12_general).exists():
                self.assertEqual("pending", by_slug["stage12-title-generalization"]["state"])
                self.assertEqual("missing", by_slug["stage12-title-generalization"]["category"])
                self.assertEqual("NOT_FOUND", by_slug["stage12-title-generalization"]["reason_code"])
        if "stage9-summer-cover-polish" in by_slug:
            self.assertTrue(
                by_slug["stage9-summer-cover-polish"]["target"].startswith(
                    "http://172.26.234.212:18766/upload/"))
        if "stage16-night-formats" in by_slug:
            stage16 = by_slug["stage16-night-formats"]
            self.assertEqual("local_dir", stage16["verification_kind"])
            self.assertNotIn("（", stage16["target"])
            self.assertIn("uploads", stage16["target"].replace("\\", "/"))
            self.assertEqual("deadline", stage16["timeout_source"])
            self.assertAlmostEqual(514.0, stage16["timeout_minutes"], delta=1.0)
            self.assertEqual("2026-12-22T23:00:00+00:00", stage16["timeout_at"])
            self.assertNotIn("stage16-weekly-scroll.zip", http_calls)
            self.assertIn(stage16["category"], ("missing", "ok", "mismatch"))
            self.assertNotEqual("HTTP_STATUS", stage16["reason_code"])
        if "warm-2027-production-v11-curated" in by_slug:
            v11 = by_slug["warm-2027-production-v11-curated"]
            self.assertEqual("deadline", v11["timeout_source"])
            self.assertAlmostEqual(88.0, v11["timeout_minutes"], delta=1.0)
            self.assertEqual("2026-12-22T19:00:00+00:00", v11["timeout_at"])
            if Path(v11["target"]).is_file():
                self.assertEqual("delivered", v11["state"])
                self.assertEqual("OK", v11["reason_code"])
        if "warm-2027-production-v4-final" in by_slug and Path(warm or "").is_file():
            self.assertEqual("delivered", by_slug["warm-2027-production-v4-final"]["state"])
            self.assertEqual("OK", by_slug["warm-2027-production-v4-final"]["reason_code"])
        if "warm-2027-production-v5-emotion" in by_slug and warm5 and Path(warm5).is_file():
            self.assertEqual("delivered", by_slug["warm-2027-production-v5-emotion"]["state"])
            self.assertEqual("OK", by_slug["warm-2027-production-v5-emotion"]["reason_code"])
        for target in targets.values():
            self.assertNotIn("（", target or "")

    def test_space_path_ledger_normalizes_to_full_local_target(self):
        spaced_dir = self.root / "PGC UGC数据看板" / "mcp src"
        spaced_dir.mkdir(parents=True)
        target = spaced_dir / "worker file.js"
        target.write_bytes(b"console.log('ok')\n")
        raw = f"本机 `{target}`、打包产物 `mcp/publish/index.js`；回执。"
        path = make_pack(self.packs, "space-path", ledger(
            "space-path", str(spaced_dir), raw_target=raw, kind="local",
            dispatched_at_ms=self.now_ms - 60_000))
        before = path.read_bytes()
        result = dispatch_ledger.scan_packs(self.packs, now_ms=self.now_ms)
        self.assertEqual(0, result["exit_code"])
        self.assertEqual([], result["errors"])
        record = result["records"][0]
        self.assertEqual(str(target), record["target"])
        self.assertEqual("delivered", record["state"])
        self.assertEqual(before, path.read_bytes(), "不得修改历史台账文件")

    def test_corrupt_ledger_reports_error_not_silent(self):
        pack = self.packs / "broken"
        pack.mkdir()
        (pack / "dispatch.md").write_text("x", encoding="utf-8")
        (pack / "dispatch.json").write_text("{bad json", encoding="utf-8")
        result = dispatch_ledger.scan_packs(self.packs, now_ms=self.now_ms)
        self.assertEqual(2, result["exit_code"])
        self.assertEqual(1, len(result["errors"]))
        self.assertIn("broken", result["errors"][0]["slug"])

    def test_alert_check_reuses_patrol_alert_cooldown_without_writing(self):
        make_pack(self.packs, "overdue", ledger(
            "overdue", str(self.root / "不存在.txt"),
            dispatched_at_ms=self.now_ms - 3600_000, timeout_seconds=900))
        state = self.root / "alerts.json"
        result = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, alert_state_file=state)
        self.assertFalse(state.exists())
        alert = result["findings"][0]["alert"]
        self.assertEqual("notify", alert["decision"])
        patrol_alert.atomic_write_state(state, {
            "version": 1,
            "alerts": {alert["key"]: {
                "fingerprint": alert["fingerprint"],
                "last_notified_at": dispatch_ledger.iso_from_ms(self.now_ms - 60_000),
            }},
        })
        again = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, alert_state_file=state)
        self.assertEqual("silence", again["findings"][0]["alert"]["decision"])

    def test_alert_identity_uses_canonical_key_and_pipeline_fingerprint(self):
        slug = "sample-pack"
        target = str(self.root / "不存在.txt")
        make_pack(self.packs, slug, ledger(
            slug, target, dispatched_at_ms=self.now_ms - 7200_000,
            timeout_seconds=5400))
        state = self.root / "alerts.json"
        result = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, alert_state_file=state)
        alert = result["findings"][0]["alert"]
        self.assertEqual(f"dispatch-pack:{slug}", alert["key"])
        self.assertEqual(
            f"overdue_no_receipt|missing|NOT_FOUND|{target}|90.0",
            alert["fingerprint"])
        self.assertNotIn("timeout=", alert["fingerprint"])
        self.assertIsNone(alert["stored_fingerprint"])

    def test_corrupt_alert_state_is_error(self):
        make_pack(self.packs, "overdue", ledger(
            "overdue", str(self.root / "不存在.txt"),
            dispatched_at_ms=self.now_ms - 3600_000, timeout_seconds=900))
        state = self.root / "alerts.json"
        state.write_text("{bad", encoding="utf-8")
        result = dispatch_ledger.scan_packs(
            self.packs, now_ms=self.now_ms, alert_state_file=state)
        self.assertEqual(2, result["exit_code"])
        self.assertTrue(any("告警状态文件" in item["reason"] for item in result["errors"]))
        self.assertEqual("{bad", state.read_text(encoding="utf-8"))


class CheckDispatchPacksCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.packs = self.root / "packs"
        self.packs.mkdir()
        self.now_ms = 1_700_000_000_000

    def run_cli(self, *args):
        proc = subprocess.run(
            [sys.executable, str(TOOLS / "check_dispatch_packs.py"), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60)
        return proc.returncode, proc.stdout, proc.stderr

    def test_cli_json_and_human_exit_codes(self):
        make_pack(self.packs, "overdue", ledger(
            "overdue", str(self.root / "不存在.txt"),
            dispatched_at_ms=self.now_ms - 3600_000, timeout_seconds=900))
        now = dispatch_ledger.iso_from_ms(self.now_ms)
        code, out, err = self.run_cli(
            "--packs-dir", str(self.packs), "--now", now, "--no-alert", "--json")
        self.assertEqual(1, code, err)
        payload = json.loads(out)
        self.assertEqual(1, payload["summary"]["overdue_no_receipt"])
        self.assertEqual("missing", payload["findings"][0]["category"])

        code, out, err = self.run_cli(
            "--packs-dir", str(self.packs), "--now", now, "--no-alert")
        self.assertEqual(1, code, err)
        self.assertIn("OVERDUE_NO_RECEIPT overdue", out)
        self.assertTrue(out.strip().splitlines()[-1].startswith("合计："))

    def test_empty_and_missing_dir_exits_zero_and_bad_args_exit_two(self):
        code, out, _ = self.run_cli("--packs-dir", str(self.root / "none"), "--json")
        self.assertEqual(0, code)
        self.assertEqual(0, json.loads(out)["scanned"])
        code, _, err = self.run_cli("--now", "not-a-time")
        self.assertEqual(2, code)
        self.assertIn("--now", err)
        code, _, err = self.run_cli("--default-timeout-minutes", "0")
        self.assertEqual(2, code)
        self.assertIn("必须大于 0", err)

    def test_cli_with_chinese_comment_target_does_not_traceback(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        dead_port = sock.getsockname()[1]
        sock.close()
        raw = (f"http://127.0.0.1:{dead_port}/upload/stage10-parity.zip"
               "（母机收件落点为 D:/out/stage10-parity.zip）")
        make_pack(self.packs, "cn-comment", ledger(
            "cn-comment", f"http://127.0.0.1:{dead_port}/upload/stage10-parity.zip（母机收件落点为",
            raw_target=raw, kind="http", dispatched_at_ms=self.now_ms - 3600_000,
            timeout_seconds=900))
        now = dispatch_ledger.iso_from_ms(self.now_ms)
        code, out, err = self.run_cli(
            "--packs-dir", str(self.packs), "--now", now, "--no-alert",
            "--json")
        self.assertEqual(1, code, err)
        self.assertNotIn("Traceback", out + err)
        payload = json.loads(out)
        self.assertEqual([], payload["errors"])
        self.assertEqual(f"http://127.0.0.1:{dead_port}/upload/stage10-parity.zip",
                         payload["records"][0]["target"])

    def test_cli_is_read_only(self):
        path = make_pack(self.packs, "overdue", ledger(
            "overdue", str(self.root / "不存在.txt"),
            dispatched_at_ms=self.now_ms - 3600_000, timeout_seconds=900))
        before = path.read_bytes()
        now = dispatch_ledger.iso_from_ms(self.now_ms)
        state = self.root / "alerts.json"
        self.run_cli("--packs-dir", str(self.packs), "--now", now,
                     "--alert-state-file", str(state), "--json")
        self.assertEqual(before, path.read_bytes())
        self.assertFalse(state.exists())


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    unittest.main(verbosity=2)

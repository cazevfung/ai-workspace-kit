#!/usr/bin/env python
"""交付核验工具用例（PRD-001 v0.28 §25 / AW-243）。

覆盖：
- 本地路径：通过（存在 / 字节数 / SHA-256）、文件不存在、大小不符、哈希不符；只读不改文件；
- HTTP URL：GET 200 通过（长度 / 哈希 / 内容包含）、HTTP 404、长度不符、哈希不符、内容不符、
  连接不可达（reason_code=UNREACHABLE，与内容/状态不符分开）；
- CLI：成功退出 0、核验失败退出 1 并输出结构化 JSON、参数错误退出 2；
  指向不存在的本地路径 / 404 URL 非零退出并点名落点、期望与实际原因。
"""
import hashlib
import http.server
import json
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import delivery_verification
import verify_delivery


class Handler(http.server.BaseHTTPRequestHandler):
    BODY = b"warm script v5 OK\n"
    ALT = b"not the expected body\n"

    def do_GET(self):
        if self.path in ("/ok", "/%E4%B8%AD%E6%96%87", "/a%20b"):
            self.send_response(200)
            self.send_header("Content-Length", str(len(self.BODY)))
            self.end_headers()
            self.wfile.write(self.BODY)
        elif self.path == "/alt":
            self.send_response(200)
            self.send_header("Content-Length", str(len(self.ALT)))
            self.end_headers()
            self.wfile.write(self.ALT)
        else:
            self.send_response(404)
            self.send_header("Content-Length", "9")
            self.end_headers()
            self.wfile.write(b"not found")

    def log_message(self, format, *args):
        return


class VerifyDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.file = self.root / "成片.txt"
        self.data = b"final video v6"
        self.file.write_bytes(self.data)
        self.digest = hashlib.sha256(self.data).hexdigest()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.port}"
        self.http_body = Handler.BODY
        self.http_sha = hashlib.sha256(self.http_body).hexdigest()

    def run_cli(self, *args):
        proc = subprocess.run(
            [sys.executable, str(TOOLS / "verify_delivery.py"), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        return proc.returncode, proc.stdout, proc.stderr

    def test_local_pass_checks_existence_size_and_sha256(self):
        before = self.file.read_bytes()
        code, out, err = self.run_cli(
            "--path", str(self.file), "--expect-size", str(len(self.data)),
            "--expect-sha256", self.digest,
        )
        self.assertEqual(0, code, err)
        result = json.loads(out)
        self.assertTrue(result["ok"])
        self.assertEqual("local", result["kind"])
        self.assertEqual("OK", result["reason_code"])
        self.assertEqual(len(self.data), result["actual"]["size"])
        self.assertEqual(self.digest, result["actual"]["sha256"])
        self.assertTrue(any(check["name"] == "sha256" and check["ok"] for check in result["checks"]))
        self.assertEqual(before, self.file.read_bytes(), "核验工具不得修改文件")
        self.assertEqual(before, self.file.read_bytes())

    def test_local_missing_size_mismatch_and_hash_mismatch_fail_with_reasons(self):
        code, out, _ = self.run_cli("--path", str(self.root / "missing.txt"))
        result = json.loads(out)
        self.assertEqual(1, code)
        self.assertFalse(result["ok"])
        self.assertEqual("NOT_FOUND", result["reason_code"])
        self.assertIn("missing.txt", result["message"])

        code, out, _ = self.run_cli("--path", str(self.file), "--expect-size", "999")
        result = json.loads(out)
        self.assertEqual(1, code)
        self.assertEqual("SIZE_MISMATCH", result["reason_code"])
        self.assertIn("期望 999", result["message"])
        self.assertIn(str(len(self.data)), result["message"])

        code, out, _ = self.run_cli("--path", str(self.file), "--expect-sha256", "0" * 64)
        result = json.loads(out)
        self.assertEqual(1, code)
        self.assertEqual("HASH_MISMATCH", result["reason_code"])
        self.assertIn("期望 sha256", result["message"])
        self.assertEqual(self.digest, result["actual"]["sha256"])

    def test_extract_absolute_target_strips_markdown_and_quotes(self):
        url = "http://172.26.234.212:8765/upload/xindong_2027_warm_preview_v3_720p.mp4"
        wrapped = (
            f"`{url}`（落盘 `D:/ws/out/warm.mp4`）"
        )
        self.assertEqual(url, delivery_verification.extract_absolute_target(wrapped))
        self.assertEqual(
            "D:/ws/out/warm.mp4",
            delivery_verification.extract_local_target(wrapped))
        for wrap in ("`{}", "'{}'", '"{}"', "“{}”", "‘{}’", "<{}>"):
            text = wrap.format(url)
            self.assertEqual(url, delivery_verification.extract_absolute_target(text), text)
            local = wrap.format("D:/ws/out/成片.mp4")
            self.assertEqual("D:/ws/out/成片.mp4",
                             delivery_verification.extract_absolute_target(local), local)
        self.assertEqual(
            url,
            delivery_verification.extract_absolute_target(
                f"`{url}`（落盘 `D:/ws/out/warm.mp4`）、`http://x/y.md`"))

    def test_extract_absolute_target_keeps_spaces_in_wrapped_local_paths(self):
        path = (
            "D:/home/demo/Documents/Heartopia/PGC UGC数据看板/"
            "mcp/src/worker.js"
        )
        pgc_raw = (
            f"本机 `{path}`、打包产物 `mcp/publish/index.js`、skill 真源 "
            "`D:/skill-studio/cindy-skills/skills/heartopia-video-data/SKILL.md` "
            "与证据报告 `D:/skill-studio/reports/pgc-data-query-guide-evidence.md`；"
            "回执同时贴实跑命令输出。"
        )
        self.assertEqual(path, delivery_verification.extract_absolute_target(pgc_raw))
        self.assertEqual(path, delivery_verification.extract_local_target(pgc_raw))
        for wrap in ("`{}`", "'{}'", '"{}"', "“{}”", "‘{}’", "<{}>"):
            text = wrap.format(path)
            self.assertEqual(path, delivery_verification.extract_absolute_target(text), text)
            self.assertEqual(path, delivery_verification.extract_local_target(text), text)
        # 普通命令的反引号 token 整体不是绝对路径/URL，不能当落点；取后面真正的路径。
        with_command = (
            "运行 `python {{WORKSPACE}}/tools/verify_delivery.py --path D:/out/a.mp4` "
            f"后交付 `{path}`"
        )
        self.assertEqual(path, delivery_verification.extract_absolute_target(with_command))

    def test_extract_absolute_target_keeps_unwrapped_local_space_path_boundaries(self):
        path = (
            "D:/home/demo/Documents/Heartopia/PGC UGC数据看板/"
            "mcp/src/worker.js"
        )
        for text in (
            f"交付落点：{path}，后续中文说明",
            f"交付落点：{path}、打包产物 mcp/publish/index.js",
            f"交付落点：{path}；后续说明",
            f"交付落点：{path}（说明）",
            f"交付落点：{path}\n后续说明",
            f"交付落点：{path}。",
        ):
            self.assertEqual(path, delivery_verification.extract_absolute_target(text), text)
        self.assertEqual(
            "http://example.com/a.zip",
            delivery_verification.extract_absolute_target(
                "http://example.com/a.zip（中文注释）"))

    def test_render_injection_prefers_declared_local_path_hint(self):
        info = {"path": "delivery-verification.md", "fields": {
            "target": "`http://172.26.234.212:8765/upload/a.mp4`（落盘 `D:/ws/out/a.mp4`）",
            "method": "协调方用 `python {{WORKSPACE}}/tools/verify_delivery.py --path D:/ws/out/a.mp4` 核存在/字节数/SHA-256",
            "failure": "重传并回报", "timeout": "45 分钟",
            "timeout_check": "查文件与上传目录", "escalation": "催办并通知用户",
            "long_check": "cindy_scheduler 每小时检查",
        }}
        text = "\n".join(delivery_verification.render_injection(info))
        hint_line = [line for line in text.splitlines() if line.startswith("交付核验命令提示：")]
        self.assertEqual(
            ['交付核验命令提示：python {{WORKSPACE}}/tools/verify_delivery.py --path "D:/ws/out/a.mp4"'],
            hint_line)

    def test_resolve_local_landing_from_failure_handling_and_machine_landing(self):
        warm_local = "D:/ws/.data/untracked/_session-7ee8/planv2-serve/uploads/a.mp4"
        warm_target = (
            "`http://172.26.234.212:8765/upload/a.mp4`（落盘 "
            f"`{warm_local}`）、`http://172.26.234.212:8765/upload/a_notes.md`"
        )
        self.assertEqual(
            warm_local,
            delivery_verification.resolve_declared_local_target(
                "协调方用 verify_delivery.py 核存在/字节数/SHA-256",
                warm_target,
                "PUT 错误、bytes 不符或落盘核验失败时重传；GET /upload/ 返回404属服务器设计，"
                "以 PUT 返回 JSON 与协调方落盘为准。",
            ),
        )
        stage12_local = "D:/ws/.data/untracked/_session-a3e1/aaa-skill-sync/uploads/stage12.zip"
        stage12_target = (
            "http://172.26.234.212:18766/upload/stage12.zip（母机收件落点为 "
            f"{stage12_local}）"
        )
        self.assertEqual(
            stage12_local,
            delivery_verification.resolve_declared_local_target(
                "母机用 verify_delivery.py 核对 uploads 落点文件存在、字节数与回执一致并核对 SHA-256",
                stage12_target,
                "",
            ),
        )
        # 显式 --path 始终最高优先，不被 raw_target 标记路径覆盖。
        self.assertEqual(
            "D:/out/explicit.mp4",
            delivery_verification.resolve_declared_local_target(
                "verify_delivery.py --path D:/out/explicit.mp4 核验；失败时以本地落盘为准",
                stage12_target,
                "",
            ),
        )
        # 纯 URL 没有本地收件标记，即使 failure 写 404 属设计也不能改成 --path。
        self.assertIsNone(delivery_verification.resolve_declared_local_target(
            "母机对上述 URL 执行 HTTP GET，期望状态 200，并核对响应字节数",
            "http://172.26.234.212:18766/upload/stage9-summer-cover.zip 与 "
            "http://172.26.234.212:18766/upload/heartopia-community-graphics.zip",
            "404/长度不符/缺文件时按原 URL 重传并在回执写明新的字节数与 sha256，母机重新核验",
        ))

    def test_render_injection_uses_path_hint_for_declared_local_landing(self):
        info = {"path": "delivery-verification.md", "fields": {
            "target": (
                "`http://172.26.234.212:8765/upload/a.mp4`（落盘 "
                "`D:/ws/out/a.mp4`）"
            ),
            "method": "协调方用 verify_delivery.py 核存在/字节数/SHA-256",
            "failure": "GET /upload/ 返回404属服务器设计，以 PUT 返回 JSON 与协调方落盘为准",
            "timeout": "45 分钟",
            "timeout_check": "查文件与上传目录", "escalation": "催办并通知用户",
            "long_check": "cindy_scheduler 每小时检查",
        }}
        text = "\n".join(delivery_verification.render_injection(info))
        hint_line = [line for line in text.splitlines() if line.startswith("交付核验命令提示：")]
        self.assertEqual(
            ['交付核验命令提示：python {{WORKSPACE}}/tools/verify_delivery.py --path "D:/ws/out/a.mp4"'],
            hint_line)

    def test_remote_manual_declaration_from_real_materials_targets_and_local_marker_priority(self):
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
        for slug, (raw, method, failure) in real.items():
            self.assertTrue(
                delivery_verification.is_remote_manual_verification(method, raw, failure), slug)
            target = delivery_verification.extract_absolute_target(raw) or ""
            self.assertNotEqual("/会话与技能绑定", target, slug)
            self.assertNotIn("本轮记录与相关代码/测试", target, slug)
        # 显式本地收件落点 / 收件目录优先于远端 / 父会话声明，保持 local / local_dir。
        self.assertFalse(delivery_verification.is_remote_manual_verification(
            "父会话核对；核对本地收件文件存在、字节数与 SHA-256",
            "A-AAA 远端 D:/heartopia-materials/REPORT.md；"
            "母机收件落点为 `D:/out/成片.zip`",
            "回报父会话并重传"))
        self.assertFalse(delivery_verification.is_remote_manual_verification(
            "父会话核对；逐一核对目录下 zip 存在、字节数与 SHA-256",
            "A-AAA 远端说明；母机收件目录为 `D:/out/uploads/`，预期 `A.zip`",
            "回报父会话并重传"))

    def test_chinese_slash_phrase_and_path_description_are_not_local_targets(self):
        raw = (
            "A-AAA 本机的伙伴配置/会话与技能绑定；A-AAA 的 D:/heartopia-materials "
            "相关文档/报告（如需）；父会话回执。"
        )
        self.assertEqual("D:/heartopia-materials",
                         delivery_verification.extract_absolute_target(raw))
        for text in ("伙伴配置/会话与技能绑定", "原群 thread 的 bot 预览/确认回复、父会话回执"):
            self.assertIsNone(delivery_verification.extract_absolute_target(text), text)
        raw_desc = (
            "A-AAA 远端 D:/heartopia-materials/REPORT.md 本轮记录与相关代码/测试；"
            "父会话回执"
        )
        self.assertEqual("D:/heartopia-materials/REPORT.md",
                         delivery_verification.extract_absolute_target(raw_desc))
        self.assertEqual("D:/heartopia-materials/REPORT.md",
                         delivery_verification.extract_local_target(raw_desc))
        # 反引号包裹的含空格路径与未包裹的 ASCII 空格路径保持 R-049 行为。
        self.assertEqual("D:/out/成片 终版.mp4",
                         delivery_verification.extract_absolute_target(
                             "落盘 `D:/out/成片 终版.mp4`"))
        self.assertEqual(
            "D:/home/demo/PGC UGC看板/mcp/src/worker.js",
            delivery_verification.extract_absolute_target(
                "交付落点 D:/home/demo/PGC UGC看板/mcp/src/worker.js"))

    def test_remote_manual_verification_detection_and_boundaries(self):
        remote_raw = "`C:\\Users\\XD\\xdt`（若 C 盘空间不足则改为远端选定盘）"
        self.assertTrue(delivery_verification.is_remote_manual_verification(
            "远端回执给出仓库绝对路径、安装日志；协调侧核对远端回执与路径",
            remote_raw, "协调侧核对后通知用户补登录或权限，再重发续做"))
        self.assertTrue(delivery_verification.is_remote_manual_verification(
            "远端核对产物", "D:/remote-only/out.mp4", ""))
        # 普通本地路径无远端声明仍是本地核验。
        self.assertFalse(delivery_verification.is_remote_manual_verification(
            "本地文件存在、字节数与 SHA-256 核对", "D:/out/成片.txt", ""))
        # 纯 URL 即使声明远端回执/核对也不改成本地或 remote。
        self.assertFalse(delivery_verification.is_remote_manual_verification(
            "远端回执核对", "http://example.com/a.zip", ""))
        # R-050 本地收件落点标注优先，保持 local。
        self.assertFalse(delivery_verification.is_remote_manual_verification(
            "远端回执核对；本地落盘为准",
            "http://example.com/a.zip（落盘 `D:/out/a.zip`）", ""))
        self.assertFalse(delivery_verification.is_remote_manual_verification(
            "远端回执核对", "D:/out/a.zip（母机收件落点为 D:/out/a.zip）", ""))

    def test_render_injection_remote_hint_uses_receipt_registration(self):
        info = {"path": "delivery-verification.md", "fields": {
            "target": "`C:\\Users\\XD\\xdt`（远端选定盘）",
            "method": "远端回执给出仓库绝对路径；协调侧核对远端回执与路径",
            "failure": "回报阻塞原因并重发续做", "timeout": "120 分钟",
            "timeout_check": "查远端会话状态与队列", "escalation": "催办并通知用户",
            "long_check": "cindy_scheduler 每小时检查",
        }}
        text = "\n".join(delivery_verification.render_injection(info))
        hint_line = [line for line in text.splitlines() if line.startswith("交付核验命令提示：")]
        self.assertEqual(1, len(hint_line))
        self.assertIn("远端/人工核验", hint_line[0])
        self.assertIn("record_dispatch_receipt.py", hint_line[0])
        self.assertNotIn("verify_delivery.py --path", hint_line[0])

    def test_multi_file_local_dir_detection_and_boundaries(self):
        raw = (
            "http://172.26.234.212:18766/upload/a.zip、"
            "http://172.26.234.212:18766/upload/b.zip（母机收件目录为 "
            "D:/ws/.data/untracked/_session-x/uploads/）"
        )
        method = (
            "母机用 verify_delivery.py --path 逐一核对母机 uploads 目录下上述 zip "
            "存在、字节数与回执一致并核对 SHA-256"
        )
        spec = delivery_verification.resolve_declared_local_dir_targets(
            method, raw, "缺文件时按原 URL 重传并回执新字节数与 sha256")
        self.assertIsNotNone(spec)
        self.assertEqual(
            "D:/ws/.data/untracked/_session-x/uploads", spec["directory"])
        self.assertEqual(["a.zip", "b.zip"], [item["name"] for item in spec["files"]])
        self.assertEqual(
            "D:/ws/.data/untracked/_session-x/uploads/a.zip",
            spec["files"][0]["path"])
        # 显式 --path 绝对路径仍最高优先，不进入多文件目录分支。
        self.assertIsNone(delivery_verification.resolve_declared_local_dir_targets(
            "verify_delivery.py --path D:/out/only.zip 逐一核对", raw, ""))
        # 单文件母机收件落点保持 R-050 单文件行为。
        self.assertIsNone(delivery_verification.resolve_declared_local_dir_targets(
            "母机用 verify_delivery.py 核对 uploads 落点文件存在、字节数与回执一致并核对 SHA-256",
            "http://172.26.234.212:18766/upload/a.zip（母机收件落点为 D:/out/a.zip）", ""))
        # 纯 URL 无母机收件目录不进入多文件目录分支。
        self.assertIsNone(delivery_verification.resolve_declared_local_dir_targets(
            "母机对上述 URL 执行 HTTP GET，期望状态 200 并核对响应字节数",
            "http://172.26.234.212:18766/upload/a.zip 与 http://172.26.234.212:18766/upload/b.zip",
            ""))
        # 单个 URL + 目录标记不算多文件目录交付。
        self.assertIsNone(delivery_verification.resolve_declared_local_dir_targets(
            method,
            "http://172.26.234.212:18766/upload/a.zip（母机收件目录为 D:/out/uploads/）", ""))

    def test_text_expected_filenames_directory_detection_and_boundaries(self):
        raw_single = (
            "`D:/ws/out/uploads/`（母机收件目录，预期 `LF03_validation_v4.zip`；"
            "预览 http://172.26.148.100:8799/；如仅本地落盘须回执绝对路径+清单）"
        )
        method = "核对目录下 zip 存在；按回执核字节数与 SHA-256"
        spec = delivery_verification.resolve_declared_local_dir_targets(
            method, raw_single, "缺文件时回报并重传")
        self.assertIsNotNone(spec)
        self.assertEqual("local_dir", spec["kind"])
        self.assertEqual("D:/ws/out/uploads", spec["directory"])
        self.assertEqual(["LF03_validation_v4.zip"], spec["expected_names"])
        self.assertEqual(
            "D:/ws/out/uploads/LF03_validation_v4.zip",
            spec["files"][0]["path"])

        raw_multi = (
            "`D:/out/uploads/`（收件目录，预期 “A_验证.zip” 与 'B-2.zip'；"
            "预览 http://example.invalid/）"
        )
        multi = delivery_verification.resolve_declared_local_dir_targets(
            "", raw_multi, "")
        self.assertIsNotNone(multi)
        self.assertEqual(["A_验证.zip", "B-2.zip"], multi["expected_names"])
        self.assertEqual(
            ["D:/out/uploads/A_验证.zip", "D:/out/uploads/B-2.zip"],
            [item["path"] for item in multi["files"]])

        raw_bare = "母机收件目录为 `D:/out/uploads`，预期 A.zip、B.zip"
        bare = delivery_verification.resolve_declared_local_dir_targets(
            "", raw_bare, "")
        self.assertIsNotNone(bare)
        self.assertEqual(["A.zip", "B.zip"], bare["expected_names"])

        # 自定文件名目录包不丢成普通 local 文件、也不当已通过；预期清单为空。
        raw_custom = (
            "`D:/out/uploads/`（母机收件目录；新验证 zip 文件名自定并回执；"
            "预览 http://example.invalid/）"
        )
        custom = delivery_verification.resolve_declared_local_dir_targets(
            "核对落点文件存在、字节数与 SHA-256", raw_custom, "回报并重传")
        self.assertIsNotNone(custom)
        self.assertEqual("local_dir", custom["kind"])
        self.assertEqual([], custom["expected_names"])
        self.assertEqual([], custom["files"])

        # 既有边界保持：显式 --path、单文件母机收件落点、单 URL + 目录标记不进入。
        self.assertIsNone(delivery_verification.resolve_declared_local_dir_targets(
            "verify_delivery.py --path D:/out/only.zip 逐一核对", raw_single, ""))
        self.assertIsNone(delivery_verification.resolve_declared_local_dir_targets(
            "核对本地文件存在、字节数与 SHA-256",
            "D:/out/a.zip（母机收件落点为 D:/out/a.zip）", ""))
        self.assertIsNone(delivery_verification.resolve_declared_local_dir_targets(
            "核对本地文件存在", "D:/out/a.zip（落盘 D:/out/a.zip）", ""))
        self.assertIsNone(delivery_verification.resolve_declared_local_dir_targets(
            "母机用 verify_delivery.py 核对 uploads 落点文件存在、字节数与回执一致并核对 SHA-256",
            "http://172.26.234.212:18766/upload/a.zip（母机收件目录为 D:/out/uploads/）", ""))

    def test_verify_local_dir_requires_every_expected_file(self):
        uploads = self.root / "uploads"
        uploads.mkdir()
        (uploads / "a.zip").write_bytes(b"aaa")
        expected = [
            {"name": "a.zip", "path": str(uploads / "a.zip")},
            {"name": "b.zip", "path": str(uploads / "b.zip")},
        ]
        # 目录存在但文件缺失不得判 OK，且点名缺哪个文件。
        result = delivery_verification.verify_local_dir(str(uploads), expected)
        self.assertFalse(result["ok"])
        self.assertEqual("local_dir", result["kind"])
        self.assertEqual("NOT_FOUND", result["reason_code"])
        self.assertIn("b.zip", result["message"])
        self.assertNotIn("a.zip、", result["message"].replace("a.zip、b.zip", ""))
        self.assertEqual(["b.zip"], result["actual"]["missing"])
        # 全部齐全为 OK。
        (uploads / "b.zip").write_bytes(b"bbb")
        ok = delivery_verification.verify_local_dir(str(uploads), expected)
        self.assertTrue(ok["ok"])
        self.assertEqual("OK", ok["reason_code"])
        self.assertEqual([], ok["actual"]["missing"])
        # 大小或哈希不符如实失败。
        bad_size = delivery_verification.verify_local_dir(
            str(uploads), expected, expect_size=2)
        self.assertEqual("SIZE_MISMATCH", bad_size["reason_code"])
        bad_hash = delivery_verification.verify_local_dir(
            str(uploads), expected, expect_sha256="0" * 64)
        self.assertEqual("HASH_MISMATCH", bad_hash["reason_code"])
        # 目录本身不存在也只报预期文件缺失，不判 OK。
        empty = self.root / "no-such-dir"
        empty_expected = [
            {"name": "a.zip", "path": str(empty / "a.zip")},
            {"name": "b.zip", "path": str(empty / "b.zip")},
        ]
        missing_all = delivery_verification.verify_local_dir(str(empty), empty_expected)
        self.assertEqual("NOT_FOUND", missing_all["reason_code"])
        self.assertEqual(["a.zip", "b.zip"], missing_all["actual"]["missing"])

    def test_http_pass_status_length_hash_and_contains(self):
        code, out, err = self.run_cli(
            "--url", self.base + "/ok", "--expect-status", "200",
            "--expect-length", str(len(self.http_body)),
            "--expect-sha256", self.http_sha,
            "--expect-contains", "v5 OK",
        )
        self.assertEqual(0, code, err)
        result = json.loads(out)
        self.assertTrue(result["ok"])
        self.assertEqual("http", result["kind"])
        self.assertEqual("OK", result["reason_code"])
        self.assertEqual(200, result["actual"]["status"])
        self.assertEqual(len(self.http_body), result["actual"]["length"])
        self.assertEqual(self.http_sha, result["actual"]["sha256"])

    def test_http_404_unreachable_and_content_mismatch_are_distinguished(self):
        code, out, _ = self.run_cli("--url", self.base + "/missing")
        result = json.loads(out)
        self.assertEqual(1, code)
        self.assertEqual("HTTP_STATUS", result["reason_code"])
        self.assertIn("404", result["message"])
        self.assertIn("期望 200", result["message"])

        code, out, _ = self.run_cli("--url", self.base + "/ok", "--expect-length", "999")
        result = json.loads(out)
        self.assertEqual(1, code)
        self.assertEqual("LENGTH_MISMATCH", result["reason_code"])

        code, out, _ = self.run_cli("--url", self.base + "/ok", "--expect-sha256", "0" * 64)
        result = json.loads(out)
        self.assertEqual(1, code)
        self.assertEqual("HASH_MISMATCH", result["reason_code"])

        code, out, _ = self.run_cli("--url", self.base + "/alt", "--expect-contains", "v5 OK")
        result = json.loads(out)
        self.assertEqual(1, code)
        self.assertEqual("CONTENT_MISMATCH", result["reason_code"])

        # 不可达：拿一个已关闭端口，reason_code 与内容/状态不符分开。
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        dead_port = sock.getsockname()[1]
        sock.close()
        code, out, _ = self.run_cli("--url", f"http://127.0.0.1:{dead_port}/ok", "--timeout", "1")
        result = json.loads(out)
        self.assertEqual(1, code)
        self.assertEqual("UNREACHABLE", result["reason_code"])
        self.assertIn("不可达", result["message"])

    def test_http_non_ascii_path_is_percent_encoded_and_shown_original(self):
        url = self.base + "/中文"
        result = delivery_verification.verify_http(
            url, expect_length=len(self.http_body), timeout=2)
        self.assertTrue(result["ok"], result)
        self.assertEqual(url, result["target"])
        self.assertEqual("OK", result["reason_code"])
        # 已编码 URL 原样保留，不重复编码百分号。
        code, out, err = self.run_cli(
            "--url", self.base + "/a%20b", "--expect-length", str(len(self.http_body)))
        self.assertEqual(0, code, err)
        self.assertTrue(json.loads(out)["ok"])

    def test_malformed_and_non_ascii_host_urls_return_structured_unreachable(self):
        for bad in (
            "http://[::1/x",
            f"{self.base}/a b",
            "http://例え.jp/x",
            "http:///missing-host",
        ):
            result = delivery_verification.verify_http(bad, timeout=0.5)
            self.assertFalse(result["ok"], bad)
            self.assertEqual("UNREACHABLE", result["reason_code"], bad)
            self.assertEqual(bad, result["target"])
            self.assertIn("核验失败", result["message"])
        code, out, err = self.run_cli("--url", "http://[::1/x")
        self.assertEqual(1, code, err)
        self.assertNotIn("Traceback", out + err)
        self.assertEqual("UNREACHABLE", json.loads(out)["reason_code"])

    def test_invalid_arguments_exit_2(self):
        code, out, err = self.run_cli("--path", str(self.file), "--url", self.base + "/ok")
        self.assertEqual(2, code)
        self.assertEqual("", out)
        self.assertIn("必须且只能指定一个", err)
        code, out, err = self.run_cli("--path", str(self.file), "--expect-sha256", "xyz")
        self.assertEqual(2, code)
        self.assertIn("64 位十六进制", err)
        code, out, err = self.run_cli("--url", "ftp://example/x")
        self.assertEqual(1, code)
        self.assertEqual("UNREACHABLE", json.loads(out)["reason_code"])

    def test_positional_target_is_detected(self):
        code, out, err = self.run_cli(str(self.file))
        self.assertEqual(0, code, err)
        self.assertEqual("local", json.loads(out)["kind"])
        code, out, err = self.run_cli(self.base + "/ok")
        self.assertEqual(0, code, err)
        self.assertEqual("http", json.loads(out)["kind"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

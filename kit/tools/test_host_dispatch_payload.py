#!/usr/bin/env python
"""`tools/host_dispatch_payload.py` 的用例（PRD-001 v0.26 §23 / AW-240）。

覆盖主持非工单直接派发包的四类校验与输出契约：

- 合规现场段 + 上下文包（完整 / 迷你 / 无历史声明） + 编排表 / 单任务声明时退出 0，
  stdout 是完整派发包消息，`.data/untracked/dispatch-packs/<slug>/dispatch.md` 落盘；
- 缺 --context、缺上下文包又无无历史声明、缺编排表又无单任务声明、跨机只给本机路径、
  Why 纯指针、slug 非法时非零退出、stdout 零字节、stderr 点名原因，且不落盘；
- 校验口径沿用 `context_pack` / `orchestration`：它们拒绝的坏上下文包、坏无历史声明、
  坏编排表、坏单任务声明，新工具同样拒绝并保持原因可读；
- 既有 `dispatch_payload.py` / `start_ticket.py` 的旧路径不因本工具退化。
"""
import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import host_dispatch_payload

GOOD_PACK = """# 测试上下文包

## 1. 当前任务与用户要求

用户原话：把年会开场片温暖版改到 v6。目标：一次改对。

## 2. 历史时间线与已否方向

- 2026-12-21 v3：节奏拖沓，用户反馈「再温暖一点」→ 已否。

## 3. 正例参考

- 旧稿 v2 的城市空镜节奏可取整体骨架。

## 4. 反例与禁止重复的坑

- 反例：只复制用户原话就派单，新会话不知道 v3/v4 被否原因。

## 5. 权威事实与素材索引

- PRD-001 v0.26 §21–§23（2026-12-22）为准。

## 6. 参考会话索引

| 会话 / 文件 | 看什么（值得借鉴的部分） | 别学什么（已否做法） |
| --- | --- | --- |
| 旧会话 s-1 | 看什么：用户反馈原话 | 别学什么：把四件事塞进一个会话 |

## 7. 边界与不做

- 不做：不改业务项目仓库与全局 skill。

## 8. 开工前复述要求

- 复述会避开的旧坑与要借鉴的正例，再动笔。
"""

MINI_PACK = """# 迷你上下文包

## 1. 当前任务与用户要求

用户原话：按 v2 返工。目标：一次改对。

## 2. 历史时间线与已否方向

- 2026-12-21 v2：被否，用户说「再温暖一点」。

## 4. 反例与禁止重复的坑

- 反例：裸发消息没有上下文包。

## 7. 边界与不做

- 不做：不改业务项目。

## 8. 开工前复述要求

- 动笔前先复述会避开的旧坑与借用正例。
"""

GOOD_CONTEXT = """Why：v5 已按旧指令做完但节奏拖沓，这一单要把开场 15 秒重剪到温暖节奏，否则年会无法交付。
How：只改温暖版剪辑工程，不动原片与其它版本；回执写明改动片段与时长。
What：可播放的温暖版 v6 成片与改动清单，给年会筹备组看；不覆盖冷色版与素材库。
最容易做歪的地方：把旧指令逐条重发而不带上下文包；没写单任务串行声明就直发。
"""

DELIVERY_BLOCK = """## 交付核验

交付落点：D:/out/暖稿v6/成片.mp4
核验方式：本地文件存在、字节数与 SHA-256（哈希）核对
核验失败处理：回报主持并重试/重传，不算完成

## 等待超时兜底

超时时间：15 分钟
超时后主动检查：查任务摘要、队列、上传目录、服务器日志、文件与 HTTP 落点
升级动作：催办并通知用户，必要时标记阻塞
长等待或夜间检查：cindy_scheduler 每 30 分钟定时检查一次，超时点再查
"""

HEADER = [
    "任务编号", "结果包与目标", "输入 / 上下文包或无历史声明",
    "产物落点与写域 / 冲突范围", "依赖", "并行组", "执行设备与会话",
    "回执收件人", "验收标准", "停止 / 失败条件", "状态",
]


def make_table(rows, header=None):
    columns = list(header or HEADER)
    lines = ["# 任务编排表", "", "| " + " | ".join(columns) + " |",
             "| " + " | ".join("---" for _ in columns) + " |"]
    for row in rows:
        cells = [
            row.get("task_id", "T1"), row.get("package", "制作 A 镜头"),
            row.get("input", "context-pack.md"), row.get("scope", "`out/A/`"),
            row.get("deps", "无"), row.get("group", "P1"),
            row.get("resource", "本机 + 新建执行会话"),
            row.get("receipt", "coord-1"), row.get("accept", "逐项核对通过"),
            row.get("stop", "素材缺失即停并报回"), row.get("status", "待派发"),
        ]
        lines.append("| " + " | ".join(str(cell) for cell in cells[:len(columns)]) + " |")
    return "\n".join(lines) + "\n"


class HostDispatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.context = self.root / "context.md"
        self.context.write_text(GOOD_CONTEXT, encoding="utf-8")
        self.pack = self.root / "context-pack.md"
        self.pack.write_text(GOOD_PACK, encoding="utf-8")
        self.mini = self.root / "mini-pack.md"
        self.mini.write_text(MINI_PACK, encoding="utf-8")
        self.table = self.root / "orchestration.md"
        self.table.write_text(make_table([
            {"task_id": "T1", "package": "温暖版 v6 开场重修", "scope": "`out/warm/v6/`"},
            {"task_id": "T2", "package": "冷色版调色", "scope": "`out/cool/v2/`"},
        ]), encoding="utf-8")
        self.delivery = self.root / "delivery.md"
        self.delivery.write_text(DELIVERY_BLOCK, encoding="utf-8")
        self.out = self.root / "packs" / "demo"

    def run_tool(self, *extra):
        args = [sys.executable, str(TOOLS / "host_dispatch_payload.py"), *extra]
        proc = subprocess.run(args, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=60)
        return proc.returncode, proc.stdout, proc.stderr

    def base_args(self, **overrides):
        opts = {
            "--slug": "demo",
            "--context": str(self.context),
            "--context-pack": str(self.pack),
            "--single-task-declaration":
                "单任务串行声明：本单只有一条任务（年会温暖版 v6 返工），无并行依赖，无并行组；该任务串行执行。",
            "--delivery-verification": str(self.delivery),
            "--out": str(self.out),
        }
        opts.update(overrides)
        argv = []
        for key, value in opts.items():
            if value is None:
                continue
            argv.extend([key, value])
        return argv

    def test_valid_single_task_prints_complete_message_and_writes_file(self):
        code, stdout, stderr = self.run_tool(*self.base_args())
        self.assertEqual(0, code, stderr)
        self.assertIn("主持直发派发包：demo", stdout)
        self.assertIn("Why：v5 已按旧指令做完但节奏拖沓", stdout)
        self.assertIn("context_pack_mode：完整上下文包", stdout)
        self.assertIn("orchestration_mode：单任务串行声明", stdout)
        self.assertNotIn("start_ticket.py", stdout)
        written = self.out / "dispatch.md"
        self.assertTrue(written.is_file(), written)
        self.assertEqual(stdout, written.read_text(encoding="utf-8"))
        ledger_path = self.out / "dispatch.json"
        self.assertTrue(ledger_path.is_file(), ledger_path)
        import json
        record = json.loads(ledger_path.read_text(encoding="utf-8"))
        self.assertEqual("demo", record["slug"])
        self.assertEqual(15 * 60, record["wait_timeout_seconds"])
        self.assertEqual("D:/out/暖稿v6/成片.mp4", record["delivery"]["target"])
        self.assertEqual("local", record["delivery"]["kind"])
        self.assertIn("存在", record["delivery"]["verification_method"])

    def test_valid_orchestration_table_selects_task(self):
        argv = self.base_args(**{
            "--context-pack": str(self.pack),
            "--single-task-declaration": None,
            "--orchestration": str(self.table),
            "--task": "T1",
        })
        code, stdout, stderr = self.run_tool(*argv)
        self.assertEqual(0, code, stderr)
        self.assertIn("orchestration_mode：任务编排表", stdout)
        self.assertIn("orchestration_task：T1", stdout)
        self.assertIn("out/warm/v6/", stdout)

    def test_no_history_declaration_passes_and_mini_pack_passes(self):
        argv = self.base_args(**{
            "--context-pack": None,
            "--no-history": None,
            "--no-history-reason": "本次是全新空镜补拍，不引用既往尝试与旧稿。",
        })
        # 用 --flag 形式补上开关（值型参数之外）
        argv = [a for a in argv if a != "--no-history"] + ["--no-history"]
        code, stdout, stderr = self.run_tool(*argv)
        self.assertEqual(0, code, stderr)
        self.assertIn("本单全新、无历史", stdout)
        self.assertIn("不引用既往尝试与旧稿", stdout)

        argv = self.base_args(**{"--context-pack": str(self.mini), "--mini-pack": None})
        argv = [a for a in argv if a != "--mini-pack"] + ["--mini-pack"]
        code, stdout, stderr = self.run_tool(*argv)
        self.assertEqual(0, code, stderr)
        self.assertIn("context_pack_mode：迷你上下文包", stdout)

    def test_missing_context_is_refused_with_zero_stdout_and_no_file(self):
        argv = [a for a in self.base_args() if not a.startswith(str(self.context))]
        argv = [x for x in argv if x != "--context"]
        code, stdout, stderr = self.run_tool(*argv)
        self.assertNotEqual(0, code)
        self.assertEqual("", stdout)
        self.assertIn("--context", stderr)
        self.assertFalse((self.out / "dispatch.md").exists())

    def test_context_missing_required_section_or_pointer_why_is_refused(self):
        bad = self.root / "bad-context.md"
        bad.write_text("Why：见 PRD-001。\nHow：改片。\nWhat：成片。\n最容易做歪的地方：漏了上下文。\n",
                       encoding="utf-8")
        code, stdout, stderr = self.run_tool(*self.base_args(**{"--context": str(bad)}))
        self.assertNotEqual(0, code)
        self.assertEqual("", stdout)
        self.assertIn("Why", stderr)
        bad.write_text("Why：真实原因。\nHow：改片。\nWhat：成片。\n", encoding="utf-8")
        code, stdout, stderr = self.run_tool(*self.base_args(**{"--context": str(bad)}))
        self.assertNotEqual(0, code)
        self.assertEqual("", stdout)
        self.assertIn("最容易做歪的地方", stderr)

    def test_missing_context_pack_without_no_history_is_refused(self):
        argv = [a for a in self.base_args() if a != "--context-pack" and a != str(self.pack)]
        code, stdout, stderr = self.run_tool(*argv)
        self.assertNotEqual(0, code)
        self.assertEqual("", stdout)
        self.assertIn("上下文包", stderr)

    def test_invalid_context_pack_is_refused_like_context_pack_module(self):
        bad = self.root / "bad-pack.md"
        bad.write_text("# 坏包\n\n## 1. 当前任务与用户要求\n\n做一件事。\n", encoding="utf-8")
        code, stdout, stderr = self.run_tool(*self.base_args(**{"--context-pack": str(bad)}))
        self.assertNotEqual(0, code)
        self.assertEqual("", stdout)
        self.assertIn("--context-pack 不合格", stderr)

        empty = self.root / "empty-neg.md"
        empty.write_text(GOOD_PACK.replace(
            "## 4. 反例与禁止重复的坑\n\n- 反例：只复制用户原话就派单，新会话不知道 v3/v4 被否原因。",
            "## 4. 反例与禁止重复的坑\n\n- 无"
        ), encoding="utf-8")
        code, stdout, stderr = self.run_tool(*self.base_args(**{"--context-pack": str(empty)}))
        self.assertNotEqual(0, code)
        self.assertEqual("", stdout)
        self.assertIn("反例与禁止重复的坑", stderr)

    def test_cross_machine_local_path_only_is_refused_and_url_passes(self):
        argv = self.base_args()
        argv = argv + ["--cross-machine"]
        code, stdout, stderr = self.run_tool(*argv)
        self.assertNotEqual(0, code)
        self.assertEqual("", stdout)
        self.assertIn("跨机", stderr)

        argv = self.base_args() + ["--cross-machine", "--context-pack-url", "https://share.example/context.md"]
        code, stdout, stderr = self.run_tool(*argv)
        self.assertEqual(0, code, stderr)
        self.assertIn("context_pack_url：https://share.example/context.md", stdout)

    def test_missing_orchestration_is_refused(self):
        argv = self.base_args(**{"--single-task-declaration": None})
        code, stdout, stderr = self.run_tool(*argv)
        self.assertNotEqual(0, code)
        self.assertEqual("", stdout)
        self.assertIn("编排表", stderr)

    def test_invalid_orchestration_and_single_declaration_are_refused(self):
        overlap = self.root / "overlap.md"
        overlap.write_text(make_table([
            {"task_id": "T1", "scope": "`out/A/`"},
            {"task_id": "T2", "scope": "`out/A/x.png`"},
        ]), encoding="utf-8")
        argv = self.base_args(**{
            "--single-task-declaration": None,
            "--orchestration": str(overlap),
            "--task": "T1",
        })
        code, stdout, stderr = self.run_tool(*argv)
        self.assertNotEqual(0, code)
        self.assertEqual("", stdout)
        self.assertIn("写域/产物重叠", stderr)
        self.assertIn("T1", stderr)

        for bad_decl in ("", "单任务", "只有一条", "单任务串行声明：<结果包名称>"):
            argv = self.base_args(**{"--single-task-declaration": bad_decl})
            if bad_decl == "":
                argv = [x for x in argv if x != "--single-task-declaration" and x != ""]
            code, stdout, stderr = self.run_tool(*argv)
            self.assertNotEqual(0, code, msg=bad_decl)
            self.assertEqual("", stdout)
            self.assertTrue("单任务" in stderr or "single-task-declaration" in stderr, stderr)

    def test_invalid_slug_is_refused(self):
        for bad in ("bad/name", "bad name", "..", ""):
            argv = self.base_args(**{"--slug": bad})
            if bad == "":
                argv = [x for x in argv if x != "--slug" and x != ""]
            code, stdout, stderr = self.run_tool(*argv)
            self.assertNotEqual(0, code, msg=bad)
            self.assertEqual("", stdout)
            self.assertIn("--slug", stderr)

    def test_default_output_path_uses_dispatch_packs_slug_directory(self):
        payload = host_dispatch_payload.build(
            "default-demo", str(self.context),
            context_pack_file=str(self.pack),
            single_task_declaration="单任务串行声明：本单只有一条任务（默认落点校验），无并行依赖，无并行组；该任务串行执行。",
            delivery_verification_file=str(self.delivery),
            data_dir=self.root / ".data",
        )
        expected = self.root / ".data" / "untracked" / "dispatch-packs" / "default-demo" / "dispatch.md"
        self.assertEqual(str(expected), payload["output_path"])
        self.assertTrue(expected.is_file())
        self.assertIn("主持直发派发包：default-demo", payload["message"])


    def test_valid_pack_injects_delivery_verification_and_timeout_block(self):
        code, stdout, stderr = self.run_tool(*self.base_args())
        self.assertEqual(0, code, stderr)
        self.assertIn("--- 交付核验与等待超时兜底（自动注入，不是协调会话手写） ---", stdout)
        self.assertIn(f"delivery_verification_path：{self.delivery}", stdout)
        self.assertIn("delivery_target：D:/out/暖稿v6/成片.mp4", stdout)
        self.assertIn("verification_method：本地文件存在、字节数与 SHA-256", stdout)
        self.assertIn("verification_failure_handling：回报主持并重试/重传", stdout)
        self.assertIn("wait_timeout：15 分钟", stdout)
        self.assertIn("timeout_check：查任务摘要、队列、上传目录、服务器日志、文件与 HTTP 落点", stdout)
        self.assertIn("escalation：催办并通知用户，必要时标记阻塞", stdout)
        self.assertIn("long_wait_or_night_check：cindy_scheduler", stdout)
        self.assertIn("verify_delivery.py --path", stdout)
        self.assertIn("交付核验要求：接收方按交付落点当场核验通过才算交付", stdout)
        self.assertIn("不得无期限等待", stdout)

    def test_missing_delivery_verification_is_refused_zero_stdout_no_file(self):
        argv = [x for x in self.base_args() if x != "--delivery-verification" and x != str(self.delivery)]
        code, stdout, stderr = self.run_tool(*argv)
        self.assertNotEqual(0, code)
        self.assertEqual("", stdout)
        self.assertIn("--delivery-verification", stderr)
        self.assertFalse((self.out / "dispatch.md").exists())
        self.assertFalse((self.out / "dispatch.json").exists())

    def test_delivery_verification_missing_field_or_empty_is_refused(self):
        cases = [
            ("交付落点：D:/out/v6.mp4\n核验方式：存在与字节数\n核验失败处理：回报并重传\n"
             "超时时间：15 分钟\n超时后主动检查：查上传目录与日志\n升级动作：催办并通知用户\n",
             "长等待或夜间检查"),
            (DELIVERY_BLOCK.replace("核验方式：本地文件存在、字节数与 SHA-256（哈希）核对", "核验方式："),
             "核验方式"),
            (DELIVERY_BLOCK.replace("超时时间：15 分钟", "超时时间：无"), "超时时间"),
            (DELIVERY_BLOCK.replace("超时后主动检查：查任务摘要、队列、上传目录、服务器日志、文件与 HTTP 落点",
                                    "超时后主动检查：无"), "超时后主动检查"),
            (DELIVERY_BLOCK.replace("升级动作：催办并通知用户，必要时标记阻塞",
                                    "升级动作：有需要再查"), "升级动作"),
            (DELIVERY_BLOCK.replace("D:/out/暖稿v6/成片.mp4", "<填写落点>"), "裸占位"),
            (DELIVERY_BLOCK.replace("D:/out/暖稿v6/成片.mp4", "已经上传了"), "交付落点"),
            (DELIVERY_BLOCK.replace("超时时间：15 分钟", "超时时间：尽快"), "超时时间"),
        ]
        for text, needle in cases:
            self.delivery.write_text(text, encoding="utf-8")
            code, stdout, stderr = self.run_tool(*self.base_args())
            self.assertNotEqual(0, code, needle)
            self.assertEqual("", stdout, needle)
            self.assertIn(needle, stderr, stderr)
            self.assertFalse((self.out / "dispatch.md").exists(), needle)

    def test_ledger_records_assertions_and_target_session(self):
        self.delivery.write_text(DELIVERY_BLOCK.replace(
            "核验方式：本地文件存在、字节数与 SHA-256（哈希）核对",
            "核验方式：本地文件存在、期望 123 字节与 SHA-256 " + "a" * 64 + " 核对",
        ), encoding="utf-8")
        argv = self.base_args() + [
            "--target-session-id", "sess-downstream", "--session-id", "sess-host"]
        code, stdout, stderr = self.run_tool(*argv)
        self.assertEqual(0, code, stderr)
        import json
        record = json.loads((self.out / "dispatch.json").read_text(encoding="utf-8"))
        self.assertEqual("sess-downstream", record["target_session_id"])
        self.assertEqual("sess-host", record["session_id"])
        self.assertEqual(123, record["delivery"]["expect_size"])
        self.assertEqual("a" * 64, record["delivery"]["expect_sha256"])

    def test_delivery_verification_local_landing_in_failure_injects_path_hint(self):
        self.delivery.write_text(
            "交付落点：`http://192.168.1.20:8765/scripts/a.mp4`（落盘 `D:/out/a.mp4`）\n"
            "核验方式：协调方用 verify_delivery.py 核存在/字节数与 SHA-256\n"
            "核验失败处理：落盘核验失败时重传并回报；GET /upload/ 返回404属服务器设计，以 PUT 返回 JSON 与协调方落盘为准\n"
            "超时时间：45 分钟\n"
            "超时后主动检查：查任务摘要、队列、上传目录与文件\n"
            "升级动作：催办并通知用户，必要时标记阻塞\n"
            "长等待或夜间检查：cindy_scheduler 每小时检查\n",
            encoding="utf-8",
        )
        code, stdout, stderr = self.run_tool(*self.base_args())
        self.assertEqual(0, code, stderr)
        self.assertIn(
            '交付核验命令提示：python {{WORKSPACE}}/tools/verify_delivery.py --path "D:/out/a.mp4"',
            stdout)
        self.assertNotIn("verify_delivery.py --url", stdout)
        import json
        record = json.loads((self.out / "dispatch.json").read_text(encoding="utf-8"))
        self.assertEqual("D:/out/a.mp4", record["delivery"]["target"])
        self.assertEqual("local", record["delivery"]["kind"])

    def test_delivery_verification_http_target_injects_url_verify_hint(self):
        self.delivery.write_text(DELIVERY_BLOCK.replace(
            "D:/out/暖稿v6/成片.mp4", "http://192.168.1.20:8765/scripts/warm_v5.md"
        ), encoding="utf-8")
        code, stdout, stderr = self.run_tool(*self.base_args())
        self.assertEqual(0, code, stderr)
        self.assertIn("http://192.168.1.20:8765/scripts/warm_v5.md", stdout)
        self.assertIn("verify_delivery.py --url", stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)

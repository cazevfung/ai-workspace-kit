#!/usr/bin/env python
"""`tools/host_dispatch_audit.py` 的用例（PRD-001 v0.29 §23/§26 / AW-255）。

夹具全部临时：临时 SQLite 会话库（只造 sessions / messages 两表）与临时
packs 目录（dispatch.json + dispatch.md），时间戳固定，避免随真实时间漂移。
覆盖：

- 合规派发（包在派发窗口内且目标一致）退出 0；
- 无包派发退出 1 且违规字段齐全（reason=NO_DISPATCH_PACK）；
- 包超窗口 / 同窗口包但目标不一致仍算违规；
- 结构化回执、短确认/催办与工单协调派单不计候选；
- `--since-minutes` / `--now` 窗口过滤与 `--workdir` 过滤；
- 缺库/坏库/缺 packs 目录/坏 JSON 退出 2 并点名；
- `--json` 字段完整，兼容 call_tool 嵌套与直接 send_to_session 两种形态。
"""
import contextlib
import datetime
import io
import json
import sqlite3
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import host_dispatch_audit

WORKDIR = "{{WORKSPACE}}"
OTHER_WORKDIR = "%USERPROFILE%/别的项目"
NOW_ISO = "2026-12-23T08:10:00+00:00"
NOW_MS = int(datetime.datetime.fromisoformat(NOW_ISO).timestamp() * 1000)

HOST_SESSION = "a3e183dc-9db8-4103-b782-aab6b90c0dec"
TARGET_REMOTE = (
    "bbab76a1a8833224592ffdd06454bfde990b456f82401105cf33e5b8e30597ef"
    "::a0c86f1c-ebfa-4a5e-92bd-62b1e2ae30e1"
)
TARGET_OTHER = (
    "bbab76a1a8833224592ffdd06454bfde990b456f82401105cf33e5b8e30597ef"
    "::8edc422d-a40e-42f1-9379-de06227b1457"
)
LONG_TASK = (
    "【用户同意推进 → 做 LF01 版式解剖与模板规范 v1（先不做成品图）】"
    "请先读上下文包并复述，按以下清单完成版式规范、模板 spec 与组件库，"
    "交付到 uploads 目录并写清落点与超时检查；完成后回执。"
)

# 2026-12-23 真实误报样本原文（只读 fixture 文本，不改会话库）。
REAL_MECHANISM_REMINDER = (
    "【机制提醒 R-056 已合并 83dd6095af6e】新增的只读审计 tools/host_dispatch_audit.py 发现："
    "你今天 13:37 对 A-AAA 归类会话发「v5 误判校准」、15:04 发「LF01 版式解剖与模板规范 v1」"
    "两笔直接 send_to_session 都没有先用 host_dispatch_payload.py 落派发包，绕开了 R-043。\n\n"
    "请重读 {{WORKSPACE}}/AGENTS.md「主持非工单直接派发包」、docs/无人值守派单.md 与 "
    "docs/跨机执行.md 相关段，并确认：以后所有主持非工单直接 send_to_session——包括继续既有 "
    "A-AAA 会话的新阶段、续做、换方向、返工——都必须先写派发包（四节现场段 "
    "Why/How/What/最容易做歪的地方 + 上下文包 + 编排表或单任务串行声明 + 交付核验与等待超时兜底）"
    "并用 `python {{WORKSPACE}}/tools/host_dispatch_payload.py ...` 校验落盘后再发；无人值守每轮 2.9 "
    "步会跑审计，违规会在结论点名并提醒。当前 LF01 任务不用中止，也不需要补历史派发包，"
    "下一轮新派发起照此执行。\n读完请回一句确认理解。"
)
REAL_CONFIRM_REPLY = (
    "已重读 AGENTS.md「主持非工单直接派发包」、docs/无人值守派单.md（§13/R-056、续做/换方向同建包）"
    "与 docs/跨机执行.md（§12/§13），确认理解：以后所有主持非工单直接 send_to_session——"
    "包括继续既有 A-AAA 会话的新阶段/续做/换方向/返工——都必须先写派发包（四节现场段 "
    "Why/How/What/最容易做歪的地方 + 上下文包/显式无历史 + 编排表或单任务串行声明 + "
    "跨机可读地址/摘要）并跑 python {{WORKSPACE}}/tools/host_dispatch_payload.py 校验落盘 "
    "dispatch.md+dispatch.json，含七字段交付核验与等待超时兜底，再发送；不再裸发。"
    "当前 LF01 任务不中止、不补历史包；下一轮新派发起照此执行。"
)
REAL_AUDIT_REMINDER = (
    "巡检查到你在 2.9 主持直发派发包落盘审计中有 NO_DISPATCH_PACK 违规：07:04 向远端会话直发 "
    "LF01 版式解剖任务、08:36 又向机制调优巡检会话直发说明，都没有对应派发包。以后续做/新阶段/"
    "继续既有远端会话，同样先用 host_dispatch_payload.py 落派发包（四节现场段+上下文包+编排或单行"
    "声明+交付核验与超时兜底）再 send_to_session。本条只提醒，不补包、不改业务任务。"
)
V14_TASK = (
    "【用户同意推进 → 做 warm 视频 v14 修订】先读上下文包，按以下清单改 v14 时间线并重新导出，"
    "交付到 uploads 目录后报字节与 sha。"
)

# 2026-12-23T21:09:27Z 真实看护催办提醒原文（85b1fba2 发给 PSD 主持，399 字，
# 只读 fixture 文本，不改会话库）。它催促继续既有工作，不是主持直发新任务。
REAL_CARE_REMINDER = (
    "【看护提醒：05:09 还有 3 小时才到 08:00，别停在 05:00】用户交代「一整晚继续推进」，"
    "现在你看护已暂停、A-AAA 空闲待命，但离早上还有约 3 小时。请按你总结的下一步立刻继续开工，"
    "不要空等到 08:00：优先攻「视觉气质」根因——整理官方标题 logotype 风格库"
    "（白毛笔/清爽/厚描边/手写的字重·描边层数·阴影·配色）+ 底图光影/材质 token，做成可复用风格规范；"
    "再用新风格规范重跑最接近的 LF01-V01（8.2/7.6）与 LF03-V01（8.2/7.8），只差 0.2–0.4，争取真 PASS；"
    "也可并行推进 LF14 双 logo 与标题层级修订、或把 LF09 PASS 模板固化进生成器。"
    "规则不变：不覆盖已通过/已交产物，严格双≥8、边缘分不放行、每轮快照涨留降回滚、不放水。"
    "继续用每 30 分钟看护/检查点盯到 07:30，并对新产出继续严审。"
)

# 2026-12-23T18:30:14Z 调度看护会话（33f842b0，source=scheduler，标题 [Schedule] LF01夜间验证看护）
# 发给 PSD 主持的 195 字自动上传通知原文（只读 fixture 文本，不改会话库）。
REAL_SCHEDULER_LF01_NOTICE = (
    "LF01夜间：新包 LF01_validation_v1.zip（2026-12-24 02:09，252,172,810 字节）与 "
    "LF04_LF05_DESIGN_SPEC_v1.zip（2026-12-24 02:18，28,625,824 字节），请严审。"
    "注：看 02:30 巡检时 A-AAA 会话已在跑 night-lf01-validation-v2（v2 阶段A2/B2）。"
)
REAL_SCHEDULER_TARGET = (
    "4eb4540e52671c7b38dd009acf773bb6779ff3e8f259aefa5ffcff5a6a38769e"
    "::a3e183dc-9db8-4103-b782-aab6b90c0dec"
)


# 2026-12-29T03:43:25Z 真实误报样本原文：用户主任务向新建远端队友发出的飞书渠道接入/认领
# 个人机器人操作指引（只读 fixture 文本，不改会话库）。
REAL_TEAMMATE_CHANNEL_INSTRUCTION = (
    "你是舆情喵，刚在 小镇社区SSH 上建好。请只处理飞书渠道接入，不要改动其他配置："
    "1) 调 cindy_helper 的 manage_teammate_channels，teammate_id 用 bot_1798515286169_ver3l4，"
    "operation 传 {action:'list'}；2) 如果存在可认领的飞书个人机器人"
    "（appId cli_aaeb2d8c62389bd4，名字小镇舆情喵），调用 operation "
    "{action:'adopt_personal_bot', channel:'feishu'} 认领给自己；3) 再 list 一次，"
    "把 connections 与 adoptable_personal_bots 的结果原样回报；若没有可认领的个人机器人，"
    "就原样返回当前状态并说明本机设置里没有。不要输出任何 App Secret，不要发同步提问卡。"
)


def iso_from_ms(ms):
    return datetime.datetime.fromtimestamp(
        ms / 1000.0, tz=datetime.timezone.utc).isoformat()


class Fixture:
    """临时会话库 + 临时派发包目录。"""

    def __init__(self, root: Path):
        self.root = root
        self.db_path = root / "cindy-test.db"
        self.task_db_path = root / "task-center.sqlite3"
        self.packs_dir = root / "dispatch-packs"
        self.packs_dir.mkdir(parents=True, exist_ok=True)
        self._init_db()
        self._init_task_db()

    def _init_task_db(self):
        conn = sqlite3.connect(self.task_db_path)
        conn.executescript(
            """
            CREATE TABLE attempts (
                id TEXT PRIMARY KEY,
                ticket_id TEXT,
                session_id TEXT,
                coordinator_session_id TEXT
            );
            """
        )
        conn.commit()
        conn.close()

    def add_attempt(self, attempt_id, session_id=None, ticket_id="AW-999",
                    coordinator_session_id=None):
        conn = sqlite3.connect(self.task_db_path)
        conn.execute(
            "INSERT INTO attempts (id, ticket_id, session_id, coordinator_session_id) "
            "VALUES (?,?,?,?)",
            (attempt_id, ticket_id, session_id, coordinator_session_id),
        )
        conn.commit()
        conn.close()

    def _init_db(self):
        conn = sqlite3.connect(self.db_path)
        conn.executescript(
            """
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY,
                title TEXT,
                working_dir TEXT,
                source TEXT
            );
            CREATE TABLE messages (
                id TEXT PRIMARY KEY,
                session_id TEXT,
                role TEXT,
                content TEXT,
                created_at INTEGER
            );
            """
        )
        conn.commit()
        conn.close()

    def add_session(self, sid, title="主持会话", workdir=WORKDIR, source="desktop"):
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO sessions (id, title, working_dir, source) VALUES (?,?,?,?)",
            (sid, title, workdir, source),
        )
        conn.commit()
        conn.close()

    def add_call(self, msg_id, created_at_ms, args, session_id=HOST_SESSION,
                 nested=True, tool=None, inner_name="send_to_session"):
        if nested:
            content = {
                "toolUseId": "call_" + msg_id,
                "toolName": tool or "mcp:cindy_helper:call_tool",
                "input": {"name": inner_name, "args": args},
            }
        else:
            content = {
                "toolUseId": "call_" + msg_id,
                "toolName": tool or "send_to_session",
                "input": args,
            }
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO messages (id, session_id, role, content, created_at) VALUES (?,?,?,?,?)",
            (msg_id, session_id, "tool_use",
             json.dumps(content, ensure_ascii=False), created_at_ms),
        )
        conn.commit()
        conn.close()

    def add_pack(self, slug, dispatched_at_ms, target_session_id=None,
                 session_id=HOST_SESSION, delivery_extra=None):
        pack_dir = self.packs_dir / slug
        pack_dir.mkdir(parents=True, exist_ok=True)
        delivery = {
            "raw_target": "{{WORKSPACE}}/.data/out/final.zip",
            "target": "{{WORKSPACE}}/.data/out/final.zip",
            "kind": "local",
            "verification_method": "verify_delivery.py --path {{WORKSPACE}}/.data/out/final.zip 核对存在与字节数",
            "failure_handling": "失败回报并重传",
            "timeout_check": "查任务摘要、队列与上传目录",
            "escalation": "催办或重发",
            "long_check": "夜间每小时定时检查",
        }
        if delivery_extra:
            delivery.update(delivery_extra)
        record = {
            "version": 1,
            "slug": slug,
            "dispatch_target": target_session_id or ("派发包：" + slug),
            "target_session_id": target_session_id,
            "session_id": session_id,
            "dispatched_at": iso_from_ms(dispatched_at_ms),
            "dispatched_at_ms": dispatched_at_ms,
            "wait_timeout_raw": "45 分钟",
            "wait_timeout_seconds": 2700,
            "timeout_at": iso_from_ms(dispatched_at_ms + 2700 * 1000),
            "delivery": delivery,
            "message_sha256": "0" * 64,
        }
        (pack_dir / "dispatch.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (pack_dir / "dispatch.md").write_text(
            "主持直发派发包：" + slug + "\n", encoding="utf-8"
        )
        return pack_dir


def run_cli(args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = host_dispatch_audit.main(args)
    return code, out.getvalue(), err.getvalue()


class HostDispatchAuditTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="host-dispatch-audit-")
        self.root = Path(self.tmp.name)
        self.fx = Fixture(self.root)
        self.fx.add_session(HOST_SESSION, title="AAA做PSD")
        self.fx.add_session("other-host-session", title="别的项目主持",
                            workdir=OTHER_WORKDIR)

    def tearDown(self):
        self.tmp.cleanup()

    def base_args(self, *extra):
        return [
            "--sessions-db", str(self.fx.db_path),
            "--task-db", str(self.fx.task_db_path),
            "--packs-dir", str(self.fx.packs_dir),
            "--workdir", WORKDIR,
            "--now", NOW_ISO,
        ] + list(extra)

    def args_without_task_db(self, *extra):
        return [
            "--sessions-db", str(self.fx.db_path),
            "--packs-dir", str(self.fx.packs_dir),
            "--workdir", WORKDIR,
            "--now", NOW_ISO,
        ] + list(extra)

    def test_compliant_dispatch_with_pack_in_window(self):
        call_ms = NOW_MS - 10 * 60 * 1000
        self.fx.add_call("m1", call_ms, {
            "target_session_id": TARGET_REMOTE, "message": LONG_TASK,
        })
        self.fx.add_pack("lf01-pack", call_ms - 60 * 1000,
                         target_session_id=TARGET_REMOTE)
        code, out, err = run_cli(self.base_args())
        self.assertEqual(code, 0, err)
        self.assertIn("违规 0", out)
        self.assertNotIn("VIOLATION", out)

        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["candidates"], 1)
        self.assertEqual(data["summary"]["violations"], 0)
        self.assertEqual(data["summary"]["compliant"], 1)
        item = data["compliant"][0]
        self.assertEqual(item["reason"], "OK")
        self.assertEqual(item["matched_pack"]["slug"], "lf01-pack")
        self.assertEqual(item["target_session_id"], TARGET_REMOTE)
        self.assertTrue(item["remote"])
        self.assertIn("LF01", item["message_summary"])
        self.assertTrue(data["window"]["from_ms"])
        self.assertTrue(data["window"]["to_ms"])

    def test_violation_no_pack_has_required_evidence_fields(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        self.fx.add_call("m1", call_ms, {
            "target_session_id": TARGET_REMOTE, "message": LONG_TASK,
        })
        code, out, err = run_cli(self.base_args())
        self.assertEqual(code, 1, err)
        self.assertIn("VIOLATION NO_DISPATCH_PACK", out)
        self.assertIn(HOST_SESSION, out)
        self.assertIn("AAA做PSD", out)
        self.assertIn(TARGET_REMOTE, out)

        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 1, err)
        data = json.loads(out)
        self.assertEqual(data["exit_code"], 1)
        self.assertEqual(len(data["violations"]), 1)
        item = data["violations"][0]
        self.assertEqual(item["reason"], "NO_DISPATCH_PACK")
        self.assertIsNone(item["matched_pack"])
        for key in ("dispatched_at", "dispatched_at_ms", "source_session_id",
                    "source_session_title", "target_session_id", "message_summary"):
            self.assertIn(key, item)
        self.assertEqual(item["source_session_id"], HOST_SESSION)
        self.assertEqual(item["target_session_id"], TARGET_REMOTE)

    def test_pack_outside_window_is_violation(self):
        call_ms = NOW_MS - 10 * 60 * 1000
        self.fx.add_call("m1", call_ms, {
            "target_session_id": TARGET_REMOTE, "message": LONG_TASK,
        })
        # 派发前 60 分钟落盘，超出默认 30 分钟窗口
        self.fx.add_pack("too-old", call_ms - 60 * 60 * 1000,
                         target_session_id=TARGET_REMOTE)
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 1, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["violations"], 1)
        self.assertEqual(data["violations"][0]["reason"], "NO_DISPATCH_PACK")

    def test_pack_with_different_target_in_window_is_violation(self):
        call_ms = NOW_MS - 10 * 60 * 1000
        self.fx.add_call("m1", call_ms, {
            "target_session_id": TARGET_REMOTE, "message": LONG_TASK,
        })
        self.fx.add_pack("other-target", call_ms - 60 * 1000,
                         target_session_id=TARGET_OTHER)
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 1, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["violations"], 1)

    def test_pack_without_target_matches_by_window(self):
        call_ms = NOW_MS - 10 * 60 * 1000
        self.fx.add_call("m1", call_ms, {
            "target_session_id": TARGET_REMOTE, "message": LONG_TASK,
        })
        self.fx.add_pack("no-target", call_ms - 30 * 1000,
                         target_session_id=None)
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["compliant"][0]["matched_pack"]["slug"], "no-target")

    def test_structured_receipts_and_short_acks_ignored(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        self.fx.add_call("m1", call_ms, {
            "target_session_id": TARGET_REMOTE,
            "message": "AW-254 / 状态 awaiting_review / 提交 a939dee273d029869cb2e3f37e3f4932d8749d8c",
        })
        self.fx.add_call("m2", call_ms + 1000, {
            "target_session_id": TARGET_REMOTE,
            "message": "AW-254 / 结论 accept / review id 6ca8611e / 状态 done。",
        })
        self.fx.add_call("m3", call_ms + 2000, {
            "target_session_id": TARGET_OTHER,
            "receipt_status": "blocked",
            "message": "CH-242 受阻已转 blocked：设备离线，需人工重启 hdc。",
        })
        self.fx.add_call("m4", call_ms + 3000, {
            "target_session_id": TARGET_REMOTE,
            "message": "收到，请尽快回执。",
        })
        self.fx.add_call("m5", call_ms + 4000, {
            "target_session_id": TARGET_REMOTE,
            "message": "好的",
        })
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["candidates"], 0)
        self.assertEqual(data["violations"], [])

    def test_real_notice_samples_ignored_as_non_task_messages(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        self.fx.add_call("m1", call_ms, {
            "target_session_id": TARGET_REMOTE,
            "message": REAL_MECHANISM_REMINDER,
        }, session_id="other-host-session")
        self.fx.add_session("26bd9856-c709-45c4-b06d-5c6941131649", title="机制调优巡检")
        self.fx.add_call("m2", call_ms + 1000, {
            "target_session_id": TARGET_REMOTE,
            "message": REAL_CONFIRM_REPLY,
        }, session_id="26bd9856-c709-45c4-b06d-5c6941131649")
        self.fx.add_session("b0d6efce-9d5d-4da2-ab03-59340dd538b1", title="值守会话")
        self.fx.add_call("m3", call_ms + 2000, {
            "target_session_id": TARGET_REMOTE,
            "message": REAL_AUDIT_REMINDER,
        }, session_id="b0d6efce-9d5d-4da2-ab03-59340dd538b1")
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["candidates"], 0)
        self.assertEqual(data["violations"], [])

    def test_real_lf01_still_violation_and_v14_compliant(self):
        call_ms = NOW_MS - 10 * 60 * 1000
        self.fx.add_call("lf01", call_ms, {
            "target_session_id": TARGET_REMOTE, "message": LONG_TASK,
        })
        v14_ms = call_ms + 30 * 1000
        self.fx.add_call("v14", v14_ms, {
            "target_session_id": TARGET_OTHER, "message": V14_TASK,
        })
        self.fx.add_pack("warm-v14", v14_ms - 40 * 1000,
                         target_session_id=TARGET_OTHER)
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 1, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["candidates"], 2)
        self.assertEqual(data["summary"]["violations"], 1)
        self.assertEqual(data["summary"]["compliant"], 1)
        self.assertEqual(data["violations"][0]["target_session_id"], TARGET_REMOTE)
        self.assertIn("LF01", data["violations"][0]["message_summary"])
        self.assertEqual(data["compliant"][0]["target_session_id"], TARGET_OTHER)

    def test_generalized_notice_patterns_and_task_guard(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        notices = [
            "【机制更新 R-099】请重读相关规范并确认理解。",
            "规范更新：请重读文档并确认，今后按新口径执行。",
            "已读新规范，确认按要求执行，不再裸发。",
            "NO_DISPATCH_PACK 违规提醒：2.9 巡检发现你未落派发包，本条只提醒。",
        ]
        for index, text in enumerate(notices):
            self.fx.add_call(f"n{index}", call_ms + index * 1000, {
                "target_session_id": TARGET_REMOTE, "message": text,
            })
        # 任务正文即便提到机制提醒字样，也要保留为候选。
        self.fx.add_call("t1", call_ms + 9000, {
            "target_session_id": TARGET_REMOTE,
            "message": "按机制提醒要求重做模板，请先读上下文包并交付到 uploads。",
        })
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 1, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["candidates"], 1)
        self.assertEqual(data["summary"]["violations"], 1)
        self.assertIn("重做模板", data["violations"][0]["message_summary"])

    def test_real_teammate_channel_instruction_ignored_and_task_guard(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        self.fx.add_session(
            "1bc459db-41d5-4d48-bef8-2d3730aa9a0d",
            title="新建舆情喵飞书Bot及SSH工作伙伴", source="desktop")
        self.fx.add_call("teammate-real", call_ms, {
            "target_session_id": TARGET_REMOTE,
            "message": REAL_TEAMMATE_CHANNEL_INSTRUCTION,
        }, session_id="1bc459db-41d5-4d48-bef8-2d3730aa9a0d")
        # 通用语义相样本（不依赖会话 id / 标题 / 目标 id）同样不计候选。
        self.fx.add_call("teammate-syn1", call_ms + 1000, {
            "target_session_id": TARGET_REMOTE,
            "message": "新队友刚建好，请只处理飞书渠道绑定，认领个人机器人后回报结果，不要改动其他配置。",
        })
        self.fx.add_call("teammate-syn2", call_ms + 2000, {
            "target_session_id": TARGET_REMOTE,
            "message": "请调 manage_teammate_channels 查看 connections 并 adopt_personal_bot 认领飞书机器人。",
        })
        # 带真实任务派发语义的 teammate / 渠道消息仍必须判违规。
        tasks = [
            "请给新队友做完机器人配置后生成角色设定文档并交付上传到 A-AAA，完成后回执。",
            "新队友飞书渠道接入完成后，重做角色设定并上传交付包。",
            "给新队友配置飞书机器人，按以下清单交付到 uploads 并写清落点。",
        ]
        for index, text in enumerate(tasks):
            self.fx.add_call(f"teammate-task{index}", call_ms + 3000 + index * 1000, {
                "target_session_id": TARGET_REMOTE, "message": text,
            })
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 1, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["candidates"], 3)
        self.assertEqual(data["summary"]["violations"], 3)
        self.assertEqual(data["summary"]["compliant"], 0)
        sources = [v["message_summary"] for v in data["violations"]]
        self.assertTrue(any("新队友" in item for item in sources))
        self.assertTrue(any("请给新队友做完机器人配置" in item for item in sources))
        self.assertNotIn("舆情喵", json.dumps(data, ensure_ascii=False))

    def test_ticket_dispatch_message_ignored(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        self.fx.add_call("m1", call_ms, {
            "target_session_id": TARGET_REMOTE,
            "project_path": WORKDIR,
            "title": "AW-999 测试执行",
            "message": "工单：AW-999（project_id=ai-workspace）\n协调会话 id：xxx\n开工第一步：自取 session id",
        })
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["candidates"], 0)

    def test_window_filter_and_now_replay(self):
        old_ms = NOW_MS - 5 * 60 * 60 * 1000  # 5 小时前，超出默认 180 分钟
        self.fx.add_call("old", old_ms, {
            "target_session_id": TARGET_REMOTE, "message": LONG_TASK,
        })
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["summary"]["candidates"], 0)

        # 用 --now 回放到 old_ms 时刻，窗口内命中
        replay_iso = iso_from_ms(old_ms + 60 * 1000)
        args = [a for a in self.base_args("--json")]
        args[args.index("--now") + 1] = replay_iso
        code, out, err = run_cli(args)
        self.assertEqual(code, 1, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["violations"], 1)

        # 放宽窗口也能命中原时间
        code, out, err = run_cli(self.base_args("--json", "--since-minutes", "360"))
        self.assertEqual(code, 1, err)

    def test_workdir_filter_excludes_other_project_sessions(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        self.fx.add_call("m1", call_ms, {
            "target_session_id": TARGET_REMOTE, "message": LONG_TASK,
        }, session_id="other-host-session")
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["summary"]["candidates"], 0)

    def test_direct_tool_name_and_device_target(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        self.fx.add_call("m1", call_ms, {
            "device": "bbab76a1a8833224592ffdd06454bfde990b456f82401105cf33e5b8e30597ef",
            "working_dir": "%USERPROFILE%/Desktop",
            "title": "远端新任务",
            "message": LONG_TASK,
        }, nested=False)
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 1, err)
        data = json.loads(out)
        item = data["violations"][0]
        self.assertEqual(item["target_device"], "bbab76a1a8833224592ffdd06454bfde990b456f82401105cf33e5b8e30597ef")
        self.assertTrue(item["remote"])

    def test_local_target_review_rework_and_start_plan_not_candidates(self):
        call_ms = NOW_MS - 10 * 60 * 1000
        local_a = "7bc80c3d-9d16-4e98-b743-425e3ba88fc4"
        local_b = "70a5466e-0eef-44c0-b1f3-3133052b70a6"
        self.fx.add_session(local_a, title="盯审并打回重做直到满意")
        self.fx.add_session(local_b, title="深度溯源研报并撰写多方对比调研报告")
        # 本地用户任务之间的审稿 / 返工长信（本地目标无 ::、remote=false）不计候选。
        review_text = (
            "审稿意见（第1轮）：整体非常扎实，结构和证据链都清楚，但第三部分对比口径"
            "需要补充来源并重写结论。按原目标打回，请逐条修改后重新提交："
            + "请先读上下文包并复述，按以下清单修改并交付到 uploads，完成后回执。" * 20
        )
        rework_text = (
            "审稿意见第1轮已修完并重建 site/index.html：已按意见补齐对比口径与出处，"
            "交付到上传目录并核对字节数与 sha，请复审。"
            + "请先读上下文包并复述，按以下清单重做并交付到 uploads，完成后回执。" * 14
        )
        self.assertGreater(len(review_text), 600)
        self.assertGreater(len(rework_text), 400)
        self.fx.add_call("local-review", call_ms, {
            "target_session_id": local_b, "message": review_text,
        }, session_id=local_a)
        self.fx.add_call("local-rework", call_ms + 1000, {
            "target_session_id": local_a, "message": rework_text,
        }, session_id=local_b)
        # 本地目标的长任务正文、提醒、确认理解、开工方案同样不计候选。
        self.fx.add_call("local-task", call_ms + 2000, {
            "target_session_id": local_b, "message": LONG_TASK,
        }, session_id=local_a)
        self.fx.add_call("local-remind", call_ms + 3000, {
            "target_session_id": local_b, "message": REAL_CARE_REMINDER,
        }, session_id=local_a)
        self.fx.add_call("local-confirm", call_ms + 4000, {
            "target_session_id": local_b, "message": REAL_CONFIRM_REPLY,
        }, session_id=local_a)
        self.fx.add_call("local-plan", call_ms + 5000, {
            "target_session_id": local_b,
            "message": "AW-999 开工方案：" + LONG_TASK,
        }, session_id=local_a)
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["candidates"], 0)
        self.assertEqual(data["summary"]["violations"], 0)
        self.assertEqual(data["candidates"], [])
        self.assertEqual(data["violations"], [])
        self.assertEqual(data["compliant"], [])

    def test_remote_target_still_audited_regardless_of_message_text(self):
        call_ms = NOW_MS - 10 * 60 * 1000
        local_sid = "70a5466e-0eef-44c0-b1f3-3133052b70a6"
        review_text = (
            "审稿意见（第1轮）：按原目标打回并重做，请先读上下文包并复述，"
            "按以下清单交付到 uploads，完成后回执。"
        )
        self.fx.add_call("local-copy", call_ms, {
            "target_session_id": local_sid, "message": review_text,
        })
        self.fx.add_call("remote-bad", call_ms + 1000, {
            "target_session_id": TARGET_REMOTE, "message": review_text,
        })
        self.fx.add_call("remote-ok", call_ms + 2000, {
            "target_session_id": TARGET_OTHER, "message": review_text,
        })
        self.fx.add_pack("remote-ok-pack", call_ms + 2000 - 30 * 1000,
                         target_session_id=TARGET_OTHER)
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 1, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["candidates"], 2)
        self.assertEqual(data["summary"]["violations"], 1)
        self.assertEqual(data["summary"]["compliant"], 1)
        self.assertEqual(data["violations"][0]["target_session_id"], TARGET_REMOTE)
        self.assertEqual(data["compliant"][0]["target_session_id"], TARGET_OTHER)
        self.assertNotIn(local_sid, json.dumps(data["candidates"], ensure_ascii=False))

    def test_missing_db_is_exit_2(self):
        args = self.base_args()
        args[args.index("--sessions-db") + 1] = str(self.root / "missing.db")
        code, out, err = run_cli(args)
        self.assertEqual(code, 2)
        self.assertIn("DB_NOT_FOUND", err)
        self.assertIn("missing.db", err)

    def test_corrupt_db_is_exit_2(self):
        bad = self.root / "bad.db"
        bad.write_text("not a sqlite database", encoding="utf-8")
        args = self.base_args()
        args[args.index("--sessions-db") + 1] = str(bad)
        code, out, err = run_cli(args)
        self.assertEqual(code, 2)
        self.assertIn("DB_ERROR", err)
        self.assertIn("bad.db", err)

    def test_missing_packs_dir_is_exit_2(self):
        args = self.base_args()
        args[args.index("--packs-dir") + 1] = str(self.root / "no-such-packs")
        code, out, err = run_cli(args)
        self.assertEqual(code, 2)
        self.assertIn("PACKS_DIR_NOT_FOUND", err)
        self.assertIn("no-such-packs", err)

    def test_bad_pack_json_is_exit_2(self):
        bad_dir = self.fx.packs_dir / "broken-pack"
        bad_dir.mkdir(parents=True, exist_ok=True)
        (bad_dir / "dispatch.json").write_text("{bad json", encoding="utf-8")
        (bad_dir / "dispatch.md").write_text("x", encoding="utf-8")
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 2, err)
        data = json.loads(out)
        self.assertTrue(data["errors"])
        joined = json.dumps(data["errors"], ensure_ascii=False)
        self.assertIn("broken-pack", joined)

    def test_invalid_parameters_exit_2(self):
        code, out, err = run_cli(self.base_args("--since-minutes", "0"))
        self.assertEqual(code, 2)
        self.assertIn("--since-minutes", err)
        code, out, err = run_cli(self.base_args("--now", "not-a-time"))
        self.assertEqual(code, 2)
        self.assertIn("--now", err)

    def test_scheduler_source_session_notice_ignored(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        scheduler_sid = "33f842b0-e0e2-45bf-b956-0150d1923118"
        self.fx.add_session(
            scheduler_sid, title="[Schedule] LF01夜间验证看护", source="scheduler")
        self.fx.add_call("sched1", call_ms, {
            "target_session_id": REAL_SCHEDULER_TARGET,
            "message": REAL_SCHEDULER_LF01_NOTICE,
        }, session_id=scheduler_sid)
        # 仅标题以 [Schedule] 开头、source 未标 scheduler 的调度会话同样排除。
        self.fx.add_session(
            "schedule-title-only", title="[Schedule] 夜间值守", source="desktop")
        self.fx.add_call("sched2", call_ms + 1000, {
            "target_session_id": TARGET_REMOTE,
            "message": LONG_TASK,
        }, session_id="schedule-title-only")
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["candidates"], 0)
        self.assertEqual(data["summary"]["violations"], 0)
        self.assertEqual(data["candidates"], [])
        self.assertEqual(data["violations"], [])

    def test_real_care_reminder_samples_ignored_as_non_task_messages(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        self.fx.add_session(
            "85b1fba2-6af9-413f-980d-20f0c6f01dc8",
            title="盯紧年会视频和PSD任务进度", source="desktop")
        self.fx.add_call("care-real", call_ms, {
            "target_session_id": TARGET_REMOTE,
            "message": REAL_CARE_REMINDER,
        }, session_id="85b1fba2-6af9-413f-980d-20f0c6f01dc8")
        # 合成看护 / 进度提醒 / 催办语义同样不计候选。
        self.fx.add_call("care-syn1", call_ms + 1000, {
            "target_session_id": TARGET_REMOTE,
            "message": "【进度提醒】已停滞 40 分钟，别停在当前步骤，请继续推进既有任务。",
        })
        self.fx.add_call("care-syn2", call_ms + 2000, {
            "target_session_id": TARGET_REMOTE,
            "message": "催办：还有 2 小时到截止点，不要空等，请按总结的下一步继续推进。",
        })
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["candidates"], 0)
        self.assertEqual(data["candidates"], [])
        self.assertEqual(data["violations"], [])

    def test_care_reminder_does_not_hide_real_task_body(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        self.fx.add_call("care-task", call_ms, {
            "target_session_id": TARGET_REMOTE,
            "message": (
                "按看护提醒的质量要求，请先读上下文包并复述，按以下清单重做模板，"
                "交付到 uploads 目录并写清落点；完成后回执。"
            ),
        })
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 1, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["candidates"], 1)
        self.assertEqual(data["summary"]["violations"], 1)
        self.assertEqual(data["violations"][0]["reason"], "NO_DISPATCH_PACK")

    def test_scheduler_filter_keeps_desktop_and_legacy_sessions_audited(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        # desktop 主持无包 → 违规
        self.fx.add_call("desk1", call_ms, {
            "target_session_id": TARGET_REMOTE, "message": LONG_TASK,
        })
        # desktop 主持有包 → 合规
        self.fx.add_session("desktop-ok", title="视频主持", source="desktop")
        self.fx.add_call("desk2", call_ms + 1000, {
            "target_session_id": TARGET_OTHER, "message": V14_TASK,
        }, session_id="desktop-ok")
        self.fx.add_pack("warm-v14", call_ms + 1000 - 40 * 1000,
                         target_session_id=TARGET_OTHER, session_id="desktop-ok")
        # 缺 source/title 的旧 fixture 仍按既有逻辑审计（无包 → 违规）
        self.fx.add_session("legacy-fixture", title=None, source=None)
        self.fx.add_call("legacy1", call_ms + 2000, {
            "target_session_id": TARGET_REMOTE, "message": LONG_TASK,
        }, session_id="legacy-fixture")
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 1, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["candidates"], 3)
        self.assertEqual(data["summary"]["violations"], 2)
        self.assertEqual(data["summary"]["compliant"], 1)
        violation_sources = {item["source_session_id"] for item in data["violations"]}
        self.assertIn(HOST_SESSION, violation_sources)
        self.assertIn("legacy-fixture", violation_sources)
        self.assertEqual(data["compliant"][0]["source_session_id"], "desktop-ok")

    def test_legacy_pack_with_md_only_does_not_count(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        self.fx.add_call("m1", call_ms, {
            "target_session_id": TARGET_REMOTE, "message": LONG_TASK,
        })
        legacy = self.fx.packs_dir / "legacy-pack"
        legacy.mkdir(parents=True, exist_ok=True)
        (legacy / "dispatch.md").write_text("old pack", encoding="utf-8")
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 1, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["violations"], 1)
        self.assertEqual(data["summary"]["legacy_skipped"], 1)

    def test_execution_session_attempt_filtered_but_non_execution_still_audited(self):
        call_ms = NOW_MS - 10 * 60 * 1000
        exec_sid = "c6cde26d-d16e-442f-ae3d-8fa82ca7b962"
        owner_sid = "26bd9856-c709-45c4-b06d-5c6941131649"
        self.fx.add_session(exec_sid, title="AW-262 执行会话")
        self.fx.add_attempt(
            "attempt-1", session_id=exec_sid,
            coordinator_session_id=owner_sid)
        # 执行会话向 owner 报开工方案 / 进度 / 回执都不计候选违规。
        self.fx.add_call("exec-plan", call_ms, {
            "target_session_id": TARGET_REMOTE,
            "message": "AW-262 开工方案：" + LONG_TASK,
        }, session_id=exec_sid)
        self.fx.add_call("exec-progress", call_ms + 1000, {
            "target_session_id": TARGET_REMOTE,
            "message": "AW-262 进度：" + LONG_TASK,
        }, session_id=exec_sid)
        # 非执行 desktop 主持即使发相同前缀消息，也照常审计（无包违规、有包合规）。
        self.fx.add_session("desktop-host", title="视频主持", source="desktop")
        self.fx.add_call("desk-bad", call_ms + 2000, {
            "target_session_id": TARGET_REMOTE,
            "message": "AW-262 开工方案：这是主持直发任务正文，请先读上下文包并交付到 uploads。",
        }, session_id="desktop-host")
        self.fx.add_call("desk-ok", call_ms + 3000, {
            "target_session_id": TARGET_OTHER, "message": V14_TASK,
        }, session_id="desktop-host")
        self.fx.add_pack("warm-v14", call_ms + 3000 - 40 * 1000,
                         target_session_id=TARGET_OTHER, session_id="desktop-host")
        # owner/coordinator 会话不在 attempts.session_id，不被排除。
        self.fx.add_session(owner_sid, title="机制调优巡检")
        self.fx.add_call("owner-bad", call_ms + 4000, {
            "target_session_id": TARGET_REMOTE, "message": LONG_TASK,
        }, session_id=owner_sid)
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 1, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["candidates"], 3)
        self.assertEqual(data["summary"]["violations"], 2)
        self.assertEqual(data["summary"]["compliant"], 1)
        sources = {item["source_session_id"] for item in data["candidates"]}
        self.assertNotIn(exec_sid, sources)
        self.assertIn("desktop-host", sources)
        self.assertIn(owner_sid, sources)

    def test_default_missing_task_db_skips_filter_without_crash(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        exec_sid = "exec-session-missing-default-db"
        owner_sid = "26bd9856-c709-45c4-b06d-5c6941131649"
        self.fx.add_session(exec_sid, title="执行会话")
        self.fx.add_attempt("attempt-1", session_id=exec_sid)
        self.fx.add_call("exec-plan", call_ms, {
            "target_session_id": TARGET_REMOTE,
            "message": "AW-262 开工方案：" + LONG_TASK,
        }, session_id=exec_sid)
        missing = self.root / "missing-task-center.sqlite3"
        with unittest.mock.patch.object(
                host_dispatch_audit, "default_task_db", return_value=missing):
            code, out, err = run_cli(self.args_without_task_db("--json"))
        self.assertEqual(code, 1, err)
        data = json.loads(out)
        # 缺省库不存在 → 不跳过过滤，该执行会话按普通候选审计仍为违规。
        self.assertEqual(data["summary"]["candidates"], 1)
        self.assertEqual(data["summary"]["violations"], 1)
        self.assertIn(exec_sid, self._sources(data))

    def _sources(self, data):
        return {item["source_session_id"] for item in data["candidates"]}

    def test_explicit_missing_or_corrupt_task_db_is_exit_2(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        self.fx.add_call("m1", call_ms, {
            "target_session_id": TARGET_REMOTE, "message": LONG_TASK,
        })
        missing = self.root / "missing-task-center.sqlite3"
        args = self.base_args()
        args[args.index("--task-db") + 1] = str(missing)
        code, out, err = run_cli(args)
        self.assertEqual(code, 2)
        self.assertIn("TASK_DB", err)
        self.assertIn("missing-task-center.sqlite3", err)

        bad = self.root / "bad-task-center.sqlite3"
        bad.write_text("not a sqlite database", encoding="utf-8")
        args = self.base_args()
        args[args.index("--task-db") + 1] = str(bad)
        code, out, err = run_cli(args)
        self.assertEqual(code, 2)
        self.assertIn("TASK_DB", err)
        self.assertIn("bad-task-center.sqlite3", err)

    def test_explicit_task_db_without_attempts_table_is_exit_2(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        self.fx.add_call("m1", call_ms, {
            "target_session_id": TARGET_REMOTE, "message": LONG_TASK,
        })
        empty = self.root / "empty-task-center.sqlite3"
        conn = sqlite3.connect(empty)
        conn.execute("CREATE TABLE sessions (id TEXT)")
        conn.commit()
        conn.close()
        args = self.base_args()
        args[args.index("--task-db") + 1] = str(empty)
        code, out, err = run_cli(args)
        self.assertEqual(code, 2)
        self.assertIn("TASK_DB", err)
        self.assertIn("empty-task-center.sqlite3", err)

    def test_extract_send_call_acp_variants_and_other_tools(self):
        for tool_name in (
            "mcp__cindy_helper__call_tool",
            "mcp:cindy_helper:call_tool",
            "call_tool",
        ):
            content = json.dumps({
                "toolName": tool_name,
                "input": {"name": "send_to_session", "args": {"x": 1}},
            })
            self.assertEqual(host_dispatch_audit.extract_send_call(content), {"x": 1}, tool_name)
        for inner_name in (
            "search_chat_history",
            "list_projects",
            "get_task_digest",
            "list_available_models",
        ):
            content = json.dumps({
                "toolName": "mcp__cindy_helper__call_tool",
                "input": {"name": inner_name, "args": {"query": "send_to_session"}},
            })
            self.assertIsNone(host_dispatch_audit.extract_send_call(content), inner_name)
        direct = json.dumps({
            "toolName": "send_to_session",
            "input": {"target_session_id": TARGET_REMOTE},
        })
        self.assertEqual(
            host_dispatch_audit.extract_send_call(direct),
            {"target_session_id": TARGET_REMOTE},
        )
        legacy = json.dumps({"name": "send_to_session", "args": {"x": 2}})
        self.assertEqual(host_dispatch_audit.extract_send_call(legacy), {"x": 2})

    def test_acp_format_remote_dispatch_without_pack_is_violation(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        device = "bbab76a1a8833224592ffdd06454bfde990b456f82401105cf33e5b8e30597ef"
        self.fx.add_call("acp1", call_ms, {
            "agent_kind": "acp",
            "device": device,
            "working_dir": "%USERPROFILE%/Desktop",
            "title": "远端新任务",
            "message": LONG_TASK,
        }, tool="mcp__cindy_helper__call_tool")
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 1, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["candidates"], 1)
        self.assertEqual(data["summary"]["violations"], 1)
        item = data["violations"][0]
        self.assertEqual(item["reason"], "NO_DISPATCH_PACK")
        self.assertEqual(item["source_session_id"], HOST_SESSION)
        self.assertEqual(item["target_device"], device)
        self.assertTrue(item["remote"])

    def test_acp_format_device_dispatch_with_pack_is_compliant(self):
        call_ms = NOW_MS - 10 * 60 * 1000
        device = "bbab76a1a8833224592ffdd06454bfde990b456f82401105cf33e5b8e30597ef"
        self.fx.add_call("acp2", call_ms, {
            "agent_kind": "acp",
            "device": device,
            "title": "W1-LF01 满版主视觉封面",
            "message": LONG_TASK,
        }, tool="mcp__cindy_helper__call_tool")
        self.fx.add_pack("acp-pack", call_ms - 60 * 1000,
                         target_session_id=None)
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["candidates"], 1)
        self.assertEqual(data["summary"]["violations"], 0)
        self.assertEqual(data["summary"]["compliant"], 1)
        self.assertEqual(data["compliant"][0]["matched_pack"]["slug"], "acp-pack")

    def test_acp_non_send_to_session_tool_not_candidate(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        self.fx.add_call("acp3", call_ms, {
            "query": "如何使用 send_to_session 派发",
            "target_session_id": TARGET_REMOTE,
            "message": LONG_TASK,
        }, tool="mcp__cindy_helper__call_tool", inner_name="search_chat_history")
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["candidates"], 0)

    def test_acp_format_existing_filters_still_apply(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        self.fx.add_call("acp-receipt", call_ms, {
            "target_session_id": TARGET_REMOTE,
            "message": "AW-254 / 状态 awaiting_review / 提交 a939dee273d029869cb2e3f37e3f4932d8749d8c",
        }, tool="mcp__cindy_helper__call_tool")
        local_a = "7bc80c3d-9d16-4e98-b743-425e3ba88fc4"
        self.fx.add_call("acp-local", call_ms + 1000, {
            "target_session_id": local_a, "message": LONG_TASK,
        }, tool="mcp__cindy_helper__call_tool")
        self.fx.add_call("acp-notice", call_ms + 2000, {
            "target_session_id": TARGET_REMOTE,
            "message": REAL_MECHANISM_REMINDER,
        }, tool="mcp__cindy_helper__call_tool")
        self.fx.add_session("acp-sched-sid", title="[Schedule] ACP 看护",
                            source="scheduler")
        self.fx.add_call("acp-sched", call_ms + 3000, {
            "target_session_id": TARGET_REMOTE, "message": LONG_TASK,
        }, session_id="acp-sched-sid", tool="mcp__cindy_helper__call_tool")
        self.fx.add_session("acp-exec-sid", title="执行会话")
        self.fx.add_attempt("acp-attempt", session_id="acp-exec-sid")
        self.fx.add_call("acp-exec", call_ms + 4000, {
            "target_session_id": TARGET_REMOTE,
            "message": "进度：" + LONG_TASK,
        }, session_id="acp-exec-sid", tool="mcp__cindy_helper__call_tool")
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["summary"]["candidates"], 0)
        self.assertEqual(data["violations"], [])

    def test_task_db_does_not_modify_file_bytes(self):
        call_ms = NOW_MS - 5 * 60 * 1000
        self.fx.add_session("exec-sid", title="执行会话")
        self.fx.add_attempt("attempt-1", session_id="exec-sid")
        self.fx.add_call("m1", call_ms, {
            "target_session_id": TARGET_REMOTE, "message": "进度：" + LONG_TASK,
        }, session_id="exec-sid")
        before = self.fx.task_db_path.read_bytes()
        code, out, err = run_cli(self.base_args("--json"))
        self.assertEqual(code, 0, err)
        self.assertEqual(self.fx.task_db_path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)

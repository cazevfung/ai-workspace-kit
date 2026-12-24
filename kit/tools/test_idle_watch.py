#!/usr/bin/env python
"""`tools/idle_watch.py` 的用例：五个判定各有一条正例或反例，时间戳全部固定。

为什么要固定时间戳：这个工具唯一的产出是「等了多久」，拿 `now()` 造数据就等于
把用例和实现绑在一起，跑两次结果还不一样。所以夹具里先钉一个 `NOW`，把每条消息
的时间写成 `NOW - N 分钟`。

分工：库是临时 sqlite，只造 sessions / messages 两表（外加工单库的 attempts），
不为工具没读的列造列。判据只看 `scan()` 的结果与退出码，不看实现细节。

跑法：

    python tools/test_idle_watch.py          # 单独跑，用例名逐条打印
    python tools/run_tests.py                # 随主线套件跑
"""
import contextlib
import io
import json
import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import idle_watch

ROOT = Path(__file__).resolve().parent.parent
WORKDIR = "{{WORKSPACE}}"
OTHER_WORKDIR = "%USERPROFILE%/Documents/别的项目"

# 夹具里的「现在」：固定值，避免用例随真实时间漂移。
NOW = 1795256444513

# 2026-12-23 真实会话文本（只读摘录，不改会话库）：
# `85b1fba2` 07:51 早间总结：全文无问号，正文含「待你补的素材（未伪造）」，
# 末段是完整记录路径，是正常完成总结，不是问句。
REAL_MORNING_SUMMARY_TEXT = r"""早上好，夜间进度总结如下（通报已记录，看护心跳已在 07:52 暂停）。

## 一、年会开场片：已完成，可直接挑片
目录：`D:\心动小镇2027年会开场片\夜间对比_20261223\`（根目录也有副本）

**8 个新版本 + v5.2 基线**，全部通过严格验收：102.000s / 1280×720 / 25fps / W2 母版直封，无黑条/V64/隐藏切镜/重复素材/原字幕。

| 版本 | 说明 | 验收经历 |
|---|---|---|
| **v13 纯净合并版（默认首选）** | v7.1 新片头片尾 + v6.1 电影感中段 + v10.1 公益双联分屏 + v9 一处 iris + v12 光带接缝；去掉所有章节 UI，画面最干净 | 一次过 |
| **v12 精修合并版（结构备选）** | 同 v13 内容，保留四章手帐章节卡/书签/时间轴 | 一次过 |
| v6.1 电影感设计剪辑版 | 运镜/转场/1:05 屏幕穿越 | 首交打回（两处鬼影叠化）→ v6.1 过 |
| v7.1 全新片头片尾版 | 霜窗→雪夜→蝶变 / 向前跑→2027→点灯 | 首交打回（三处月份错）→ v7.1 过 |
| v8.1 年度手帐章节版 | 四章手帐视觉系统 | 首交打回（日期/字幕/章节卡遮挡）→ v8.1 过 |
| v9 无缝一镜·时间流版 | 23 处 match cut/遮挡转场 | 一次过 |
| v10.1 节拍高光·年度预告版 | 拍点快切/速度渐变/公益双联分屏 | 首交打回（月份/字幕残留）→ v10.1 过 |
| v11 精选合并终版 | v13 的前一版 | 过 |

对比辅助文件都在 `夜间对比_20261223\` 下：`明早对比包.md`、`明早对比总表_九版同时间点抽帧.jpg`、`明早对比_九版同屏同步播放_720P.mp4`、`深度质量审计报告_20261223.md`。

**待你补的素材（未伪造）**：3 张脱敏舆情截图（年初卡池反馈 / 口碑下滑 / 周年庆节奏）+ 可选汉堡王门店实拍。放进 `D:\心动小镇年会素材\` 后替换占位即可出最终交付版。

## 二、AAA PSD：通宵推进中，仍按最高标准把关
- **P0#1 周更长图**：主样张 8.4 收下；泛化样张冰雪 8.4、新春 8.0 已过 → 整包已收下（`stage16-weekly-scroll.zip` 45,073,818 B）。
- **P0#2 活动规则长图**：主样张 8.5 收下；泛化新春 8.2 已过；只剩冰雪泛化标题「冬日滑雪挑战」与内容/截图主题不一致，刚改完待重传该包，随后放行并开 **P1 获奖名单 / 活动日历**。
- 全程多轮打回返修（逐图免责、同档≥8、标题改走标题流水线透明 PNG、真实素材、严禁负优化、不涨回滚最佳快照），没有轻易放行。
- 收件目录：`{{WORKSPACE}}/.data/untracked/_session-a3e1/aaa-skill-sync/uploads/`；AAA 产物在 `D:/社区图设计研究/experiments/stage16-formats/`。
- 后续：两包放行后开 P1，全部格式过线后按你的要求自选两个新方向继续做。

完整记录在 `{{WORKSPACE}}/.data/untracked/_session-85b1/morning-summary-20261223.md` 与同目录 `watch-state.json`。"""

# `3ff60bab` 末条：无问号，但末段明确在等用户在 A-AAA 完成 GitHub 登录/授权后回一声，是真等待。
REAL_WAITING_MESSAGE_TEXT = r"""进度检查结果：远端会话已结束，与之前发回的回执一致，没有新的变化。

- 会话状态：`finished`，已空闲约 31 分钟，队列为空，没有挂着待答问题。
- 已完成：C 盘剩余约 762.8 GB、D 盘剩余约 928.5 GB；`git`、`git lfs` 已有，本次新装了 `gh` 2.108.0 并加入用户 PATH。
- 当前阻塞点：A-AAA 上没有登录 GitHub 账号，也看不到私有的 `xindong/xdt` 仓库，因此还没有克隆仓库、没有拉取 ugc 档 LFS、没有运行 `bash LizUGC/Tools/setup.sh`。
- 另外待确认：`multibox` 和 `XDT2 Windows 引擎` 尚未安装，需要确认获取或安装方式。

因为已经报告阻塞，这次没有重复催办。默认继续等你在 A-AAA 上完成 `gh auth login`、拿到 `xindong/xdt` 写权限，并确认 `multibox` 和 XDT2 的来源；完成后回我一声，我会沿用原来的远端会话继续做克隆和 `setup.sh` 验收。"""


def stamp(minutes_ago: float) -> int:
    return int(NOW - minutes_ago * 60000)


def session_row(session_id, title="会话", workdir=WORKDIR,
                status="active", hidden_at=None, source="desktop"):
    return {
        "id": session_id,
        "title": title,
        "working_dir": workdir,
        "status": status,
        "hidden_at": hidden_at,
        "source": source,
        "created_at": stamp(600),
        "last_activity_at": stamp(1),
        "user_send_at": None,
    }


def message_row(session_id, role, minutes_ago, content=None, agent_meta=None,
                rewind_at=None, message_id=None):
    if content is None:
        content = '{"text":"好的，我来处理。"}'
    return {
        "id": message_id or f"{session_id}-{role}-{minutes_ago}",
        "session_id": session_id,
        "role": role,
        "content": content,
        "created_at": stamp(minutes_ago),
        "agent_meta": agent_meta,
        "rewind_at": rewind_at,
    }


def owner_meta():
    return json.dumps({"sourceDevice": {"deviceId": "x", "platform": "desktop"}})


def peer_meta():
    return json.dumps({"origin": {"kind": "session", "senderSessionId": "abc"}})


def text(value):
    return json.dumps({"text": value}, ensure_ascii=False)


def build_sessions_db(path, sessions=(), messages=()):
    """造两表。`sessions.source` 是真库里的列，定时那一档按它判（不是标题）。"""
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE sessions (
            id TEXT PRIMARY KEY, title TEXT, working_dir TEXT, status TEXT,
            hidden_at INTEGER, source TEXT, created_at INTEGER,
            last_activity_at INTEGER, user_send_at INTEGER
        );
        CREATE TABLE messages (
            id TEXT PRIMARY KEY, session_id TEXT, role TEXT, content TEXT,
            created_at INTEGER, agent_meta TEXT, rewind_at INTEGER
        );
        """
    )
    for row in sessions:
        conn.execute(
            "INSERT INTO sessions (id,title,working_dir,status,hidden_at,source,"
            "created_at,last_activity_at,user_send_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (row["id"], row["title"], row["working_dir"], row["status"],
             row["hidden_at"], row.get("source", "desktop"), row["created_at"],
             row["last_activity_at"], row["user_send_at"]),
        )
    for row in messages:
        conn.execute(
            "INSERT INTO messages (id,session_id,role,content,created_at,agent_meta,rewind_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (row["id"], row["session_id"], row["role"], row["content"],
             row["created_at"], row["agent_meta"], row["rewind_at"]),
        )
    conn.commit()
    conn.close()


def build_ticket_db(path, attempts=(), tickets=(), reviews=()):
    """attempts 只造 idle_watch 读的列；tickets 给工单状态（关单判定用）。

    attempts 每项是 `(session_id, coordinator, state)`，第三项之后再带一个工单号
    就把它接到 tickets 上。不传 tickets 时不建 tickets 表——工单状态未知，工具按
    「未关单」处理（宁可多报一次）。

    `reviews` 每项是 `(reviewer_session_id, attempt_session_id)`：造一条验收记录，
    经 submissions 挂到那个执行会话的尝试上。不传就不建这两张表——老库里没有这一
    路来源，夹具默认也不带。
    """
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE attempts (id TEXT PRIMARY KEY, session_id TEXT,"
        " coordinator_session_id TEXT, state TEXT, ticket_id TEXT)"
    )
    for index, attempt in enumerate(attempts):
        session_id, coordinator, state = attempt[:3]
        ticket_id = attempt[3] if len(attempt) > 3 else None
        conn.execute(
            "INSERT INTO attempts (id,session_id,coordinator_session_id,state,ticket_id)"
            " VALUES (?,?,?,?,?)",
            (f"attempt-{index}", session_id, coordinator, state, ticket_id),
        )
    if tickets:
        conn.execute("CREATE TABLE tickets (id TEXT PRIMARY KEY, state TEXT)")
        for ticket_id, state in tickets:
            conn.execute("INSERT INTO tickets (id,state) VALUES (?,?)", (ticket_id, state))
    if reviews:
        conn.execute("CREATE TABLE submissions (id TEXT PRIMARY KEY, attempt_id TEXT)")
        conn.execute(
            "CREATE TABLE reviews (id TEXT PRIMARY KEY, submission_id TEXT,"
            " reviewer_session_id TEXT, verdict TEXT)"
        )
        attempt_by_session = {attempt[0]: f"attempt-{index}"
                             for index, attempt in enumerate(attempts)}
        for index, review in enumerate(reviews):
            reviewer_session_id, attempt_session_id = review[:2]
            submission_id = f"submission-{index}"
            conn.execute(
                "INSERT INTO submissions (id,attempt_id) VALUES (?,?)",
                (submission_id, attempt_by_session[attempt_session_id]),
            )
            conn.execute(
                "INSERT INTO reviews (id,submission_id,reviewer_session_id,verdict)"
                " VALUES (?,?,?,?)",
                (f"review-{index}", submission_id, reviewer_session_id, "accept"),
            )
    conn.commit()
    conn.close()


def scan_fixture(sessions=(), messages=(), attempts=(), workdirs=(WORKDIR,),
                 tickets=(), since_hours=24, include_history=False, reviews=(),
                 packs_dir=None):
    """造两套临时库，跑一次 scan，返回结构化结果。"""
    import tempfile

    tempdir = tempfile.TemporaryDirectory()
    sessions_db = Path(tempdir.name) / "cindy-test.db"
    ticket_db = Path(tempdir.name) / "task-center.sqlite3"
    build_sessions_db(sessions_db, sessions, messages)
    build_ticket_db(ticket_db, attempts, tickets, reviews)
    sessions_conn = idle_watch.read_only(sessions_db)
    ticket_conn = idle_watch.read_only(ticket_db)
    try:
        result = idle_watch.scan(sessions_conn, ticket_conn, workdirs,
                                 wait_minutes=30, stalled_minutes=120, at_ms=NOW,
                                 since_hours=since_hours,
                                 include_history=include_history,
                                 packs_dir=packs_dir)
    finally:
        sessions_conn.close()
        ticket_conn.close()
        tempdir.cleanup()
    return result


def flagged_ids(result):
    return [item["session_id"] for item in result["waiting"]]


def run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = idle_watch.main(argv)
    return code, out.getvalue(), err.getvalue()


class IdleWatchTest(unittest.TestCase):
    """五个判定：等着的、刚问的、主人说完我没动的、单子侧、同伴消息。"""

    def test_waiting_main_task(self):
        """末条是我的问句、195 分钟没人回 → WAIT，等待时间从问句算起。"""
        sessions = [session_row("aaaaaaaa-1111-4111-8111-111111111111", title="排查分派工单")]
        messages = [
            message_row("aaaaaaaa-1111-4111-8111-111111111111", "user", 200,
                        content=text("帮我看一下分派工单的问题"), agent_meta=owner_meta()),
            message_row("aaaaaaaa-1111-4111-8111-111111111111", "assistant", 195,
                        content=text("要不要我先把 worktree 那部分单独拆出来问？")),
        ]
        result = scan_fixture(sessions, messages)

        self.assertEqual(len(result["waiting"]), 1)
        item = result["waiting"][0]
        self.assertEqual(item["kind"], idle_watch.MAIN_TASK)
        self.assertEqual(item["reason"], "assistant_question")
        self.assertAlmostEqual(item["waiting_minutes"], 195, delta=0.5)
        self.assertTrue(item["stalled"])
        line = idle_watch.human_line(item)
        self.assertTrue(line.startswith("WAIT STALLED 195min main_task "))
        self.assertIn("aaaaaaaa-1111-4111-8111-111111111111", line)

    def test_recent_question(self):
        """5 分钟前刚问的还没到阈值 → 不报，退出码 0。"""
        sessions = [session_row("bbbbbbbb-2222-4222-8222-222222222222")]
        messages = [
            message_row("bbbbbbbb-2222-4222-8222-222222222222", "assistant", 5,
                        content=text("你定吧？")),
        ]
        result = scan_fixture(sessions, messages)
        self.assertEqual(result["waiting"], [])
        self.assertEqual(result["summary"]["wait"], 0)

    def test_owner_spoke_no_reply(self):
        """末条是主人、之后我没有话 → OWNER_SPOKE_NO_REPLY，同样计入 WAIT。"""
        sessions = [session_row("cccccccc-3333-4333-8333-333333333333")]
        messages = [
            message_row("cccccccc-3333-4333-8333-333333333333", "assistant", 60,
                        content=text("已经改好了。")),
            message_row("cccccccc-3333-4333-8333-333333333333", "user", 45,
                        content=text("再补一条用例"), agent_meta=owner_meta()),
        ]
        result = scan_fixture(sessions, messages)

        self.assertEqual(len(result["waiting"]), 1)
        item = result["waiting"][0]
        self.assertEqual(item["reason"], "owner_no_reply")
        self.assertAlmostEqual(item["waiting_minutes"], 45, delta=0.5)
        self.assertTrue(idle_watch.human_line(item).endswith(
            idle_watch.OWNER_SPOKE_NO_REPLY))

    def test_bound_ticket_not_flagged(self):
        """绑在还在跑的工单上的会话不报；工单状态未知时照报，kind 是单子侧。"""
        running = "dddddddd-4444-4444-8444-444444444444"
        finished = "eeeeeeee-5555-4555-8555-555555555555"
        coordinator = "ffffffff-6666-4666-8666-666666666666"
        sessions = [
            session_row(running, title="AW-090 执行"),
            session_row(finished, title="AW-015 执行"),
            session_row(coordinator, title="协调会话"),
        ]
        messages = [
            message_row(sid, "assistant", minutes, content=text("要不要继续？"))
            for sid, minutes in ((running, 300), (finished, 300), (coordinator, 300))
        ]
        attempts = [
            (running, None, "running"),
            (finished, None, "accepted"),
            (None, coordinator, "running"),
        ]
        result = scan_fixture(sessions, messages, attempts)

        self.assertNotIn(running, flagged_ids(result))
        self.assertNotIn(coordinator, flagged_ids(result))
        self.assertIn(finished, flagged_ids(result))
        kinds = {item["session_id"]: item["kind"] for item in result["waiting"]}
        self.assertEqual(kinds[finished], idle_watch.TICKET_SIDE)
        self.assertEqual(result["summary"]["skipped_active_ticket"], 2)

    def test_peer_message_not_human(self):
        """同伴会话打进来的消息不算主人答复：末条是它，仍按我更早那句问句判悬空。"""
        session = "gggggggg-7777-4777-8777-777777777777"
        sessions = [session_row(session)]
        messages = [
            message_row(session, "user", 200, content=text("先做这个"), agent_meta=owner_meta()),
            message_row(session, "assistant", 90,
                        content=text("两个方案里你倾向哪个？")),
            message_row(session, "user", 2,
                        content=text("AW-090 已提交 / 状态 awaiting_review"),
                        agent_meta=peer_meta()),
        ]
        result = scan_fixture(sessions, messages)

        self.assertEqual(flagged_ids(result), [session])
        item = result["waiting"][0]
        self.assertEqual(item["reason"], "assistant_question")
        self.assertAlmostEqual(item["waiting_minutes"], 90, delta=0.5)

    def test_owner_meta_with_body_mention_still_owner(self):
        """顶部 sourceDevice、正文提到 agent-request 的主人消息仍算答复（不报悬空）。

        现场是 `a7e4ca66` 里主人手打的那条：子串判会把它当成同伴代发的。
        """
        session = "oooooooo-ffff-4fff-8fff-ffffffffffff"
        sessions = [session_row(session)]
        meta = json.dumps({
            "sourceDevice": {"deviceId": "x", "platform": "desktop"},
            "autoReviewUserText": {
                "plainBody": "把 origin / agent-request 的判法改一下，其余不动。",
            },
        })
        messages = [
            message_row(session, "assistant", 200, content=text("两个方案里你倾向哪个？")),
            message_row(session, "user", 10, content=text("第二个"), agent_meta=meta),
        ]
        result = scan_fixture(sessions, messages)

        self.assertEqual(result["waiting"], [])

    def test_peer_meta_with_source_device_not_owner(self):
        """顶部两个键都带的同伴消息不算主人已回：否则巡检自己的干预会藏掉悬空。

        顶部同时有 `origin` 与 `sourceDevice` 的实际数据目前没见过，这条是
        判法上的约定：两者并存时以 `origin` 为准（见 `meta_kind` 的 docstring）。
        保留它，是因为这是唯一一处「两个键都在」的回归位置。
        """
        session = "nnnnnnnn-eeee-4eee-8eee-eeeeeeeeeeee"
        sessions = [session_row(session)]
        both = json.dumps({
            "origin": {"kind": "session", "senderSessionId": "abc"},
            "sourceDevice": {"deviceId": "x", "platform": "desktop"},
        })
        messages = [
            message_row(session, "user", 200, content=text("先做这个"), agent_meta=owner_meta()),
            message_row(session, "assistant", 120,
                        content=text("两个方案里你倾向哪个？")),
            message_row(session, "user", 2,
                        content=text("巡检推送：接着做"), agent_meta=both),
        ]
        result = scan_fixture(sessions, messages)

        self.assertEqual(flagged_ids(result), [session])
        self.assertAlmostEqual(result["waiting"][0]["waiting_minutes"], 120, delta=0.5)


class WaitingDownstreamTest(unittest.TestCase):
    """派给下游后等回执/交付：末条不是问句也要报，已回话/已核验/定时/关单不误报。"""

    def dispatch_message(self, session, minutes_ago, target="downstream-1",
                         tool_name="mcp:cindy_helper:call_tool", content=None,
                         message=None):
        payload = {
            "toolUseId": f"tool-{session}-{minutes_ago}",
            "toolName": tool_name,
            "input": {
                "name": "send_to_session",
                "args": {
                    "target_session_id": target,
                    "message": message if message is not None else
                    "主持直发派发包：demo\n派发包落点：D:/x/dispatch-packs/demo/dispatch.md",
                },
            },
        }
        return message_row(session, "tool_use", minutes_ago,
                           content=content or json.dumps(payload, ensure_ascii=False))

    def test_waiting_downstream_is_reported_with_target_and_duration(self):
        session = "wwwwwwww-0001-4001-8001-000000000001"
        sessions = [session_row(session, title="视频主持")]
        messages = [
            message_row(session, "user", 300, content=text("把活派下去"), agent_meta=owner_meta()),
            self.dispatch_message(session, 250),
            message_row(session, "assistant", 245,
                        content=text("已派给下游脚本会话，等它改完我再复审。")),
        ]
        result = scan_fixture(sessions, messages)
        self.assertEqual([session], flagged_ids(result))
        item = result["waiting"][0]
        self.assertEqual(idle_watch.WAITING_DOWNSTREAM, item["reason"])
        self.assertEqual("downstream-1", item["waiting_for"])
        self.assertAlmostEqual(item["waiting_minutes"], 245, delta=0.5)
        self.assertTrue(item["stalled"])
        line = idle_watch.human_line(item)
        self.assertIn("WAITING_DOWNSTREAM", line)
        self.assertIn("downstream-1", line)
        self.assertEqual(1, result["summary"]["waiting_downstream"])

    def test_downstream_reply_clears_wait(self):
        session = "wwwwwwww-0002-4002-8002-000000000002"
        sessions = [session_row(session)]
        messages = [
            self.dispatch_message(session, 250),
            message_row(session, "assistant", 245, content=text("等下游回执。")),
            message_row(session, "user", 5, content=text("下游已回：改完了"),
                        agent_meta=peer_meta()),
        ]
        result = scan_fixture(sessions, messages)
        self.assertEqual([], flagged_ids(result))

    def test_verified_ledger_delivery_clears_wait(self):
        import tempfile
        session = "wwwwwwww-0003-4003-8003-000000000003"
        sessions = [session_row(session)]
        messages = [
            self.dispatch_message(session, 250),
            message_row(session, "assistant", 245, content=text("等下游回执。")),
        ]
        with tempfile.TemporaryDirectory() as tempdir:
            root = Path(tempdir)
            target = root / "成片.txt"
            target.write_text("done", encoding="utf-8")
            pack = root / "demo"
            pack.mkdir()
            (pack / "dispatch.md").write_text("x", encoding="utf-8")
            (pack / "dispatch.json").write_text(json.dumps({
                "version": 1, "slug": "demo", "session_id": session,
                "dispatched_at_ms": NOW - 250 * 60000,
                "dispatched_at": "2026-01-01T00:00:00+00:00",
                "delivery": {
                    "raw_target": str(target), "target": str(target),
                    "kind": "local", "expect_size": 4, "expect_sha256": None,
                },
            }), encoding="utf-8")
            result = scan_fixture(sessions, messages, packs_dir=root)
        self.assertEqual([], flagged_ids(result))

    def test_scheduled_downstream_wait_not_reported(self):
        """定时巡检会话自己的派发不在等下游判定里报（避免巡检库存被误报）。"""
        session = "wwwwwwww-0004-4004-8004-000000000004"
        sessions = [session_row(session, source="scheduler")]
        messages = [
            self.dispatch_message(session, 250),
            message_row(session, "assistant", 245, content=text("等下游回执。")),
        ]
        result = scan_fixture(sessions, messages)
        self.assertEqual([], flagged_ids(result))
        self.assertEqual([], result["scheduled"])

    def test_executor_receipt_to_coordinator_then_closing_not_reported(self):
        """执行会话把回执发给协调会话后正常结束：不是等下游。"""
        session = "wwwwwwww-0006-4006-8006-000000000006"
        coordinator = "coord-receipt-1"
        sessions = [session_row(session, title="CH-242 执行")]
        messages = [
            self.dispatch_message(
                session, 250, target=coordinator,
                message="CH-242 / 状态 rework / review 46fcc848-2f07-44e4"),
            message_row(session, "assistant", 245,
                        content=text("CH-242 返工提交完毕，当前状态为 awaiting_review。")),
        ]
        attempts = [(session, coordinator, "rejected", "CH-242")]
        tickets = [("CH-242", "rework")]
        result = scan_fixture(sessions, messages, attempts=attempts, tickets=tickets)
        self.assertEqual([], flagged_ids(result))

    def test_reviewer_receipt_to_coordinator_not_reported(self):
        """验收会话把 review 回执发给协调会话后正常结束：不是等下游。"""
        session = "wwwwwwww-0007-4007-8007-000000000007"
        executor = "wwwwwwww-0008-4008-8008-000000000008"
        coordinator = "coord-receipt-2"
        sessions = [session_row(session, title="CH-242 验收")]
        messages = [
            self.dispatch_message(
                session, 250, target=coordinator,
                message="CH-242 / 状态 rework / review 46fcc848"),
            message_row(session, "assistant", 245,
                        content=text("CH-242 独立验收完成，结论 reject。")),
        ]
        attempts = [(executor, coordinator, "accepted", "CH-242")]
        tickets = [("CH-242", "rework")]
        reviews = [(session, executor)]
        result = scan_fixture(sessions, messages, attempts=attempts,
                              tickets=tickets, reviews=reviews)
        self.assertEqual([], flagged_ids(result))

    def test_host_reply_to_peer_notification_then_owner_reply_not_reported(self):
        """主持收到同伴通知、回确认并答复主人：末条完整结案，不算等下游。"""
        session = "wwwwwwww-0009-4009-8009-000000000009"
        peer = "peer-notify-1"
        sessions = [session_row(session, title="PSD 主持")]
        peer_meta = json.dumps({
            "origin": {"kind": "session", "senderSessionId": peer},
        })
        messages = [
            message_row(session, "user", 300,
                        content=text("工作区机制更新，请重读并确认"),
                        agent_meta=peer_meta),
            self.dispatch_message(session, 250, target=peer,
                                  message="已重读 PRD 并确认理解。"),
            message_row(session, "assistant", 245,
                        content=text("已读并确认理解。以后每笔交付都会先核验落点再放行。")),
        ]
        result = scan_fixture(sessions, messages)
        self.assertEqual([], flagged_ids(result))

    def test_notification_with_closing_conclusion_not_reported(self):
        """主持收到同伴通知、回通知并答复主人：不是向下游派任务。"""
        session = "wwwwwwww-0010-4010-8010-000000000010"
        remote = "remote-session-2"
        sessions = [session_row(session)]
        peer_meta = json.dumps({
            "origin": {"kind": "session", "senderSessionId": remote},
        })
        messages = [
            message_row(session, "user", 300, content=text("请同步接收端进度"),
                        agent_meta=peer_meta),
            self.dispatch_message(session, 250, target=remote,
                                  message="补充：产出后请把 PNG 发到接收端。"),
            message_row(session, "assistant", 245,
                        content=text("明白，已经把接收端开好，产出后我会贴图核对版式。")),
        ]
        result = scan_fixture(sessions, messages)
        self.assertEqual([], flagged_ids(result))

    def test_dispatch_asking_for_receipt_still_reports_waiting_downstream(self):
        """A：派真任务的消息含「完成后发回执」仍报等下游，不被裸关键词排除。"""
        session = "wwwwwwww-0012-4012-8012-000000000012"
        sessions = [session_row(session)]
        messages = [
            message_row(session, "user", 300, content=text("把成片交给下游"),
                        agent_meta=owner_meta()),
            self.dispatch_message(
                session, 250, target="downstream-producer-1",
                message="把开场 15 秒重剪成温暖版，完成后发回执给我。"),
            message_row(session, "assistant", 245,
                        content=text("已派给下游制作会话，等它改完我再复审。")),
        ]
        result = scan_fixture(sessions, messages)
        self.assertEqual([session], flagged_ids(result))
        item = result["waiting"][0]
        self.assertEqual(idle_watch.WAITING_DOWNSTREAM, item["reason"])
        self.assertEqual("downstream-producer-1", item["waiting_for"])

    def test_dispatch_with_generic_arrangement_reply_still_reports_waiting_downstream(self):
        """B：末条写「已安排下游制作会话处理」不在固定等待词表里仍报等下游。"""
        session = "wwwwwwww-0013-4013-8013-000000000013"
        sessions = [session_row(session)]
        messages = [
            self.dispatch_message(
                session, 250, target="downstream-producer-2",
                message="请制作下一版样张，完成后发回执给我。"),
            message_row(session, "assistant", 245,
                        content=text("已安排下游制作会话处理。")),
        ]
        result = scan_fixture(sessions, messages)
        self.assertEqual([session], flagged_ids(result))
        item = result["waiting"][0]
        self.assertEqual(idle_watch.WAITING_DOWNSTREAM, item["reason"])
        self.assertEqual("downstream-producer-2", item["waiting_for"])

    def test_malformed_link_target_not_treated_as_downstream_wait(self):
        """把 cindy:// 分享链接误填进 target_session_id 不算派给下游会话。"""
        session = "wwwwwwww-0014-4014-8014-000000000014"
        sessions = [session_row(session)]
        messages = [
            self.dispatch_message(
                session, 250,
                target="cindy://session/remote-x?device=%5B%22dev%22%5D~~~~~~~~~~",
                message="补充：产出后请发 PNG 到接收端。"),
            message_row(session, "assistant", 245,
                        content=text("明白，已经把接收端开好。")),
        ]
        result = scan_fixture(sessions, messages)
        self.assertEqual([], flagged_ids(result))

    def test_task_dispatch_followed_by_complete_conclusion_not_reported(self):
        """即使消息像派任务，末条已是结构化结案/状态回执也不报。"""
        session = "wwwwwwww-0011-4011-8011-000000000011"
        sessions = [session_row(session)]
        messages = [
            self.dispatch_message(session, 250),
            message_row(session, "assistant", 245,
                        content=text("提交完毕，当前状态 awaiting_review，结论已写清。")),
        ]
        result = scan_fixture(sessions, messages)
        self.assertEqual([], flagged_ids(result))

    def test_structured_receipt_message_to_non_authority_still_excluded(self):
        """按消息格式识别回执：工单号 / 状态 + review 回执不是派任务。"""
        session = "wwwwwwww-0015-4015-8015-000000000015"
        sessions = [session_row(session)]
        messages = [
            self.dispatch_message(
                session, 250, target="unspecified-session",
                message="CH-242 / 状态 rework / review 46fcc848-2f07-44e4"),
            message_row(session, "assistant", 245,
                        content=text("已完成本轮处理。")),
        ]
        result = scan_fixture(sessions, messages)
        self.assertEqual([], flagged_ids(result))

    def test_closed_ticket_downstream_wait_is_history_not_wait(self):
        session = "wwwwwwww-0005-4005-8005-000000000005"
        sessions = [session_row(session, title="AW-900 执行")]
        messages = [
            self.dispatch_message(session, 250),
            message_row(session, "assistant", 245, content=text("等下游回执。")),
        ]
        attempts = [(session, None, "accepted", "AW-900")]
        tickets = [("AW-900", "done")]
        result = scan_fixture(sessions, messages, attempts=attempts, tickets=tickets)
        self.assertEqual([], flagged_ids(result))
        self.assertEqual(1, result["summary"]["skipped_closed_ticket"])


class QuestionDetectionTest(unittest.TestCase):
    """问句识别：末尾问号与「等你表态」的说法都算，收口陈述不算。"""

    def test_question_markers_and_marks(self):
        self.assertTrue(idle_watch.is_question("要不要继续？"))
        self.assertTrue(idle_watch.is_question("这一块你定"))
        self.assertTrue(idle_watch.is_question("回我一句就行"))
        self.assertTrue(idle_watch.is_question("这个怎么处理?"))
        self.assertFalse(idle_watch.is_question("已经改好了，提交完成。"))
        self.assertFalse(idle_watch.is_question(""))

    def test_markers_are_module_constants(self):
        """五个用例口径挂在常量上，改了常量就该被这条看见。"""
        for marker in ("要不要", "等你", "你定", "回一句", "需要你"):
            self.assertIn(marker, idle_watch.QUESTION_MARKERS)

    def test_real_morning_summary_is_not_question(self):
        """真实 85b1fba2 早间总结无问号、正文有「待你补的素材」、末段是路径：不是问句。"""
        self.assertFalse(idle_watch.is_question(REAL_MORNING_SUMMARY_TEXT))

    def test_real_waiting_message_is_question(self):
        """真实 3ff60bab 末条「继续等你…完成后回我一声」是真等待，仍是问句。"""
        self.assertTrue(idle_watch.is_question(REAL_WAITING_MESSAGE_TEXT))

    def test_statement_de_dai_ni_is_not_question(self):
        """陈述语境里的「待你补的素材/补充的截图」不是问句。"""
        for statement in (
            "待你补的素材已经列好。",
            "待你补充的截图在素材目录。",
            "**待你补的素材（未伪造）**：3 张脱敏舆情截图。\n\n完整记录在 `watch-state.json`。",
        ):
            self.assertFalse(idle_watch.is_question(statement))

    def test_waiting_phrase_at_closing_is_question(self):
        """收尾段真正在等用户表态（待你确认/等你回复）仍算问句；前面正文陈述不算。"""
        self.assertTrue(idle_watch.is_question("待你确认"))
        self.assertTrue(idle_watch.is_question("等你回复"))
        self.assertTrue(idle_watch.is_question("进度都梳理好了。\n\n待你确认后我再开下一包。"))
        self.assertFalse(idle_watch.is_question("进度都梳理好了。\n\n详细记录已写入文件。"))
        self.assertTrue(idle_watch.is_question("要不要继续？\n\n完整记录在 `watch-state.json`。"))

    def test_real_texts_scan_judgement(self):
        """真实文本走 scan：85b1fba2 正常总结不报，3ff60bab 真等待报 assistant_question。"""
        good = "85b1fba2-6af9-413f-980d-20f0c6f01dc8"
        waiting = "3ff60bab-71d4-483b-a7e7-4cafb70fad10"
        sessions = [
            session_row(good, title="盯紧年会视频和PSD任务进度"),
            session_row(waiting, title="小镇UGC介绍与飞书文档资源"),
        ]
        messages = [
            message_row(good, "assistant", 180, content=text(REAL_MORNING_SUMMARY_TEXT)),
            message_row(waiting, "assistant", 180, content=text(REAL_WAITING_MESSAGE_TEXT)),
        ]
        result = scan_fixture(sessions, messages)
        self.assertEqual(flagged_ids(result), [waiting])
        item = result["waiting"][0]
        self.assertEqual(item["reason"], "assistant_question")
        self.assertTrue(item["stalled"])


class MetaKindPrecedenceTest(unittest.TestCase):
    """主人 vs 同伴：只看顶部键，顶部键优先于正文内容。

    核心一条是 `test_top_level_source_device_beats_body_text`：消息正文里提到
    `agent-request` 字样、顶部却只有 `sourceDevice` 的（`a7e4ca66` 里主人手打的
    那条），子串包含判会判成 peer，把主人的话当成同伴代发的。
    """

    def owner_with_body_mention(self):
        """顶部只有 sourceDevice，正文（autoReviewUserText）里出现同名键字样。"""
        return json.dumps({
            "sourceDevice": {"deviceId": "x", "platform": "desktop"},
            "autoReviewUserText": {
                "kind": "turn",
                "plainBody": "判法改成：顶部有 origin 或 agent-request 的算同伴；"
                             "以前的写法是 '\"sourceDevice\"' in raw，现在不这么判了。",
            },
        })

    def both_keys_meta(self):
        return json.dumps({
            "origin": {"kind": "session", "senderSessionId": "7ab2590d"},
            "sourceDevice": {"deviceId": "x", "platform": "desktop"},
        })

    def test_top_level_source_device_beats_body_text(self):
        """核心：顶部 sourceDevice + 正文提到 agent-request → 仍然是 owner。"""
        meta = self.owner_with_body_mention()
        self.assertIn("agent-request", meta)
        self.assertEqual(idle_watch.meta_kind(meta), "owner")

    def test_single_top_level_keys(self):
        """三种单键：只带 origin → peer，只带 agent-request → peer，只带 sourceDevice → owner。"""
        self.assertEqual(idle_watch.meta_kind(peer_meta()), "peer")
        self.assertEqual(
            idle_watch.meta_kind(json.dumps({"agent-request": {"kind": "dispatch"}})),
            "peer")
        self.assertEqual(idle_watch.meta_kind(owner_meta()), "owner")

    def test_both_top_level_keys_is_peer(self):
        """顶部两个键都有 → peer（两者并存时以 origin 为准），键的书写顺序不影响结论。"""
        self.assertEqual(idle_watch.meta_kind(self.both_keys_meta()), "peer")
        reversed_meta = json.dumps({
            "sourceDevice": {"deviceId": "x", "platform": "desktop"},
            "origin": {"kind": "session", "senderSessionId": "7ab2590d"},
        })
        self.assertEqual(idle_watch.meta_kind(reversed_meta), "peer")

    def test_empty_and_unparsable_is_unknown(self):
        """空串、`{}`、非 JSON 文本都是 unknown：老数据按「不是主人答复」处理。"""
        for empty in ("", "   ", "{}", "not json", "{broken"):
            self.assertEqual(idle_watch.meta_kind(empty), "unknown")

    def test_nested_keys_are_not_top_level(self):
        """嵌套在正文里的同名键不算。只看顶部，这是「不被正文骗」的另一面。"""
        nested = json.dumps({"autoReviewUserText": {"plainBody": "{'origin': 1}"}})
        self.assertEqual(idle_watch.meta_kind(nested), "unknown")


class ScanScopeTest(unittest.TestCase):
    """扫描面：别的项目、归档、隐藏、rewind 掉的都不算。"""

    def test_other_workdir_and_archived_and_hidden_skipped(self):
        kept = "hhhhhhhh-8888-4888-8888-888888888888"
        sessions = [
            session_row(kept),
            session_row("iiiiiiii-9999-4999-8999-999999999999", workdir=OTHER_WORKDIR),
            session_row("jjjjjjjj-aaaa-4aaa-8aaa-aaaaaaaaaaaa", status="archived"),
            session_row("kkkkkkkk-bbbb-4bbb-8bbb-bbbbbbbbbbbb", hidden_at=stamp(10)),
        ]
        messages = [message_row(kept, "assistant", 200, content=text("你说了算？"))]
        for row in sessions[1:]:
            messages.append(message_row(row["id"], "assistant", 200, content=text("你说了算？")))
        result = scan_fixture(sessions, messages)

        self.assertEqual(flagged_ids(result), [kept])
        self.assertEqual(result["scanned"], 1)

    def test_rewound_messages_ignored(self):
        """rewind_at 不为空的是被撤回的消息，不能当成末条。"""
        session = "llllllll-cccc-4ccc-8ccc-cccccccccccc"
        sessions = [session_row(session)]
        messages = [
            message_row(session, "assistant", 200, content=text("要不要继续？")),
            message_row(session, "assistant", 5, content=text("撤回的草稿？"),
                        rewind_at=stamp(4)),
        ]
        result = scan_fixture(sessions, messages)
        self.assertEqual(flagged_ids(result), [session])
        self.assertAlmostEqual(result["waiting"][0]["waiting_minutes"], 200, delta=0.5)

    def test_closed_turn_not_flagged(self):
        """末条是我但已收口（不是问句）→ OK，不报。"""
        session = "mmmmmmmm-dddd-4ddd-8ddd-dddddddddddd"
        sessions = [session_row(session)]
        messages = [
            message_row(session, "user", 300, content=text("做完它"), agent_meta=owner_meta()),
            message_row(session, "assistant", 300, content=text("已经做完了，提交在分支上。")),
        ]
        result = scan_fixture(sessions, messages)
        self.assertEqual(result["waiting"], [])


class HistoryAndWindowTest(unittest.TestCase):
    """关单历史与超窗口：默认不报、不计入退出码，但跳过条数必须打出来。

    这一组走 `main()`：退出码与末行合计是这条规则的产出，只测 `scan()` 看不出
    「全部跳过时退出码到底是不是 0」。真实 now 走的用例不用夹具的固定 `NOW`，
    而是把消息时间相对 `idle_watch.now_ms()` 往前推。
    """

    def setUp(self):
        import tempfile

        self._tempdir = tempfile.TemporaryDirectory()
        self.tempdir = Path(self._tempdir.name)
        self.sessions_db = self.tempdir / "cindy-test.db"
        self.ticket_db = self.tempdir / "task-center.sqlite3"

    def tearDown(self):
        self._tempdir.cleanup()

    def build(self, sessions, messages, attempts=(), tickets=(), reviews=()):
        for path in (self.sessions_db, self.ticket_db):
            if path.exists():
                path.unlink()
        build_sessions_db(self.sessions_db, sessions, messages)
        build_ticket_db(self.ticket_db, attempts, tickets, reviews)

    def message(self, session_id, minutes_ago, content=None):
        """相对真实 now 的消息：走 main() 的用例不能挂在夹具的固定 NOW 上。"""
        row = message_row(session_id, "assistant", 0, content=content)
        row["created_at"] = int(idle_watch.now_ms() - minutes_ago * 60000)
        return row

    def run_scan(self, *extra):
        return run_main(["--sessions-db", str(self.sessions_db),
                         "--db", str(self.ticket_db), *extra])

    def last_line(self, out):
        return [line for line in out.splitlines() if line.strip()][-1]

    def test_closed_ticket_not_reported(self):
        """done / cancelled 的单：默认不报、不计数退出码；--include-history 才列。"""
        done_session = "pppppppp-0001-4001-8001-000000000001"
        cancelled_session = "pppppppp-0002-4002-8002-000000000002"
        sessions = [
            session_row(done_session, title="AW-015 执行"),
            session_row(cancelled_session, title="AW-027 执行"),
        ]
        messages = [
            self.message(done_session, 300, text("要不要我接着改？")),
            self.message(cancelled_session, 400, text("两个方案你挑一个？")),
        ]
        attempts = [
            (done_session, None, "accepted", "AW-015"),
            (cancelled_session, None, "superseded", "AW-027"),
        ]
        tickets = [("AW-015", "done"), ("AW-027", "cancelled")]
        self.build(sessions, messages, attempts, tickets)

        code, out, _ = self.run_scan()
        self.assertEqual(code, 0)
        self.assertEqual(
            [line for line in out.splitlines() if line.startswith("WAIT ")], [])
        self.assertNotIn(done_session, out)
        self.assertNotIn(cancelled_session, out)
        tail = self.last_line(out)
        self.assertIn("WAIT 0 条", tail)
        self.assertIn("关单历史 2 条", tail)

        # 列出来也不算进退出码：这条是 C2 的反例面。
        code, out, _ = self.run_scan("--include-history")
        self.assertEqual(code, 0)
        historical = [line for line in out.splitlines()
                      if line.startswith("HISTORICAL ")]
        self.assertEqual(len(historical), 2)
        self.assertTrue(any(done_session in line for line in historical))
        for line in historical:
            self.assertIn(idle_watch.HISTORY_CLOSED, line)
        tail = self.last_line(out)
        self.assertIn("WAIT 0 条", tail)
        self.assertIn("关单历史 2 条", tail)

        code, out, _ = self.run_scan("--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["summary"]["wait"], 0)
        self.assertEqual(payload["summary"]["skipped_closed_ticket"], 2)
        self.assertEqual(payload["summary"]["historical"], 0)
        self.assertEqual(payload["waiting"], [])

    def test_live_ticket_reported(self):
        """没关的单照报（别调成永远绿）；真活着的尝试照旧跳过。"""
        open_session = "qqqqqqqq-0001-4001-8001-000000000001"
        running_session = "qqqqqqqq-0002-4002-8002-000000000002"
        sessions = [
            session_row(open_session, title="AW-090 执行"),
            session_row(running_session, title="AW-092 执行"),
        ]
        messages = [
            self.message(open_session, 300, text("要不要继续？")),
            self.message(running_session, 300, text("要不要继续？")),
        ]
        attempts = [
            (open_session, None, "accepted", "AW-090"),
            (running_session, None, "running", "AW-092"),
        ]
        tickets = [("AW-090", "running"), ("AW-092", "running")]
        self.build(sessions, messages, attempts, tickets)

        code, out, _ = self.run_scan()
        self.assertEqual(code, 1)
        wait_lines = [line for line in out.splitlines() if line.startswith("WAIT ")]
        self.assertEqual(len(wait_lines), 1)
        self.assertIn(open_session, wait_lines[0])
        self.assertIn(" ticket_side ", wait_lines[0])
        self.assertNotIn(running_session, out)
        tail = self.last_line(out)
        self.assertIn("关单历史 0 条", tail)
        self.assertIn("在跑工单跳过 1 条", tail)

    def test_stale_beyond_window_not_reported(self):
        """超窗口（默认 24 小时）的不报、不计入退出码；窗口算等待时长，不算建档时间。"""
        stale = "rrrrrrrr-0001-4001-8001-000000000001"
        fresh = "rrrrrrrr-0002-4002-8002-000000000002"
        old_session = "rrrrrrrr-0003-4003-8003-000000000003"
        old = session_row(old_session, title="三天前建的会话")
        old["created_at"] = stamp(30 * 24 * 60)  # 很久前建档，但刚刚才问
        sessions = [session_row(stale, title="26 小时前的问句"),
                    session_row(fresh, title="2 小时前的问句"),
                    old]
        messages = [
            self.message(stale, 26 * 60, text("这个要不要改？")),
            self.message(fresh, 120, text("这个要不要改？")),
            self.message(old_session, 120, text("这个要不要改？")),
        ]
        self.build(sessions, messages)

        code, out, _ = self.run_scan()
        self.assertEqual(code, 1)
        self.assertNotIn(stale, out)
        self.assertIn(fresh, out)      # 2 小时前那条不许被漏掉
        self.assertIn(old_session, out)  # 建档早但刚问的仍要报
        tail = self.last_line(out)
        self.assertIn("WAIT 2 条", tail)
        self.assertIn("超窗口 1 条", tail)

        code, out, _ = self.run_scan("--include-history")
        self.assertEqual(code, 1)
        historical = [line for line in out.splitlines()
                      if line.startswith("HISTORICAL ")]
        self.assertEqual(len(historical), 1)
        self.assertIn(stale, historical[0])
        self.assertIn(idle_watch.HISTORY_STALE, historical[0])
        self.assertIn("超窗口 1 条", self.last_line(out))

        code, out, _ = self.run_scan("--json")
        payload = json.loads(out)
        self.assertEqual(payload["summary"]["wait"], 2)
        self.assertEqual(payload["summary"]["skipped_stale"], 1)
        self.assertEqual(payload["summary"]["skipped_closed_ticket"], 0)


class ReviewerSessionTest(unittest.TestCase):
    """验收会话属于单子侧：不并进来就会被当成主任务，闸门永久红。

    验收会话两个尝试字段都不占（`session_id` 是执行会话、`coordinator_session_id`
    是协调会话），只挂在 `reviews.reviewer_session_id` 上。这里两条用例对着改：
    ①单已关 → 归入关单历史；②单未结 → 照报（不能为了消噪声一律静音）。
    """

    def setUp(self):
        import tempfile

        self._tempdir = tempfile.TemporaryDirectory()
        self.tempdir = Path(self._tempdir.name)
        self.sessions_db = self.tempdir / "cindy-test.db"
        self.ticket_db = self.tempdir / "task-center.sqlite3"

    def tearDown(self):
        self._tempdir.cleanup()

    def build(self, sessions, messages, attempts=(), tickets=(), reviews=()):
        for path in (self.sessions_db, self.ticket_db):
            if path.exists():
                path.unlink()
        build_sessions_db(self.sessions_db, sessions, messages)
        build_ticket_db(self.ticket_db, attempts, tickets, reviews)

    def message(self, session_id, minutes_ago, content=None):
        row = message_row(session_id, "assistant", 0, content=content)
        row["created_at"] = int(idle_watch.now_ms() - minutes_ago * 60000)
        return row

    def run_scan(self, *extra):
        return run_main(["--sessions-db", str(self.sessions_db),
                         "--db", str(self.ticket_db), *extra])

    def last_line(self, out):
        return [line for line in out.splitlines() if line.strip()][-1]

    def fixture(self, ticket_state, attempt_state):
        executor = "ssssssss-0001-4001-8001-000000000001"
        reviewer = "ssssssss-0002-4002-8002-000000000002"
        sessions = [
            session_row(executor, title="AW-095 执行"),
            session_row(reviewer, title="AW-095 独立验收"),
        ]
        messages = [
            self.message(executor, 200, text("已提交，等验收。")),
            self.message(reviewer, 100, text("要不要我把第三条条件再跑一遍？")),
        ]
        attempts = [(executor, None, attempt_state, "AW-095")]
        self.build(sessions, messages, attempts, [("AW-095", ticket_state)],
                   [(reviewer, executor)])
        return executor, reviewer

    def test_done_ticket_reviewer_is_history(self):
        """①单已 done：默认不报、不进退出码；--include-history 里出现且标 HISTORICAL。"""
        _, reviewer = self.fixture("done", "accepted")

        code, out, _ = self.run_scan()
        self.assertEqual(code, 0)
        self.assertNotIn(reviewer, out)
        self.assertEqual(
            [line for line in out.splitlines() if line.startswith("WAIT ")], [])
        tail = self.last_line(out)
        self.assertIn("主任务 0 条", tail)
        self.assertIn("关单历史 1 条", tail)

        code, out, _ = self.run_scan("--include-history")
        self.assertEqual(code, 0)
        historical = [line for line in out.splitlines()
                      if line.startswith("HISTORICAL ")]
        self.assertEqual(len(historical), 1)
        self.assertIn(reviewer, historical[0])
        self.assertIn(idle_watch.HISTORY_CLOSED, historical[0])
        self.assertIn(" ticket_side ", historical[0])

        code, out, _ = self.run_scan("--json")
        payload = json.loads(out)
        self.assertEqual(payload["summary"]["wait"], 0)
        self.assertEqual(payload["summary"]["main_task"], 0)
        self.assertEqual(payload["summary"]["skipped_closed_ticket"], 1)

    def test_awaiting_review_ticket_reviewer_still_reported(self):
        """②单未结（awaiting_review）：验收会话等人的那句照报，不能被吞掉。

        夹具把尝试写成 `submitted`——它在「活着的尝试」名单里。验收会话不该因此
        被当作「沉默归工单流程管」：验收会话不是执行会话，这里必须报。
        """
        executor, reviewer = self.fixture("awaiting_review", "submitted")

        code, out, _ = self.run_scan()
        self.assertEqual(code, 1)
        wait_lines = [line for line in out.splitlines() if line.startswith("WAIT ")]
        self.assertEqual(len(wait_lines), 1)
        self.assertIn(reviewer, wait_lines[0])
        self.assertIn(" ticket_side ", wait_lines[0])
        self.assertNotIn(executor, out)  # 执行会话绑在活着的尝试上，照旧跳过
        tail = self.last_line(out)
        self.assertIn("主任务 0 条", tail)
        self.assertIn("单子侧 1 条", tail)
        self.assertIn("关单历史 0 条", tail)
        self.assertIn("在跑工单跳过 1 条", tail)


class ScheduledSessionTest(unittest.TestCase):
    """定时任务自己开的会话单列一档：判据是 `sessions.source`，不是标题前缀。

    现场（2026-11-25）：巡检每 10 分钟开一个新会话、每个都留一句问话，22 条 WAIT
    里 21 条是它，真正在等人的那条要人从一堆噪音里挑。这一档必须仍然可见（巡检
    自己卡住了也是问题），只是单列目录 + 单独计数、不进退出码。反例是「一滤了之」：
    直接删掉不打印、不计数，名单干净了，「巡检自己卡住了」也一起消失。

    两个必的用例对着 C4：「定时会话以问句收尾」与「主任务以问句收尾」各一次。
    """

    SCHEDULER_TITLE = "[Schedule] AI工作区 · 巡检与唤醒（只读·每10分钟）"

    def setUp(self):
        import tempfile

        self._tempdir = tempfile.TemporaryDirectory()
        self.tempdir = Path(self._tempdir.name)
        self.sessions_db = self.tempdir / "cindy-test.db"
        self.ticket_db = self.tempdir / "task-center.sqlite3"

    def tearDown(self):
        self._tempdir.cleanup()

    def build(self, sessions, messages, attempts=(), tickets=(), reviews=()):
        for path in (self.sessions_db, self.ticket_db):
            if path.exists():
                path.unlink()
        build_sessions_db(self.sessions_db, sessions, messages)
        build_ticket_db(self.ticket_db, attempts, tickets, reviews)

    def message(self, session_id, role, minutes_ago, content=None):
        """相对真实 now 的消息：走 main() 的用例不能挂在夹具的固定 NOW 上。"""
        row = message_row(session_id, role, 0, content=content)
        row["created_at"] = int(idle_watch.now_ms() - minutes_ago * 60000)
        return row

    def run_scan(self, *extra):
        return run_main(["--sessions-db", str(self.sessions_db),
                         "--db", str(self.ticket_db), *extra])

    def last_line(self, out):
        return [line for line in out.splitlines() if line.strip()][-1]

    def test_scheduled_session_question_goes_to_its_own_tier(self):
        """定时会话以问句收尾：不进 WAIT 名单，进 SCHEDULED 档并被单独计数。"""
        scheduled = "tttttttt-0001-4001-8001-000000000001"
        self.build(
            [session_row(scheduled, title=self.SCHEDULER_TITLE, source="scheduler")],
            [self.message(scheduled, "assistant", 300,
                          text("要不要我把这轮巡检结果整理成一张表？"))],
        )

        code, out, _ = self.run_scan()
        wait_lines = [line for line in out.splitlines() if line.startswith("WAIT ")]
        scheduled_lines = [line for line in out.splitlines()
                           if line.startswith(f"{idle_watch.SCHEDULED} ")]
        self.assertEqual(wait_lines, [])              # 不混进 WAIT 名单
        self.assertEqual(len(scheduled_lines), 1)     # 但仍要看得见
        self.assertIn(scheduled, scheduled_lines[0])
        self.assertEqual(code, 0)                     # 不进退出码
        tail = self.last_line(out)
        self.assertIn("WAIT 0 条", tail)
        self.assertIn("定时巡检会话：跳过 1 条", out)   # 单独的计数行
        self.assertIn("source='scheduler'", out)

    def test_scheduled_does_not_drown_the_real_one(self):
        """主任务也以问句收尾时：WAIT 名单里只有它一条，定时那 21 条不影响退出码与计数。"""
        real = "tttttttt-0002-4002-8002-000000000002"
        scheduled_ids = [f"tttttttt-0100-4100-8100-{index:012d}" for index in range(21)]
        sessions = [session_row(real, title="台词审稿")]
        messages = [self.message(real, "assistant", 447,
                                 text("这段台词你希望我按哪版口径改？"))]
        for session_id in scheduled_ids:
            sessions.append(session_row(session_id, title=self.SCHEDULER_TITLE,
                                        source="scheduler"))
            messages.append(self.message(session_id, "assistant", 40,
                                         text("要不要我把这轮巡检结果整理成一张表？")))
        self.build(sessions, messages)

        code, out, _ = self.run_scan()
        wait_lines = [line for line in out.splitlines() if line.startswith("WAIT ")]
        self.assertEqual(len(wait_lines), 1)
        self.assertIn(real, wait_lines[0])
        self.assertNotIn("[Schedule]", wait_lines[0])
        self.assertIn(" main_task ", wait_lines[0])
        self.assertEqual(code, 1)                      # 真在等人的那条照样红
        scheduled_lines = [line for line in out.splitlines()
                           if line.startswith(f"{idle_watch.SCHEDULED} ")]
        self.assertEqual(len(scheduled_lines), 21)
        for line in scheduled_lines:
            self.assertIn("[Schedule]", line)
        self.assertIn("定时巡检会话：跳过 21 条", out)
        tail = self.last_line(out)
        self.assertIn("WAIT 1 条", tail)
        self.assertIn("主任务 1 条", tail)

        code, out, _ = self.run_scan("--json")
        payload = json.loads(out)
        self.assertEqual(len(payload["waiting"]), 1)      # 两个数组，不是一个大名单
        self.assertEqual(len(payload["scheduled"]), 21)
        self.assertEqual(payload["waiting"][0]["session_id"], real)
        self.assertEqual(payload["summary"]["wait"], 1)   # wait 只数进退出码的
        self.assertEqual(payload["summary"]["scheduled"], 21)
        # C3：两个数组相加 = 这次扫出的 WAIT 总数
        self.assertEqual(len(payload["waiting"]) + len(payload["scheduled"]),
                         payload["summary"]["total_wait"])

    def test_title_prefix_is_not_the_judgement(self):
        """标题带 `[Schedule]` 但 source 是 desktop 的照旧报 WAIT：区分靠 source，不靠标题。"""
        session = "tttttttt-0003-4003-8003-000000000003"
        self.build(
            [session_row(session, title=self.SCHEDULER_TITLE, source="desktop")],
            [self.message(session, "assistant", 90, text("这个要不要我先改？"))],
        )

        code, out, _ = self.run_scan()
        self.assertEqual(code, 1)
        wait_lines = [line for line in out.splitlines() if line.startswith("WAIT ")]
        self.assertEqual(len(wait_lines), 1)
        self.assertIn(session, wait_lines[0])
        self.assertIn("定时巡检会话：跳过 0 条", out)


class OutputAndExitCodeTest(unittest.TestCase):
    """输出形状与退出码：0 没有 WAIT，1 有 WAIT，2 库/参数有问题。"""

    def setUp(self):
        import tempfile

        self._tempdir = tempfile.TemporaryDirectory()
        self.tempdir = Path(self._tempdir.name)
        self.sessions_db = self.tempdir / "cindy-test.db"
        self.ticket_db = self.tempdir / "task-center.sqlite3"

    def tearDown(self):
        self._tempdir.cleanup()

    def write_waiting(self, minutes_ago):
        session = "nnnnnnnn-eeee-4eee-8eee-eeeeeeeeeeee"
        # 走 main() 的用例必须挂在真实 now 上：固定 NOW 与真实时间差几分钟，
        # 29 分钟的很快就变成 30 分钟。
        message = message_row(session, "assistant", 0, content=text("要不要我现在就改？"))
        message["created_at"] = int(idle_watch.now_ms() - minutes_ago * 60000)
        for path in (self.sessions_db, self.ticket_db):
            if path.exists():
                path.unlink()
        build_sessions_db(
            self.sessions_db,
            [session_row(session, title="悬空的主任务")],
            [message],
        )
        build_ticket_db(self.ticket_db)
        return session

    def test_waiting_exits_one_with_summary_last_line(self):
        session = self.write_waiting(60)
        code, out, _ = run_main(["--sessions-db", str(self.sessions_db),
                                 "--db", str(self.ticket_db)])
        self.assertEqual(code, 1)
        lines = [line for line in out.splitlines() if line.strip()]
        self.assertTrue(lines[0].startswith("WAIT "))
        self.assertIn(" main_task ", lines[0])
        self.assertIn(session, lines[0])
        self.assertIn("min ", lines[0])
        minutes = float(lines[0].split()[1].removesuffix("min"))
        self.assertGreaterEqual(minutes, 60)
        self.assertLess(minutes, 62)
        self.assertTrue(lines[-1].startswith("合计："))
        self.assertIn("WAIT 1 条", lines[-1])

    def test_thresholds_gate_and_stalled_marker(self):
        self.write_waiting(29)
        code, out, _ = run_main(["--sessions-db", str(self.sessions_db),
                                 "--db", str(self.ticket_db)])
        self.assertEqual(code, 0)
        self.assertFalse([line for line in out.splitlines() if line.startswith("WAIT ")])

        self.write_waiting(100)  # 越过 30 分钟，还没到 120
        code, out, _ = run_main(["--sessions-db", str(self.sessions_db),
                                 "--db", str(self.ticket_db)])
        self.assertEqual(code, 1)
        self.assertNotIn(idle_watch.STALLED, out)

        self.write_waiting(130)  # ≥120，另标 STALLED
        code, out, _ = run_main(["--sessions-db", str(self.sessions_db),
                                 "--db", str(self.ticket_db)])
        self.assertEqual(code, 1)
        self.assertIn(idle_watch.STALLED, out)

    def test_missing_sessions_db_exits_two(self):
        code, out, err = run_main(["--sessions-db", str(self.tempdir / "不存在.db"),
                                   "--db", str(self.ticket_db)])
        self.assertEqual(code, 2)
        self.assertIn("DB_NOT_FOUND", err)

    def test_missing_ticket_db_exits_two(self):
        self.write_waiting(60)
        code, out, err = run_main(["--sessions-db", str(self.sessions_db),
                                   "--db", str(self.tempdir / "不存在.db")])
        self.assertEqual(code, 2)
        self.assertIn("DB_NOT_FOUND", err)

    def test_json_output_is_parseable(self):
        session = self.write_waiting(60)
        code, out, _ = run_main(["--sessions-db", str(self.sessions_db),
                                 "--db", str(self.ticket_db), "--json"])
        self.assertEqual(code, 1)
        payload = json.loads(out)
        self.assertEqual(payload["summary"]["wait"], 1)
        self.assertEqual(payload["waiting"][0]["session_id"], session)
        self.assertEqual(payload["waiting"][0]["kind"], idle_watch.MAIN_TASK)

    def test_default_wait_minutes_is_30(self):
        """正面钉默认值：不传 --wait-minutes，31 分钟前的问句就算 WAIT。

        旧的 29 分钟反例把默认值改成 45 或 60 依旧是绿的（45 只会让更多用例
        变红，但 29 < 45 的反例本身不红）。这一条从正面钉：默认若是 45/60，
        31 分钟就该不报，退出码会变成 0，用例当场红。
        """
        self.assertEqual(idle_watch.parse_args([]).wait_minutes, 30)
        self.write_waiting(31)
        code, out, _ = run_main(["--sessions-db", str(self.sessions_db),
                                 "--db", str(self.ticket_db)])
        self.assertEqual(code, 1)
        self.assertTrue([line for line in out.splitlines() if line.startswith("WAIT ")])

    def test_help_lists_arguments(self):
        code, out, _ = run_main(["--help"])
        self.assertEqual(code, 0)
        for flag in ("--wait-minutes", "--sessions-db", "--db", "--workdir",
                     "--since-hours", "--include-history"):
            self.assertIn(flag, out)


class ReadOnlyTest(unittest.TestCase):
    """会话库必须只读打开：可写连接会在库上动手，这条用例钉住它。"""

    def test_read_only_connection_rejects_writes(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tempdir:
            path = Path(tempdir) / "cindy-test.db"
            build_sessions_db(path, [session_row("oooooooo-ffff-4fff-8fff-ffffffffffff")], [])
            conn = idle_watch.read_only(path)
            try:
                with self.assertRaises(sqlite3.Error):
                    conn.execute("DELETE FROM sessions")
            finally:
                conn.close()

    def test_missing_file_raises_db_not_found(self):
        with self.assertRaises(idle_watch.WatchError) as caught:
            idle_watch.read_only("C:/definitely/not/here.db")
        self.assertIn("DB_NOT_FOUND", str(caught.exception))


def _case_count():
    return unittest.TestLoader().loadTestsFromModule(sys.modules[__name__]).countTestCases()


def setUpModule():
    """把本文件的用例数单独打一行：run_tests.py 的汇总只到目录粒度。"""
    print(f"tools/test_idle_watch.py {_case_count()} 项")


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    unittest.main(verbosity=2)

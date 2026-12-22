#!/usr/bin/env python
"""派单消息的骨架：按工单号打印「库里能知道的那五行」（只读，不改库）。

**它不打印整条派单消息。** 库里只有标题、交付物、判据，生成不出「上一轮抠出来的
icon 不能用、这次不要贴 PSD」这种现场；把整条消息交给机器，等于把执行会话的上下文
抽干，那比回执漏发更贵。所以分工是死的：

- **骨架段（机器写）**：工单与项目根 / 协调会话 id（取 owner）/ 开工第一步 /
  开工方式（git 或 non_git）/ 回执怎么发。这五行只写「重读一次库仍然成立」的东西，
  `attempt_id`、commit sha、行号、`revision` 一律不出现——它们几小时内就过期。
- **现场段（人写）**：黄金圈 Why / How / What + 「最容易做歪的地方」，由协调会话
  写成一份文件、用 `--context` 传进来，工具把它**原样接在骨架段后面**，中间一条
  分隔线。派单方写什么，执行会话就看到什么，工具一个字都不改、也不润色。
- **任务编排表（PRD-001 v0.25 §22）**：传 `--orchestration <编排表> --task <任务编号>` 时校验固定字段与并行组冲突（失败非零退出、stdout 零字节），合格时自动注入本任务的结果包 / 并行组 / 写域冲突范围 / 依赖 / 回执 / 验收与开工提示；单任务简单派发可用 `--single-task-declaration "单任务串行声明：…"`；不传编排参数时按旧路径可用。校验只判结构与可机械检查的冲突，不判语义质量。
- **上下文包（PRD-001 v0.24 §21）**：用 `--context-pack` 传结构合格的上下文包（完整八块或
  `--mini-pack` 的第 1/2/4/7/8 节），或用 `--no-history --no-history-reason` 显式声明本单全新、
  无历史；两者都没有、或结构不合格（缺节、空节、裸占位、缺反例与坑、参考会话索引没写
  「看什么、别学什么」）时非零退出、stdout 零字节、stderr 点名原因。有合规包时自动注入
  上下文包指针与开工复述要求；`--cross-machine` 要求同时给 `--context-pack-url` 或
  `--context-pack-summary`（只给本机 `.data` 路径不算交付）。校验只判结构，不保证语义质量。

为什么只校验、不生成现场段：机器能判的只有「在不在、空不空、是不是纯指针」，
判不了 Why 写得好不好——那句「Why 必须能改变执行中的判断」是验收会话判的
（判据 C4 就是拦「生成器保证 Why 有效」这种话）。

    python {{WORKSPACE}}/tools/dispatch_payload.py --ticket AW-111 --context .data/untracked/AW-111/context.md
    python {{WORKSPACE}}/tools/dispatch_payload.py --ticket AW-111 --context <文件> --brief .data/untracked/briefs/<slug>/brief.md
    python {{WORKSPACE}}/tools/dispatch_payload.py --ticket AW-111 --context <文件> --json   # 给机器读

stdout 的形状（骨架段五行 + 自动生成段 + 分隔线 + 现场段原文）：

    工单：AW-111（project_id=ai-workspace，项目根 {{WORKSPACE}}）
    协调会话 id：…（tickets.owner_session_id 的原值，缺了执行会话没处回执）
    开工第一步：先用 cindy_helper 的 call_tool 调 get_current_session_id 自取 session id（原样用，不拼、不从路径猜），再跑 python {{WORKSPACE}}/tools/start_ticket.py --ticket AW-111 --session-id <自取>……
    开工方式：项目根是 git 仓库 → git worktree add .worktrees/AW-111 -b ticket/AW-111 master……
    回执怎么发：python {{WORKSPACE}}/tools/receipt_payload.py --ticket AW-111 打印 send_to_session 的完整 args
    --- 自动生成：PRD 引用与相关单（不是协调会话手写） ---
    prd_path：… / 版本行：… / 引用条目原文 / 关联单 / 最近已合并单摘要
    --- 现场段（派单人写的，不是库里的字段） ---
    Why：…
    How：…
    What：…
    最容易做歪的地方：…

取数与 `tools/receipt_payload.py` 是**同一套**：同一个库（`default_ticket_db`：本树
`.data`，在 `.worktrees/<工单号>/` 里跑则按 git 公共目录找主检出）、同一条只读连接
（`notice_payload.read_only`，不写一个字节）、同一张单、收件人取同一列
`tickets.owner_session_id`（不是 `attempts.coordinator_session_id`，那是 origin，只作
审计）。协调会话凭什么信这条命令?就凭两个工具读同一列——`record_notice` 的授权与
target 也是这一列。

**任一条件不满足时 stdout 一个字节都不打印**（没有 `--context`、文件不存在、内容为空、
缺 Why / How / What / 最容易做歪的地方 任一节、某节正文为空、Why 是纯指针、owner 为空、
没有尝试、状态不在 `dispatching` / `running`、缺或空 `prd_refs` 报 `PRD_REFS_MISSING`、
任一引用格式坏/编号与 `prd_path` 不匹配/PRD 文件读不到/条目没有定义行报
`PRD_REF_NOT_FOUND`）：打印到一半再报错，半条派单消息就会被
贴出去，那正是 NC-007 的同一种失效。原因只往 stderr 写，且点名是哪一节或哪一条引用。

退出码：0 打印骨架段 + 现场段；2 参数、库或内容不满足（原因写 stderr）。
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import brief_gate
import context_pack
import orchestration
from notice_payload import (
    PayloadError,
    default_ticket_db,
    pick_attempt,
    read_only,
    read_ticket,
)

ROOT = Path(__file__).resolve().parent.parent

DEFAULT_DB = ROOT / ".data" / "task-center.sqlite3"

# 只有这两个状态是「可以派出去」的：`dispatching` 是刚 claim、还没绑会话，
# `running` 是绑过会话在跑（recover 之后重发也走这两个）。别的状态派出去，
# 执行会话第一步 `bind_session` 就会被拒。
DISPATCHABLE_STATES = ("dispatching", "running")

# 现场段的四节。前三节是黄金圈，第四节是派单前三条质询的落点。
# key 用英文小写，报错时用中文标签点名（「缺『最容易做歪的地方』一节」）。
CONTEXT_LABELS = (
    ("why", ("why", "为什么")),
    ("how", ("how", "怎么做")),
    ("what", ("what", "交付物")),
    ("pitfall", ("最容易做歪的地方", "最容易做歪", "pitfall")),
)
REQUIRED_SECTIONS = ("why", "how", "what", "pitfall")
SECTION_NAMES = {"why": "Why", "how": "How", "what": "What",
                 "pitfall": "最容易做歪的地方"}

# 整段只写指向的几种开头：`见 PRD` / `详见工单` / `参考 docs/x.md` / `同上`……
POINTER_PREFIX = re.compile(r"^(详见|参见|参考|阅读|见下|见上|同上|如上|按|见)")
# 剩下那截允许出现的「指向对象」：编号、路径、章节号、`PRD`/`工单`/`文档` 这类名词。
REFERENCE_WORDS = {
    "prd", "工单", "文件", "文档", "上文", "下文", "附件", "本文", "本单",
    "那张单", "这张单", "以上", "上面", "下面", "节", "章", "段", "页码", "链接",
    "描述", "交付物", "判据", "第一条", "全部",
}


def is_pure_pointer(text):
    """Why 这一节是不是「整段只写指针」（例如就一句「见 PRD」）。

    判据只有一句：去掉指向动词之后，剩下的每一个词都只是「指向对象」。机器判不了
    这句话有没有用，只判它是不是一句自己的话都没有——纯指针的 Why 等于没写，因为
    执行会话据此拿不到任何能改变判断的信息。非纯指针一律放行（宁松不误杀）。
    """
    body = (text or "").strip().strip("。.；;，,、 　")
    if not body:
        return True
    if len(body) > 60:  # 一整段话不会是纯指针（指针通常很短）
        return False
    match = POINTER_PREFIX.match(body)
    if not match:
        return False
    rest = body[match.end():].strip()
    if not rest:
        return True
    tokens = [tok for tok in re.split(r"[\s，,、和与的「」『』《》():：·\-—]+", rest) if tok]
    if not tokens:
        return True
    for tok in tokens:
        low = tok.lower()
        if low in REFERENCE_WORDS:
            continue
        if any(ch.isdigit() for ch in low):  # PRD-001 / §3 / 第 2 节 / aw168-context.md
            continue
        if re.search(r"\.(md|py|json|txt|docx?|pdf)$", low):
            continue
        return False
    return True


def parse_context(raw):
    """把现场段按四个标签切成四节，返回 `{key: 正文}`。

    容忍几种常见写法：标签行前面带 `#` 或 `-`、`Why：` 与 `Why:` 都收、标签单独一行
    或标签后直接跟正文。标签之前的零散内容不参与判据（它不是四节之一，工具不替人
    决定那段算什么），但整份内容是否为空由调用方先判。
    """
    lines = raw.splitlines()
    sections = {}
    current = None
    for line in lines:
        stripped = line.strip().lstrip("#-*+> \t").strip()
        match = re.match(r"^([^:：]{1,20})[:：]\s*(.*)$", stripped)
        if match:
            label, body = match.group(1).strip(), match.group(2).strip()
            key = None
            for candidate, aliases in CONTEXT_LABELS:
                if label.lower() in aliases or any(label.lower().startswith(alias) for alias in aliases):
                    key = candidate
                    break
            if key:
                current = key
                sections.setdefault(key, [])
                if body:
                    sections[key].append(body)
                continue
        if current:
            sections[current].append(line.rstrip())
    return {key: "\n".join(parts).strip() for key, parts in sections.items()}


def check_context(raw):
    """现场段的四道校验；任一不过就抛 `PayloadError`，把缺的节名一次点全。"""
    if not (raw or "").strip():
        raise PayloadError(
            "--context 文件是空的：现场段（Why / How / What / 最容易做歪的地方）不能为空，"
            "库里生成不出这一单的现场。把黄金圈写进文件再跑"
        )
    sections = parse_context(raw)
    problems = []
    for key in REQUIRED_SECTIONS:
        name = SECTION_NAMES[key]
        body = sections.get(key, "")
        if key not in sections:
            problems.append(f"缺「{name}」一节")
        elif not body.strip():
            problems.append(f"「{name}」一节正文为空")
        elif key == "why" and is_pure_pointer(body):
            problems.append(
                f"「Why」是纯指针（整段只有「{body.strip()}」这类指向）——"
                "Why 要写这一单为什么这么做、1–2 句，能改变执行中的判断"
            )
    if problems:
        raise PayloadError(
            "--context 不满足派单消息的现场段：" + "；".join(problems)
            + "。一条消息都不打印——半条消息被贴出去比没有更贵"
        )
    return sections


def project_root_of(conn, project_id):
    """项目根：只从 `projects.root` 取，不读环境变量、不从工单号猜。

    取不到就是取不到——派单消息里的「开工方式」全靠这个目录是不是 git 仓库，
    猜一个路径进去，执行会话会在一棵不存在的树里开工。
    """
    row = conn.execute("SELECT root FROM projects WHERE id=?", (project_id,)).fetchone()
    if row is None or not (row["root"] or "").strip():
        raise PayloadError(
            f"项目 {project_id} 在库里没有登记根目录（projects.root 为空或没有这一行）："
            "派单消息里的「开工方式」无从判断。先 register_project 或 relocate_project，"
            "不要凭印象写一个路径"
        )
    return row["root"]


def repo_kind_of(root):
    """项目根是不是 git 仓库：跑一条只读的 git 命令，按退出码判，不看目录名。

    非 git 项目（例如内容型业务项目）不是错——它们的提交走
    `submit_result` 的 `repo_kind="non_git"`，两棵树都不传（AW-151）。所以这里
    给的是两条不同的开工方式，不是一条成功一条失败。
    """
    try:
        run = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--git-dir"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return "non_git"
    return "git" if run.returncode == 0 else "non_git"


def render_skeleton(ticket, project_root, repo_kind):
    """骨架段五行：工单 / 协调会话 id / 开工第一步 / 开工方式 / 回执怎么发。

    每一行都只写「重读一次库仍然成立」的东西；当前是哪一条 attempt 不进正文，
    只说「以 get_ticket 的当前 attempt 为准」——那个 id 几小时内就会过期。
    """
    ticket_id = ticket["id"]
    # 统一的路径写法：库里存的是 Windows 反斜杠，消息里给正斜杠（与本仓库文档一致，
    # 也让同一条消息在 PowerShell 与 bash 里都能原样粘贴）。
    shown_root = str(project_root).replace("\\", "/")
    if repo_kind == "git":
        how = (f"开工方式：项目根是 git 仓库 → 工作树已在 .worktrees/{ticket_id} "
               f"（分支 ticket/{ticket_id}），由 start_ticket.py 创建或复用，"
               f"之后只在这棵树里改")
    else:
        how = ("开工方式：项目根不是 git 仓库 → submit_result 传 repo_kind=non_git，"
               "head_sha/base_sha 都不传")
    return [
        f"工单：{ticket_id}（project_id={ticket['project_id']}，项目根 {shown_root}）",
        f"协调会话 id：{ticket['owner_session_id']}"
        "（tickets.owner_session_id 的原值，缺了执行会话没处回执）",
        f"开工第一步：先用 cindy_helper 的 call_tool 调 get_current_session_id"
        f"自取 session id（原样用，不拼、不从路径猜），再跑 "
        f"python {{WORKSPACE}}/tools/start_ticket.py --ticket {ticket_id} "
        f"--session-id <自取> 一条命令开工：它完成核对、幂等绑定、建或复用"
        f".worktrees/{ticket_id} 与 ticket/{ticket_id} 分支，并打印 criteria"
        f"（已到 v{ticket['criteria_version']}）、prd_refs 条目原文与回执命令；"
        f"具体 attempt 与判据以 get_ticket 读到的当前值为准"
        f"（失败非零退出且不改工单状态）",
        how,
        f"回执怎么发：python {{WORKSPACE}}/tools/receipt_payload.py --ticket {ticket_id} "
        f"打印 send_to_session 的完整 args；target_session_id 不能省，"
        f"send_to_session 要经 cindy_helper 的 call_tool 调",
        f"不确定怎么回问：遇到实质歧义先读 brief/PRD/代码仍不能定，用 `send_to_session` "
        f"给本消息的协调会话 id（owner）发消息回问（写清工单号、问题、2–4 个选项与后果、"
        f"已查事实/文件行、建议默认与影响），然后结束本轮；工单保持 running。"
        f"`ask_ticket` 仅可选记录，只在需要置 blocked 且 owner 能 `answer_ticket` 时用",
    ]


CONTEXT_SEPARATOR = "--- 现场段（派单人写的，不是库里的字段） ---"
AUTO_SEPARATOR = "--- 自动生成：PRD 引用与相关单（不是协调会话手写） ---"
BRIEF_SEPARATOR = "--- 方案简报（自动注入，不是协调会话手写） ---"
BRIEF_INJECT_SECTIONS = ("用户原话与真实目标", "边界与不做什么、风险", "执行包与顺序")


def load_brief(brief_arg):
    """读取并校验 --brief 指定的简报；未传返回 None，不合格报 PayloadError。"""
    if not brief_arg:
        return None
    path = Path(brief_arg)
    if not path.is_file():
        raise PayloadError(f"--brief 文件不存在或不可读：{brief_arg}")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise PayloadError(
            f"--brief 文件读不出来：{brief_arg}（{type(exc).__name__}: {exc}）"
        ) from exc
    _sections, problems = brief_gate.validate(text, require_two_state=True)
    if problems:
        raise PayloadError(
            f"--brief 简报结构不合格：{brief_arg}：" + "；".join(problems)
        )
    blocks = brief_gate.section_blocks(text)
    for name in BRIEF_INJECT_SECTIONS:
        if name not in blocks:
            raise PayloadError(f"--brief 简报缺少可注入的一节：{name}")
    return {"display_path": str(brief_arg), "sections": blocks}


def render_brief(brief):
    """方案简报自动段：路径 + §1 / §4 / §5 的标题与正文原文。"""
    lines = [BRIEF_SEPARATOR, f"brief_path：{brief['display_path']}"]
    for name in BRIEF_INJECT_SECTIONS:
        block = brief["sections"][name]
        lines.append(block["heading"])
        lines.append(block["body"])
    return lines

# 与 task_center 的 prd_refs 校验同一套口径：格式、文件名里的 PRD 编号、定义行。
PRD_REF_PATTERN = re.compile(r"^PRD-(\d{3})#(R|AC)(\d{2})$")
PRD_FILE_NUMBER = re.compile(r"PRD-(\d{3})(?!\d)")
VERSION_LINE = re.compile(r"^\s*-?\s*版本[：:]\s*(.+)$")
HEADING_LINE = re.compile(r"^#{1,6}\s")


def load_prd_refs(ticket):
    """读出工单的 prd_refs 并转成列表；缺列、空值或空列表都报 PRD_REFS_MISSING。"""
    if "prd_refs" not in ticket or ticket.get("prd_refs") is None:
        raise PayloadError(
            "PRD_REFS_MISSING：工单缺少 prd_refs（列不存在或为空）："
            "派发前必须声明依据 PRD 的哪些条目，一条都不打印"
        )
    raw = ticket.get("prd_refs")
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise PayloadError(
                "PRD_REFS_MISSING：工单的 prd_refs 为空：派发前必须声明依据 PRD 的哪些条目"
            )
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            raise PayloadError(
                f"PRD_REF_NOT_FOUND：prd_refs 不是合法 JSON（{exc}），无法解析引用"
            ) from exc
    if not isinstance(raw, list):
        raise PayloadError("PRD_REFS_MISSING：prd_refs 不是列表，视为没有声明引用")
    if not raw:
        raise PayloadError(
            "PRD_REFS_MISSING：工单的 prd_refs 是空列表：派发前必须声明依据 PRD 的哪些条目"
        )
    return raw


def extract_prd_refs(ticket, project_root):
    """校验并抽取每条 prd_refs 的条目原文与 PRD 版本行；任一失败报 PRD_REF_NOT_FOUND。"""
    refs = load_prd_refs(ticket)
    prd_path = (ticket.get("prd_path") or "").strip()
    file_numbers = PRD_FILE_NUMBER.findall(Path(prd_path).name)
    file_number = file_numbers[0] if file_numbers else None

    for item in refs:
        if not isinstance(item, str) or PRD_REF_PATTERN.fullmatch(item) is None:
            raise PayloadError(
                f"PRD_REF_NOT_FOUND：引用 {item!r} 格式非法"
                "（应为 PRD-<三位编号>#<R|AC><两位编号>）"
            )
        match = PRD_REF_PATTERN.fullmatch(item)
        if file_number is None or match.group(1) != file_number:
            raise PayloadError(
                f"PRD_REF_NOT_FOUND：引用 {item} 的 PRD 编号与 prd_path {prd_path} 不匹配"
                f"（文件名里的编号：{('PRD-' + file_number) if file_number else '缺失'}）"
            )

    try:
        content = (Path(project_root) / prd_path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise PayloadError(
            f"PRD_REF_NOT_FOUND：PRD 文件读不到 {prd_path}（{type(exc).__name__}: {exc}）；"
            f"无法解析引用 {', '.join(str(ref) for ref in refs)}"
        ) from exc

    lines = content.splitlines()
    version_line = None
    for line in lines:
        if VERSION_LINE.match(line):
            version_line = line.strip()
            break

    entries = []
    for item in refs:
        entry_id = item.split("#", 1)[1]
        table_pattern = re.compile(r"^\|\s*" + re.escape(entry_id) + r"\s*\|")
        heading_pattern = re.compile(
            r"^#{2,4}\s*" + re.escape(entry_id) + r"(\s|：|:|$)"
        )
        found = None
        for index, line in enumerate(lines):
            if table_pattern.match(line):
                found = line
                break
            if heading_pattern.match(line):
                body = [line]
                cursor = index + 1
                while cursor < len(lines) and not HEADING_LINE.match(lines[cursor]):
                    body.append(lines[cursor])
                    cursor += 1
                while len(body) > 1 and not body[-1].strip():
                    body.pop()
                found = "\n".join(body)
                break
        if found is None:
            raise PayloadError(
                f"PRD_REF_NOT_FOUND：引用 {item} 在 {prd_path} 里没有定义行"
                f"（只认 Markdown 表格行 | {entry_id} | 或 2–4 级标题 {entry_id}，"
                "正文里顺带提到不算）"
            )
        entries.append((item, found))

    return prd_path, version_line, entries


def related_tickets(conn, ticket_id):
    """通过 ticket_links 查本单的 blocked_by / related 关联单与当前 state；不读 rides_with。"""
    try:
        rows = conn.execute(
            "SELECT kind, CASE WHEN from_ticket=? THEN to_ticket ELSE from_ticket END AS other "
            "FROM ticket_links WHERE (from_ticket=? OR to_ticket=?) "
            "AND kind IN ('blocked_by','related') ORDER BY rowid",
            (ticket_id, ticket_id, ticket_id),
        ).fetchall()
    except sqlite3.OperationalError:
        rows = []
    result = []
    seen = set()
    for row in rows:
        key = (row["kind"], row["other"])
        if key in seen:
            continue
        seen.add(key)
        other = conn.execute(
            "SELECT state FROM tickets WHERE id=?", (row["other"],)
        ).fetchone()
        state = other["state"] if other is not None else "未知"
        result.append({"kind": row["kind"], "ticket_id": row["other"], "state": state})
    return result


def latest_merged_summary(conn, ticket_id, prd_path):
    """同一 prd_path 最近一张已合并单（不含本单）的最新一条 submissions.summary。"""
    try:
        row = conn.execute(
            "SELECT t.id AS ticket_id FROM merges m JOIN tickets t ON t.id = m.ticket_id "
            "WHERE t.prd_path=? AND t.id<>? "
            "ORDER BY m.created_at DESC, m.rowid DESC LIMIT 1",
            (prd_path, ticket_id),
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    if row is None:
        return None
    merged_ticket = row["ticket_id"]
    try:
        sub = conn.execute(
            "SELECT s.summary FROM submissions s JOIN attempts a ON a.id = s.attempt_id "
            "WHERE a.ticket_id=? ORDER BY s.rowid DESC LIMIT 1",
            (merged_ticket,),
        ).fetchone()
    except sqlite3.OperationalError:
        sub = None
    summary = None
    if sub is not None and sub["summary"] is not None:
        compact = " ".join(str(sub["summary"]).split())
        summary = compact or None
    return {"ticket_id": merged_ticket, "summary": summary}


def render_auto(prd_path, version_line, entries, links, merged):
    """自动生成段：PRD 版本与条目原文、ticket_links 相关单、最近已合并单摘要。"""
    lines = [AUTO_SEPARATOR]
    lines.append(f"prd_path：{prd_path}")
    lines.append(f"版本行：{version_line if version_line else '（PRD 文件里没有匹配到的版本行）'}")
    for ref, text in entries:
        lines.append(f"引用 {ref}：")
        lines.append(text)
    if links:
        for item in links:
            lines.append(
                f"关联单：{item['kind']} {item['ticket_id']}（state={item['state']}）"
            )
    else:
        lines.append("关联单：无（ticket_links 里没有 blocked_by / related）")
    if merged is not None:
        summary = merged.get("summary") or "（无 submissions.summary）"
        lines.append(f"最近已合并单（同 prd_path）：{merged['ticket_id']} — {summary}")
    return lines


def render(ticket, project_root, repo_kind, raw_context, auto_lines):
    """骨架段 + 自动段 + 分隔线 + 现场段原文；现场段一个字都不改。"""
    skeleton = render_skeleton(ticket, project_root, repo_kind)
    return skeleton + auto_lines + [CONTEXT_SEPARATOR, raw_context.rstrip("\n")]


def build(db_path, ticket_id, project_id, context_path, brief_path=None,
          context_pack_file=None, mini_pack=False, no_history=False,
          no_history_reason=None, cross_machine=False, context_pack_url=None,
          context_pack_summary=None, orchestration_file=None, task_id=None,
          single_task_declaration=None, orchestration_url=None,
          orchestration_summary=None):
    """把骨架段与现场段算出来；任何一处不满足都抛 `PayloadError`，不返回半条。"""
    if not ticket_id:
        raise PayloadError("必须先给工单号：--ticket <单号>")
    if not context_path:
        raise PayloadError(
            "缺 --context：现场段（Why / How / What / 最容易做歪的地方）必须由派单人写成"
            "文件传进来，库里生成不出这一单的现场；缺了它就不许发派单消息，一条都不打印"
        )
    path = Path(context_path)
    if not path.is_file():
        raise PayloadError(
            f"--context 文件不存在：{context_path}。现场段（Why / How / What / 最容易做歪的地方）"
            "必须由派单人写成文件传进来：库里生成不出这一单的现场，缺了它就不许发派单消息"
        )
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise PayloadError(f"--context 文件读不出来：{context_path}（{exc}）") from exc
    sections = check_context(raw)
    brief = load_brief(brief_path)
    try:
        pack_info = context_pack.validate_options(
            context_pack=context_pack_file,
            mini_pack=mini_pack,
            no_history=no_history,
            no_history_reason=no_history_reason,
            cross_machine=cross_machine,
            context_pack_url=context_pack_url,
            context_pack_summary=context_pack_summary,
            require=True,
        )
    except context_pack.ContextPackError as exc:
        raise PayloadError(str(exc)) from exc
    try:
        orch_info = orchestration.validate_options(
            orchestration_file=orchestration_file,
            task_id=task_id,
            single_task_declaration=single_task_declaration,
            cross_machine=cross_machine,
            orchestration_url=orchestration_url,
            orchestration_summary=orchestration_summary,
            require=False,
        )
    except orchestration.OrchestrationError as exc:
        raise PayloadError(str(exc)) from exc

    conn, how = read_only(db_path)
    try:
        ticket = read_ticket(conn, ticket_id, project_id)
        project_root = project_root_of(conn, ticket["project_id"])
        prd_path, version_line, entries = extract_prd_refs(ticket, project_root)
        links = related_tickets(conn, ticket["id"])
        merged = latest_merged_summary(conn, ticket["id"], prd_path)
    finally:
        conn.close()

    attempt = pick_attempt(ticket, None)
    owner = (ticket.get("owner_session_id") or "").strip()
    if not owner:
        raise PayloadError(
            f"工单 {ticket_id} 没有 owner（tickets.owner_session_id 为空）："
            "派单消息里「协调会话 id」那一行就无从写起，执行会话做完也没有确定的收件人。"
            "先 claim_ticket（它把 coordinator_session_id 同时写成 owner）或 "
            "take_over_ticket 接一条在跑的会话，再打印这条消息"
        )
    if ticket["state"] not in DISPATCHABLE_STATES:
        raise PayloadError(
            f"工单 {ticket_id} 当前状态是 {ticket['state']}，不在 "
            f"{'/'.join(DISPATCHABLE_STATES)} 之内：这个状态派出去，执行会话第一步 "
            "bind_session 就会被拒。先 claim_ticket 再打印"
        )

    repo_kind = repo_kind_of(project_root)
    auto_lines = render_auto(prd_path, version_line, entries, links, merged)
    if brief is not None:
        auto_lines = auto_lines + render_brief(brief)
    auto_lines = auto_lines + context_pack.render_injection(pack_info)
    if orch_info is not None:
        auto_lines = auto_lines + orchestration.render_injection(orch_info)
    lines = render(ticket, project_root, repo_kind, raw, auto_lines)
    payload = {
        "ticket": ticket_id,
        "project_id": ticket["project_id"],
        "project_root": project_root,
        "owner_session_id": owner,
        "coordinator_session_id": attempt.get("coordinator_session_id"),
        "criteria_version": ticket["criteria_version"],
        "state": ticket["state"],
        "repo_kind": repo_kind,
        "skeleton": render_skeleton(ticket, project_root, repo_kind),
        "auto_generated": auto_lines,
        "prd_path": prd_path,
        "prd_version_line": version_line,
        "prd_ref_entries": [{"ref": ref, "text": text} for ref, text in entries],
        "related_tickets": links,
        "latest_merged": merged,
        "context_path": str(context_path),
        "sections": sections,
        "lines": lines,
        "read_mode": how,
        "context_pack": {
            "mode": pack_info["mode"],
            "label": pack_info["label"],
            "path": pack_info["path"],
            "url": pack_info["url"],
            "summary": pack_info["summary"],
            "no_history_reason": pack_info["no_history_reason"],
            "cross_machine": pack_info["cross_machine"],
            "mini": pack_info["mini"],
        },
        "orchestration": None if orch_info is None else {
            "mode": orch_info["mode"],
            "label": orch_info["label"],
            "path": orch_info["path"],
            "task": orch_info["task"],
            "declaration": orch_info["declaration"],
            "url": orch_info["url"],
            "summary": orch_info["summary"],
        },
    }
    if brief is not None:
        payload["brief_path"] = brief["display_path"]
        payload["brief_sections"] = brief["sections"]
    return payload


def main(argv=None):
    try:  # Windows 控制台默认 GBK，中文说明重定向就变乱码
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

    parser = argparse.ArgumentParser(
        description="从中心库生成派单消息的骨架段，接上 --context 的现场段（只读）。")
    parser.add_argument("--ticket", required=True, help="工单号，例如 AW-111")
    # 不用 argparse 的 required：它走的是 SystemExit，报错内容混着用法说明，
    # 而这条工具的规矩是「不满足就只往 stderr 写一句原因、stdout 一个字节都没有」。
    parser.add_argument("--context", default=None,
                        help="现场段文件（Why / How / What / 最容易做歪的地方 各一节）")
    parser.add_argument("--project", default=None, help="项目标签；默认按工单号反查")
    parser.add_argument("--db", default=None,
                        help="中心库路径（默认主检出那份；在 .worktrees/<工单号>/ 里跑也能找到）")
    parser.add_argument("--brief", default=None,
                        help="方案简报文件；传入后自动在自动段注入路径与 §1/§4/§5 原文")
    context_pack.add_arguments(parser)
    orchestration.add_arguments(parser)
    parser.add_argument("--json", action="store_true", help="输出一段 JSON，给机器读")
    args = parser.parse_args(argv)

    db_path = Path(args.db) if args.db else default_ticket_db()
    try:
        payload = build(
            db_path, args.ticket, args.project, args.context, args.brief,
            context_pack_file=args.context_pack,
            mini_pack=args.mini_pack,
            no_history=args.no_history,
            no_history_reason=args.no_history_reason,
            cross_machine=args.cross_machine,
            context_pack_url=args.context_pack_url,
            context_pack_summary=args.context_pack_summary,
            orchestration_file=args.orchestration,
            task_id=args.task,
            single_task_declaration=args.single_task_declaration,
            orchestration_url=args.orchestration_url,
            orchestration_summary=args.orchestration_summary,
        )
    except PayloadError as exc:
        # 只写 stderr：stdout 空着，才不会有人把半条消息贴出去。
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for line in payload["lines"]:
            print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

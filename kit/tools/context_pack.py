#!/usr/bin/env python
"""上下文包（context pack）的结构校验与派单参数口径（PRD-001 v0.24 §21 / AW-237）。

口径依据 `PRD/PRD-001-Cindy会话工作体系.md` §21 与 `docs/context-pack-template.md`：

- 改版 / 重做 / 续做 / 换方向 / 引用既往尝试 / 跨会话接续的任务，派单前必须带一份
  通过结构校验的上下文包（完整八块，或声明使用迷你包时保留第 1、2、4、7、8 节）；
- 纯全新任务可以显式声明「本单全新、无历史」并写理由（`--no-history --no-history-reason`），
  绝不静默省略；
- 结构校验只判「节齐全、正文非空、无裸占位、反例与坑等必填节有具体内容（只写
  「无」/「没有」这类空话不算，参考会话索引允许写「无」）、参考会话索引写清
  看什么 / 别学什么（按模板填表时表头提供这两个词，数据行填内容即可）」，**不判
  语义质量、不保证内容好坏、不自动编造内容或会话 id**；
- 跨机派单（`--cross-machine`）时本机 `.data` 路径远端读不到，只给本机路径不算合格
  可读交付，必须同时给共享 / HTTP 可读地址（`--context-pack-url`）或关键摘要
  （`--context-pack-summary`）。

本模块只做共享的解析 / 校验 / 参数，不直接打印或改库；`dispatch_payload.py` 与
`start_ticket.py` 都调这里，保证两个入口口径一致。
"""
from __future__ import annotations

import re
from pathlib import Path

# (key, 标题关键词, 报错用中文名)
SECTION_DEFS = (
    ("task", ("当前任务", "用户要求"), "当前任务与用户要求"),
    ("history", ("历史时间线", "已否方向"), "历史时间线与已否方向"),
    ("positive", ("正例",), "正例参考"),
    ("negative", ("反例", "坑"), "反例与禁止重复的坑"),
    ("facts", ("权威事实", "素材索引"), "权威事实与素材索引"),
    ("sessions", ("参考会话索引",), "参考会话索引"),
    ("boundaries", ("边界与不做", "边界"), "边界与不做"),
    ("restate", ("复述",), "开工前复述要求"),
)
ALL_KEYS = tuple(item[0] for item in SECTION_DEFS)
# 迷你包：模板允许小任务保留第 1、2、4、7、8 节。
MINI_KEYS = ("task", "history", "negative", "boundaries", "restate")
KEY_LABELS = {key: label for key, _aliases, label in SECTION_DEFS}

# 裸占位：模板里用 `<...>` 标待填项，出现即说明还没写完；其余常见占位一并拦下。
PLACEHOLDER = re.compile(r"\bTODO\b|\bTBD\b|\[待定\]|\{\{[^}]*\}\}|<[^<>]{1,80}>")
HEADING = re.compile(r"^##\s+(.+?)\s*$")
NO_HISTORY_LABELS = ("本单全新、无历史", "无历史")

CONTEXT_PACK_SEPARATOR = "--- 上下文包（自动注入，不是协调会话手写） ---"
RESTATE_REQUIREMENT = (
    "开工复述要求：执行会话动笔前先读上下文包（或上面的可读地址 / 关键摘要），"
    "在开工复述或 outline 里写清会避开的旧坑（至少两条）与要借鉴的正例、"
    "已否方向里不能再走的与原因；没复述不算开工。"
)
CROSS_MACHINE_NOTE = (
    "跨机说明：远端读不到本机 .data 路径，请使用上面的可读地址或关键摘要阅读上下文包；"
    "只给本机 .data 路径不算交付。"
)


class ContextPackError(ValueError):
    """上下文包缺失或结构不合格；调用方据此非零退出、stdout 保持零字节。"""


def parse_sections(text):
    """按二级标题切段，返回原始 `{标题: 正文}`；标题之前的零散内容不参与判据。"""
    sections = {}
    current = None
    buffer = []
    for line in (text or "").splitlines():
        match = HEADING.match(line.strip())
        if match:
            if current is not None:
                sections[current] = "\n".join(buffer).strip()
            current = match.group(1).strip()
            buffer = []
        elif current is not None:
            buffer.append(line)
    if current is not None:
        sections[current] = "\n".join(buffer).strip()
    return sections


def _cleaned(body):
    """去掉 markdown 标记与标点后的有效文本（用于判空与反空话）。"""
    return re.sub(r"[#>*_`|\-\s:：，,。.；;、…（）()\[\]【】]+", "", body or "")


def _is_empty_statement(body):
    """「无」「没有」「暂无」这类空话不算写出了内容（参考会话索引的「无」另行允许）。"""
    cleaned = _cleaned(body).lower()
    if not cleaned:
        return True
    if cleaned in ("无", "没有", "暂无", "略", "na", "n/a", "none", "nil", "不适用"):
        return True
    return bool(re.fullmatch(r"(本单|本节|此项|这里)?(无|没有|暂无|略|不适用|无内容)", cleaned))


def _has_content(body):
    """去掉 markdown 标记与标点后还剩至少两个有效字符，才算「写出来了」。"""
    return len(_cleaned(body)) >= 2


def _sessions_ok(body):
    """参考会话索引：写「无」可以；写了条目就要能看出「看什么、别学什么」。

    按模板正常填表时表头已有「看什么 / 别学什么」，数据行只要填了内容即可，不要求
    数据行重复表头字面词；非表格写法才要求正文里写明这两个词。
    """
    plain = (body or "").strip().strip("。.").strip()
    if plain in ("无", "（无）"):
        return True, []
    if not _has_content(body):
        return False, []
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    table_lines = [line for line in lines if line.startswith("|")]
    if table_lines:
        header_index = None
        for index, line in enumerate(table_lines):
            if "看什么" in line and "别学什么" in line:
                header_index = index
                break
        if header_index is not None:
            data_rows = []
            for line in table_lines[header_index + 1:]:
                cells = [cell.strip() for cell in line.strip("|").split("|")]
                if cells and all(re.fullmatch(r":?-{2,}:?", cell.replace(" ", "")) for cell in cells):
                    continue
                data_rows.append(cells)
            if any(len(_cleaned(" ".join(cells))) >= 2 for cells in data_rows):
                return True, []
            return False, ["参考会话索引表格只有表头没有填内容"]
    missing = []
    if "看什么" not in body:
        missing.append("看什么")
    if "别学什么" not in body:
        missing.append("别学什么")
    return (not missing), missing


def validate_text(text, mini=False):
    """校验上下文包结构，返回 `(sections, problems)`；problems 为空才算通过。"""
    required = MINI_KEYS if mini else ALL_KEYS
    raw_sections = parse_sections(text)
    mapped = {key: None for key in ALL_KEYS}
    for title, body in raw_sections.items():
        for key, aliases, _label in SECTION_DEFS:
            if key in mapped and mapped[key] is None and any(alias in title for alias in aliases):
                mapped[key] = body
                break
    problems = []
    missing = []
    for key in required:
        label = KEY_LABELS[key]
        if mapped[key] is None:
            missing.append(label)
            continue
        body = mapped[key]
        if key == "sessions":
            # 参考会话索引允许显式写「无」（模板约定）；其余情况按表格或正文判。
            plain = body.strip().strip("。.").strip()
            if plain in ("无", "（无）"):
                continue
            ok, detail = _sessions_ok(body)
            if not ok:
                tail = "；".join(detail) if detail else "正文为空"
                problems.append(f"「{label}」{tail}")
            continue
        if _is_empty_statement(body):
            problems.append(f"「{label}」一节正文为空或只写了「无」这类空话（必须有具体内容）")
    if missing:
        problems.insert(0, "缺节：" + "、".join(missing))

    # 裸占位：整份文本里出现模板待填项就点名（不只在已有正文里找，避免藏在空节里）。
    placeholders = sorted({match.group(0) for match in PLACEHOLDER.finditer(text or "")})
    if placeholders:
        shown = "、".join(placeholders[:5])
        if len(placeholders) > 5:
            shown += f" 等 {len(placeholders)} 处"
        problems.append(f"含裸占位（还没填写）：{shown}")
    if not (text or "").strip():
        problems = ["上下文包文件是空的"]
    return {key: mapped[key] for key in required if mapped[key] is not None}, problems


def load_file(path, mini=False):
    source = Path(path)
    if not source.is_file():
        raise ContextPackError(f"--context-pack 文件不存在或不可读：{path}")
    try:
        text = source.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise ContextPackError(
            f"--context-pack 文件读不出来：{path}（{type(exc).__name__}: {exc}）"
        ) from exc
    sections, problems = validate_text(text, mini=mini)
    if problems:
        raise ContextPackError(
            f"--context-pack 不合格（{path}）：" + "；".join(problems)
            + "。一条派单消息都不打印——半条消息被贴出去比没有更贵"
        )
    return {"path": str(path), "text": text, "sections": sections, "mini": bool(mini)}


def validate_options(context_pack=None, mini_pack=False, no_history=False,
                     no_history_reason=None, cross_machine=False,
                     context_pack_url=None, context_pack_summary=None, require=True):
    """把两个入口共享的上下文包参数校验成一个事实字典。

    `require=False` 时，一个上下文包参数都没给就返回 None（供开工命令提示用）；
    给了任一参数就同样按硬规则校验。`require=True` 时什么都没给直接报缺上下文包。
    """
    provided = any((
        context_pack, no_history, context_pack_url, context_pack_summary,
    ))
    if not provided:
        if require:
            raise ContextPackError(
                "缺上下文包：既没有 --context-pack <通过结构校验的上下文包文件>，"
                "也没有显式「本单全新、无历史」声明（--no-history --no-history-reason \"理由\"）。"
                "改版 / 重做 / 续做 / 换方向 / 引用既往尝试 / 跨会话接续的任务必须编译上下文包；"
                "纯新任务也要显式声明无历史，不得静默省略。一条派单消息都不打印"
            )
        return None
    if no_history and context_pack:
        raise ContextPackError(
            "只能二选一：要么给 --context-pack 上下文包，要么给 --no-history 无历史声明，不能同传"
        )
    if no_history:
        reason = (no_history_reason or "").strip()
        if not reason:
            raise ContextPackError(
                "--no-history 需要同时写 --no-history-reason <理由>："
                "显式声明「本单全新、无历史」时要说清为什么没有历史可引用"
            )
        if PLACEHOLDER.search(reason):
            raise ContextPackError("--no-history-reason 还是模板占位，请写清具体理由")
        return {
            "mode": "no_history",
            "label": "本单全新、无历史",
            "path": None,
            "url": None,
            "summary": None,
            "no_history_reason": reason,
            "mini": False,
            "cross_machine": bool(cross_machine),
            "sections": None,
        }
    if not context_pack:
        raise ContextPackError(
            "缺上下文包文件：只给 --context-pack-url / --context-pack-summary 无法完成结构校验，"
            "请用 --context-pack <本地上下文包文件> 给出并校验八块结构"
        )
    loaded = load_file(context_pack, mini=mini_pack)
    url = (context_pack_url or "").strip() or None
    summary = (context_pack_summary or "").strip() or None
    if summary is not None and PLACEHOLDER.search(summary):
        raise ContextPackError("--context-pack-summary 还是模板占位，请写具体摘要")
    if cross_machine and not (url or summary):
        raise ContextPackError(
            "跨机派单只给本机路径不算合格可读交付（远端读不到本机 .data 路径）："
            "请加 --context-pack-url <共享 / HTTP 可读地址> 或 --context-pack-summary <关键摘要>"
        )
    return {
        "mode": "mini" if loaded["mini"] else "full",
        "label": "迷你上下文包" if loaded["mini"] else "完整上下文包",
        "path": loaded["path"],
        "url": url,
        "summary": summary,
        "no_history_reason": None,
        "mini": loaded["mini"],
        "cross_machine": bool(cross_machine),
        "sections": loaded["sections"],
    }


def render_injection(info):
    """派单消息里的上下文包自动注入段（指针 / 可读地址 / 摘要 / 复述要求）。"""
    lines = [CONTEXT_PACK_SEPARATOR]
    lines.append(f"context_pack_mode：{info['label']}")
    if info.get("path"):
        lines.append(f"context_pack_path：{info['path']}")
    if info.get("url"):
        lines.append(f"context_pack_url：{info['url']}")
    if info.get("summary"):
        compact = " ".join(str(info["summary"]).split())
        lines.append(f"context_pack_summary：{compact}")
    if info["mode"] == "no_history":
        lines.append(
            f"无历史声明：本单全新、无历史；理由：{info['no_history_reason']}"
        )
        lines.append(
            "开工复述要求：执行会话开工前确认本单无历史可引用，并在 outline 里写清"
            "为什么不需要旧上下文与自己的方法取舍。"
        )
    else:
        lines.append(RESTATE_REQUIREMENT)
    if info.get("cross_machine"):
        lines.append(CROSS_MACHINE_NOTE)
    if info["mode"] == "no_history":
        lines.append(
            "开工命令提示：运行 start_ticket.py 时带上同一份声明 "
            "--no-history --no-history-reason \"<理由>\"。"
        )
    else:
        hint = f"--context-pack {info['path']}"
        if info.get("url"):
            hint += f" --context-pack-url {info['url']}"
        if info.get("summary"):
            hint += " --context-pack-summary \"<关键摘要>\""
        if info.get("cross_machine"):
            hint += " --cross-machine"
        lines.append(f"开工命令提示：运行 start_ticket.py 时带上同一份上下文包（{hint}）。")
    return lines


def add_arguments(parser):
    """向 argparse parser 挂上上下文包相关参数（口径与 help 文案只在这里维护一次）。"""
    parser.add_argument(
        "--context-pack", default=None,
        help="上下文包文件（按 docs/context-pack-template.md 八块编写；缺失又无 --no-history 时拒绝派单）",
    )
    parser.add_argument(
        "--mini-pack", action="store_true",
        help="声明 --context-pack 是迷你包（只要求第 1、2、4、7、8 节）",
    )
    parser.add_argument(
        "--no-history", action="store_true",
        help="显式声明「本单全新、无历史」（须同时给 --no-history-reason）",
    )
    parser.add_argument(
        "--no-history-reason", default=None,
        help="无历史声明的理由（--no-history 必填）",
    )
    parser.add_argument(
        "--cross-machine", action="store_true",
        help="跨机派单：除上下文包外必须给 --context-pack-url 或 --context-pack-summary，只给本机路径不算交付",
    )
    parser.add_argument(
        "--context-pack-url", default=None,
        help="跨机可读的上下文包地址（共享目录 / HTTP 可读地址）",
    )
    parser.add_argument(
        "--context-pack-summary", default=None,
        help="跨机派单可贴进消息的关键摘要（远端读不到本机 .data 时使用）",
    )
    return parser


def from_args(args, require=True):
    return validate_options(
        context_pack=getattr(args, "context_pack", None),
        mini_pack=getattr(args, "mini_pack", False),
        no_history=getattr(args, "no_history", False),
        no_history_reason=getattr(args, "no_history_reason", None),
        cross_machine=getattr(args, "cross_machine", False),
        context_pack_url=getattr(args, "context_pack_url", None),
        context_pack_summary=getattr(args, "context_pack_summary", None),
        require=require,
    )

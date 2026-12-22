#!/usr/bin/env python
"""任务编排表的结构 / 冲突校验与派单注入口径（PRD-001 v0.25 §22 / AW-239）。

依据 `PRD/PRD-001-Cindy会话工作体系.md` §22 与 `docs/orchestration-template.md`：

- 编排表是一张固定 11 列的 Markdown 表格（任务编号 / 结果包与目标 / 输入 / 上下文包或
  无历史声明 / 产物落点与写域 / 冲突范围 / 依赖 / 并行组 / 执行设备与会话 / 回执收件人 /
  验收标准 / 停止 / 失败条件 / 状态）；缺列、缺行、空字段、裸占位、依赖/回执/验收/停止
  条件缺失都拒绝并点名。
- 并行冲突：同一并行组内两条任务的写域 / 产物规范化后相等或互为前缀必须拒绝并点名；
  同一并行组内存在（直接或传递）依赖关系必须拒绝并点名；串行或单任务编排照常通过。
- 单任务出口：`--single-task-declaration` 接受一行「单任务串行声明：…」文本（须含
  「单任务」与「串行」且非空、无裸占位），不必写完整表。
- 编排表校验与注入是可选的：未传编排参数时既有派单 / 开工流程照常走旧路径；
  传了就必须通过校验，失败非零退出、stdout 零字节。
- 只判结构与可机械检查的冲突，不判语义质量、不自动生成任务或会话 id。
"""
from __future__ import annotations

import re
from pathlib import Path

# (key, 别名，报错用中文名)
FIELDS = (
    ("task_id", ("任务编号",), "任务编号"),
    ("package", ("结果包与目标", "结果包"), "结果包与目标"),
    ("input", ("输入", "上下文包", "无历史声明"), "输入 / 上下文包或无历史声明"),
    ("scope", ("产物落点", "写域", "冲突范围"), "产物落点与写域 / 冲突范围"),
    ("deps", ("依赖",), "依赖"),
    ("group", ("并行组",), "并行组"),
    ("resource", ("执行设备与会话", "执行设备"), "执行设备与会话"),
    ("receipt", ("回执收件人", "回执"), "回执收件人"),
    ("accept", ("验收标准", "验收"), "验收标准"),
    ("stop", ("停止", "失败条件"), "停止 / 失败条件"),
    ("status", ("状态",), "状态"),
)
ALL_KEYS = tuple(item[0] for item in FIELDS)
KEY_LABELS = {key: label for key, _aliases, label in FIELDS}
# 这些字段必须写出实质内容；依赖与并行组允许「无」「串行」等显式取值。
REQUIRED_CONTENT = ("task_id", "package", "input", "scope", "resource",
                    "receipt", "accept", "stop", "status")
SERIAL_GROUP_WORDS = ("串行",)
NO_DEP_WORDS = ("无", "—", "-", "none", "n/a")

PLACEHOLDER = re.compile(r"\bTODO\b|\bTBD\b|\[待定\]|\{\{[^}]*\}\}|<[^<>]{1,80}>")
SEPARATOR_CELL = re.compile(r"^:?-{2,}:?$")
TASK_ID_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
BACKTICK_RE = re.compile(r"`([^`]+)`")

ORCHESTRATION_SEPARATOR = "--- 任务编排表（自动注入，不是协调会话手写） ---"


class OrchestrationError(ValueError):
    """编排表缺失或不合格；调用方据此非零退出、stdout 保持零字节。"""


def _cleaned(value):
    return re.sub(r"[#>*_`|\-\s:：，,。.；;、…（）()\[\]【】]+", "", value or "")


def _empty_statement(value):
    cleaned = _cleaned(value).lower()
    if not cleaned:
        return True
    if cleaned in ("无", "没有", "暂无", "略", "na", "n/a", "none", "nil", "不适用"):
        return True
    return bool(re.fullmatch(r"(本单|本节|此项|这里)?(无|没有|暂无|略|不适用|无内容)", cleaned))


def _split_row(line):
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _is_separator(cells):
    return bool(cells) and all(cell and SEPARATOR_CELL.match(cell.replace(" ", "")) for cell in cells)


def _find_header(lines):
    for index, line in enumerate(lines):
        if not line.strip().startswith("|"):
            continue
        cells = _split_row(line)
        if any("任务编号" in cell for cell in cells) and any("并行组" in cell for cell in cells):
            return index, cells
    return None, None


def _normalize_path(value):
    text = (value or "").strip().strip("`'\"“”‘’").strip()
    if not text:
        return ""
    text = text.replace("\\", "/")
    text = re.sub(r"/+", "/", text)
    text = text.lower()
    while text.startswith("./"):
        text = text[2:]
    if len(text) > 1:
        text = text.rstrip("/")
    return text


def _scope_tokens(scope_cell):
    """从写域 / 产物单元格里取出可比较的路径 / 范围令牌。"""
    cell = (scope_cell or "").strip()
    tokens = BACKTICK_RE.findall(cell)
    if not tokens:
        tokens = []
        for part in re.split(r"[；;，,、\s]+", cell):
            part = part.strip()
            if not part:
                continue
            if "/" in part or "\\" in part or "." in part or ":" in part:
                tokens.append(part)
    normalized = []
    for token in tokens:
        norm = _normalize_path(token)
        if norm and norm not in normalized:
            normalized.append(norm)
    if not normalized and cell:
        fallback = _normalize_path(cell)
        if fallback:
            normalized.append(fallback)
    return normalized


def _overlap(left, right):
    if left == right:
        return True
    if ("/" in left and "/" in right) or left.count("/") or right.count("/"):
        return right.startswith(left + "/") or left.startswith(right + "/")
    return False


def _dep_ids(deps_text):
    text = (deps_text or "").strip()
    if not text or text.lower() in NO_DEP_WORDS or text in ("无", "—", "-"):
        return []
    return TASK_ID_RE.findall(text)


def validate_text(text):
    """校验编排表文本，返回 `(tasks, problems)`；problems 为空才算通过。"""
    if not (text or "").strip():
        return [], ["编排表文件是空的"]
    lines = (text or "").splitlines()
    header_index, header = _find_header(lines)
    if header_index is None:
        return [], ["缺编排表：没有找到含固定字段表头（含「任务编号」与「并行组」列）的 Markdown 表格"]

    problems = []
    column_map = {}
    for index, cell in enumerate(header):
        for key, aliases, _label in FIELDS:
            if key in column_map:
                continue
            if any(alias in cell for alias in aliases):
                column_map[key] = index
                break
    missing_columns = [KEY_LABELS[key] for key in ALL_KEYS if key not in column_map]
    if missing_columns:
        problems.append("缺列（固定字段）：" + "、".join(missing_columns))

    tasks = []
    seen_ids = set()
    seen_any_row = False
    for raw_line in lines[header_index + 1:]:
        if not raw_line.strip():
            break
        if not raw_line.strip().startswith("|"):
            break
        cells = _split_row(raw_line)
        if _is_separator(cells):
            continue
        seen_any_row = True
        row = {}
        missing_cells = []
        for key in ALL_KEYS:
            index = column_map.get(key)
            value = cells[index].strip() if index is not None and index < len(cells) else ""
            row[key] = value
            if not value:
                missing_cells.append(KEY_LABELS[key])
        row_no = len(tasks) + 1
        label_id = row.get("task_id") or f"第{row_no}行"
        if missing_cells:
            problems.append(f"{label_id} 缺字段/空字段：" + "、".join(missing_cells))
            continue
        placeholders = sorted({match.group(0) for match in PLACEHOLDER.finditer(raw_line)})
        if placeholders:
            problems.append(f"{label_id} 含裸占位（还没填写）：" + "、".join(placeholders[:5]))
            continue
        for key in REQUIRED_CONTENT:
            if _empty_statement(row[key]):
                problems.append(f"{label_id} 的「{KEY_LABELS[key]}」是空话或占位：{row[key]!r}")
        if row["task_id"] in seen_ids:
            problems.append(f"任务编号重复：{row['task_id']}")
        seen_ids.add(row["task_id"])
        tasks.append(row)
    if not seen_any_row or not tasks:
        problems.append("编排表没有任务行（固定字段表头下至少要有 1 条任务）")
        return [], problems

    # 依赖引用与同组依赖：等所有任务编号收集齐后再判。
    ids = {row["task_id"] for row in tasks}
    dep_map = {}
    for row in tasks:
        deps = _dep_ids(row["deps"])
        dep_map[row["task_id"]] = deps
        for dep in deps:
            if dep == row["task_id"]:
                problems.append(f"{row['task_id']} 依赖了自己")
            elif dep not in ids:
                problems.append(f"{row['task_id']} 的依赖引用了不存在的任务编号：{dep}")
            elif not row["deps"].strip() or row["deps"].strip() in ("无", "—", "-"):
                pass

    # 同一并行组内存在依赖（直接或传递都算）：计算每个任务的全部祖先。
    ancestors = {}
    for task_id in ids:
        seen = set()
        stack = list(dep_map.get(task_id, []))
        while stack:
            current = stack.pop()
            if current in seen or current not in ids:
                continue
            seen.add(current)
            stack.extend(dep_map.get(current, []))
        ancestors[task_id] = seen

    def is_parallel_group(group):
        group = (group or "").strip()
        if not group or group.lower() in NO_DEP_WORDS:
            return False
        if any(word in group for word in SERIAL_GROUP_WORDS):
            return False
        return True

    groups = {}
    for row in tasks:
        if is_parallel_group(row["group"]):
            groups.setdefault(row["group"].strip(), []).append(row)

    for group_name, rows in groups.items():
        for i in range(len(rows)):
            for j in range(i + 1, len(rows)):
                left, right = rows[i], rows[j]
                left_id, right_id = left["task_id"], right["task_id"]
                if right_id in ancestors.get(left_id, set()) or left_id in ancestors.get(right_id, set()):
                    problems.append(
                        f"并行组 {group_name} 内存在依赖关系：{left_id} 与 {right_id} 不能同组并行，应改为串行"
                    )
                for a in _scope_tokens(left["scope"]):
                    for b in _scope_tokens(right["scope"]):
                        if _overlap(a, b):
                            problems.append(
                                f"并行组 {group_name} 内任务 {left_id} 与 {right_id} 写域/产物重叠：{a} 与 {b}"
                            )
                            break
                    else:
                        continue
                    break

    # 去重（同一对冲突可能由多个令牌命中），保持顺序。
    problems = list(dict.fromkeys(problems))
    return tasks, problems


def load_file(path):
    source = Path(path)
    if not source.is_file():
        raise OrchestrationError(f"--orchestration 文件不存在或不可读：{path}")
    try:
        text = source.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise OrchestrationError(
            f"--orchestration 文件读不出来：{path}（{type(exc).__name__}: {exc}）"
        ) from exc
    tasks, problems = validate_text(text)
    if problems:
        raise OrchestrationError(
            f"--orchestration 不合格（{path}）：" + "；".join(problems)
            + "。一条派单消息都不打印——半条消息被贴出去比没有更贵"
        )
    return {"path": str(path), "tasks": tasks, "task_ids": [task["task_id"] for task in tasks]}


def validate_single_task_declaration(text):
    value = (text or "").strip()
    if not value:
        raise OrchestrationError(
            "--single-task-declaration 不能为空：单任务简单派发要写一句「单任务串行声明：…」"
        )
    if PLACEHOLDER.search(value):
        raise OrchestrationError("--single-task-declaration 含裸占位，请写清真实结果包名称")
    if "单任务" not in value or "串行" not in value:
        raise OrchestrationError(
            "--single-task-declaration 要写清「单任务」与「串行」（例如：单任务串行声明：本单只有一条任务（XX），无并行依赖，无并行组；该任务串行执行）"
        )
    return value


def validate_options(orchestration_file=None, task_id=None, single_task_declaration=None,
                     cross_machine=False, orchestration_url=None, orchestration_summary=None,
                     require=False):
    """校验派单命令的编排参数，返回编排事实字典；未传任何参数且 require=False 返回 None。"""
    provided = any(value is not None for value in (
        orchestration_file, task_id, single_task_declaration,
        orchestration_url, orchestration_summary,
    ))
    if not provided:
        if require:
            raise OrchestrationError("缺编排表：多任务 / 并行派发前必须先写任务编排表（--orchestration）或单任务声明")
        return None
    if single_task_declaration is not None and orchestration_file:
        raise OrchestrationError(
            "只能二选一：要么给 --orchestration 编排表，要么给 --single-task-declaration 单任务声明，不能同传"
        )
    if single_task_declaration is not None:
        declaration = validate_single_task_declaration(single_task_declaration)
        return {
            "mode": "single",
            "label": "单任务串行声明",
            "path": None,
            "task": None,
            "declaration": declaration,
            "cross_machine": bool(cross_machine),
            "url": (orchestration_url or "").strip() or None,
            "summary": (orchestration_summary or "").strip() or None,
        }
    if not orchestration_file:
        raise OrchestrationError(
            "缺编排表文件：--task / 编排表地址或摘要都必须配合 --orchestration <编排表文件> 使用"
        )
    loaded = load_file(orchestration_file)
    if not task_id or not task_id.strip():
        raise OrchestrationError(
            "--orchestration 必须同时给 --task <任务编号>：说明这条派单消息对应编排表里的哪一条任务"
        )
    task_id = task_id.strip()
    selected = None
    for row in loaded["tasks"]:
        if row["task_id"] == task_id:
            selected = row
            break
    if selected is None:
        raise OrchestrationError(
            f"--task {task_id} 不在编排表 {orchestration_file} 里（表内任务编号：{'、'.join(loaded['task_ids'])}）"
        )
    url = (orchestration_url or "").strip() or None
    summary = (orchestration_summary or "").strip() or None
    if cross_machine and not (url or summary):
        # 编排表由协调会话保存在本机；跨机时随消息给本任务行（下面注入）即可读，
        # 因此这里不强制地址 / 摘要，只记录；模板要求每条任务上下文包可读，不把
        # 编排表当成新的跨机不可读依赖。
        pass
    return {
        "mode": "table",
        "label": "任务编排表",
        "path": loaded["path"],
        "task": selected,
        "tasks": loaded["tasks"],
        "task_ids": loaded["task_ids"],
        "declaration": None,
        "cross_machine": bool(cross_machine),
        "url": url,
        "summary": summary,
    }


def render_injection(info):
    """派单消息里的任务编排自动注入段。"""
    lines = [ORCHESTRATION_SEPARATOR]
    if info["mode"] == "single":
        lines.append("orchestration_mode：单任务串行声明")
        lines.append(f"单任务串行声明：{info['declaration']}")
        lines.append("开工提示：按单任务串行执行；若实际发现有多条任务或并行需求，回到主持补写编排表再派发。")
        return lines
    task = info["task"]
    lines.append("orchestration_mode：任务编排表")
    lines.append(f"orchestration_path：{info['path']}")
    lines.append(f"orchestration_task：{task['task_id']}")
    lines.append(f"orchestration_package：{task['package']}")
    lines.append(f"orchestration_input：{task['input']}")
    lines.append(f"orchestration_scope：{task['scope']}")
    lines.append(f"orchestration_group：{task['group']}")
    lines.append(f"orchestration_dependencies：{task['deps']}")
    lines.append(f"orchestration_resource：{task['resource']}")
    lines.append(f"orchestration_receipt：{task['receipt']}")
    lines.append(f"orchestration_acceptance：{task['accept']}")
    lines.append(f"orchestration_stop：{task['stop']}")
    lines.append(f"orchestration_status：{task['status']}")
    lines.append(
        "开工提示：按编排表本任务的写域 / 依赖 / 回执与验收执行，不越界写并行组内其他任务的冲突范围；"
        "依赖未完成不得开工；回执按本行收件人回传，不轮内 sleep 等回执。"
    )
    return lines


def add_arguments(parser):
    parser.add_argument(
        "--orchestration", default=None,
        help="任务编排表文件（docs/orchestration-template.md 的固定字段表；校验不过拒绝派单）",
    )
    parser.add_argument(
        "--task", default=None,
        help="编排表里的本任务编号（如 T1，配合 --orchestration 必填）",
    )
    parser.add_argument(
        "--single-task-declaration", default=None,
        help="单任务串行声明文本（简单派发替代编排表；须含「单任务」与「串行」）",
    )
    parser.add_argument(
        "--orchestration-url", default=None,
        help="跨机时可读的编排表地址（共享 / HTTP，可选）",
    )
    parser.add_argument(
        "--orchestration-summary", default=None,
        help="跨机时可贴进消息的编排表摘要（可选）",
    )
    return parser


def from_args(args, require=False):
    return validate_options(
        orchestration_file=getattr(args, "orchestration", None),
        task_id=getattr(args, "task", None),
        single_task_declaration=getattr(args, "single_task_declaration", None),
        cross_machine=getattr(args, "cross_machine", False),
        orchestration_url=getattr(args, "orchestration_url", None),
        orchestration_summary=getattr(args, "orchestration_summary", None),
        require=require,
    )

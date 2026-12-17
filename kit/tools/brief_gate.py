"""方案简报结构闸门：六节齐、每节正文非空、正文没有裸占位符。

用法：
    python tools/brief_gate.py <brief.md>

只查结构，不判语义质量：
1. 六个二级标题都在（标题允许带序号与标点，只要包含该节关键词）；
2. 每节正文去掉空白、标题与分隔线后仍有内容；
3. 正文没有裸占位符（TODO / TBD / 待补充 / 待定 / 占位 / {{）。

通过退出 0，stdout 输出「闸门通过」、六节名称与各节字数；内容不合格退出 1，
逐条点名缺哪一节、哪一节正文为空、哪一节含哪种占位符；文件不存在 / 读不了 /
用法错误退出 2。失败时 stdout 不输出「闸门通过」。
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# (节名, 可匹配的关键词/别名)。标题去掉序号和标点后，包含任一词即命中。
SECTIONS = (
    ("用户原话与真实目标", ("用户原话与真实目标", "用户原话", "真实目标")),
    ("现状事实与证据", ("现状事实与证据", "现状事实")),
    ("备选方案与取舍", ("备选方案与取舍", "备选方案")),
    ("边界与不做什么、风险", ("边界与不做什么", "边界与风险", "不做什么")),
    ("执行包与顺序", ("执行包与顺序", "执行包")),
    ("未决与默认值", ("未决与默认值", "未决")),
)

H2 = re.compile(r"^##\s+(.+?)\s*$")
HEADING = re.compile(r"^\s*#{1,6}\s")
HR = re.compile(r"^\s*(?:[-*_]\s*){3,}$")
LEADING_NOISE = re.compile(
    r"^\s*(?:[0-9０-９]+|[一二三四五六七八九十]+|[①-⑳])?\s*[.、．,，:：)）\-—]*\s*"
)
INLINE_CODE = re.compile(r"`[^`\n]*`")

PLACEHOLDERS = (
    ("TODO", re.compile(r"\bTODO\b", re.I)),
    ("TBD", re.compile(r"\bTBD\b", re.I)),
    ("待补充", re.compile(r"待补充")),
    ("待定", re.compile(r"待定")),
    ("占位", re.compile(r"占位")),
    ("{{", re.compile(r"\{\{")),
)

# 出现这些词的行是在说明闸门规则或引用术语，不算裸占位符。
META_WORDS = (
    "禁止",
    "不得",
    "不许",
    "不允许",
    "不能",
    "不要",
    "不含",
    "没有",
    "无裸",
    "裸占位",
    "占位符",
    "模板",
    "示意",
    "过滤",
    "拦截",
    "检出",
    "检测",
    "识别",
)


def _strip_leading_noise(text: str) -> str:
    return LEADING_NOISE.sub("", text).strip()


def match_section(heading: str):
    """把二级标题匹配到六节之一；匹配不到返回 None。"""
    cleaned = _strip_leading_noise(heading)
    for name, aliases in SECTIONS:
        if any(alias in cleaned for alias in aliases):
            return name
    return None


def scan(text: str):
    """解析简报正文，返回 (各节内容 dict[节名 -> 文本], 缺节列表, 未知节列表)。"""
    lines = text.splitlines()
    sections = {}
    missing = set(name for name, _ in SECTIONS)
    unknown = []
    current = None
    buffer = []
    for line in lines:
        h2 = H2.match(line)
        if h2:
            if current is not None:
                sections.setdefault(current, "\n".join(buffer))
            buffer = []
            current = None
            name = match_section(h2.group(1))
            if name is not None:
                missing.discard(name)
                current = name
            else:
                unknown.append(h2.group(1).strip())
            continue
        if current is not None:
            buffer.append(line)
    if current is not None:
        sections.setdefault(current, "\n".join(buffer))
    return sections, sorted(missing, key=lambda n: [s[0] for s in SECTIONS].index(n)), unknown


def body_content(raw: str) -> str:
    """去掉标题行、分隔线、空白后剩下的正文。"""
    kept = []
    for line in raw.splitlines():
        if HEADING.match(line) or HR.match(line):
            continue
        kept.append(line)
    return "\n".join(kept)


def count_chars(raw: str) -> int:
    content = body_content(raw)
    return len(re.sub(r"\s+", "", content))


def is_empty(raw: str) -> bool:
    content = body_content(raw)
    # 去掉列表符号与强调符号后还要有实字。
    stripped = re.sub(r"[\s#>*_`~\-+]+", "", content)
    return stripped == ""


def find_placeholders(raw: str):
    """返回该节正文里出现的裸占位符名称列表。"""
    found = []
    for line in body_content(raw).splitlines():
        scan_line = INLINE_CODE.sub("", line)
        if any(word in scan_line for word in META_WORDS):
            continue
        for label, pattern in PLACEHOLDERS:
            if label in found:
                continue
            if pattern.search(scan_line):
                found.append(label)
    return found


EXEC_SECTION = "执行包与顺序"
PACKAGE_MARKERS = ("包名", "对应结果", "写域", "依赖")


def _table_cells(line: str):
    text = line.strip()
    if not text.startswith("|"):
        return None
    if text.endswith("|"):
        text = text[:-1]
    text = text[1:]
    return [cell.strip() for cell in text.split("|")]


def _is_separator_row(cells):
    return bool(cells) and all(re.fullmatch(r":?-{2,}:?", cell or "") for cell in cells)


def section5_problems(raw: str):
    """检查§5 四栏结构：四列表格+数据行，或每条顶层 `- ` 列表项含四个标记。"""
    lines = raw.splitlines()
    tables = []
    current = []
    for line in lines:
        if line.strip().startswith("|"):
            current.append(line)
        elif current:
            tables.append(current)
            current = []
    if current:
        tables.append(current)
    list_items = [line for line in lines if line.startswith("- ")]

    problems = []
    valid_table = False
    for table in tables:
        rows = []
        for line in table:
            cells = _table_cells(line)
            if cells is None:
                continue
            if _is_separator_row(cells):
                continue
            rows.append(cells)
        if not rows:
            problems.append(f"§5「{EXEC_SECTION}」表格没有表头")
            continue
        header = rows[0]
        header_text = " | ".join(header)
        missing = [marker for marker in PACKAGE_MARKERS if marker not in header_text]
        if missing:
            problems.append(
                f"§5「{EXEC_SECTION}」表格缺列：{'、'.join(missing)}（表头：{header_text}）"
            )
            continue
        if len(rows) < 2:
            problems.append(f"§5「{EXEC_SECTION}」表格只有表头没有数据行")
            continue
        valid_table = True

    valid_list = False
    if list_items:
        item_problems = []
        for item in list_items:
            missing = [marker for marker in PACKAGE_MARKERS if marker not in item]
            if missing:
                preview = item.strip()
                if len(preview) > 40:
                    preview = preview[:40] + "…"
                item_problems.append(
                    f"§5「{EXEC_SECTION}」列表项缺 {'、'.join(missing)}：{preview}"
                )
        if item_problems:
            problems.extend(item_problems)
        else:
            valid_list = True

    if valid_table or valid_list:
        return []
    if not tables and not list_items:
        problems.append(
            f"§5「{EXEC_SECTION}」没有执行包：需要四列表格（包名/对应结果/写域/依赖）"
            "或每条含四个标记的顶层 `- ` 列表项"
        )
    return problems


def section_blocks(text: str):
    """返回 {节名: {"heading": 原 H2 行, "body": 原正文}}，供派单与开工注入。"""
    blocks = {}
    current = None
    heading = None
    buffer = []
    for line in text.splitlines():
        h2 = H2.match(line)
        if h2:
            if current is not None:
                blocks[current] = {"heading": heading, "body": "".join(buffer).strip("\n")}
            buffer = []
            heading = None
            current = None
            name = match_section(h2.group(1))
            if name is not None:
                current = name
                heading = line
            continue
        if current is not None:
            buffer.append(line + "\n")
    if current is not None:
        blocks[current] = {"heading": heading, "body": "".join(buffer).strip("\n")}
    return blocks


def validate(text: str):
    """对简报全文做结构校验，返回 (各节内容, 问题列表)。"""
    sections, missing, _unknown = scan(text)
    problems = []
    for name in missing:
        problems.append(f"缺少一节：{name}")
    for name, _aliases in SECTIONS:
        if name in missing:
            continue
        raw = sections.get(name, "")
        if is_empty(raw):
            problems.append(f"正文为空：{name}")
            continue
        placeholders = find_placeholders(raw)
        if placeholders:
            problems.append(f"含占位符（{name}）：{'、'.join(placeholders)}")
    if EXEC_SECTION not in missing and not is_empty(sections.get(EXEC_SECTION, "")):
        problems.extend(section5_problems(sections.get(EXEC_SECTION, "")))
    return sections, problems


def main_worktree_root():
    """若当前是链接工作树，返回主检出根；否则返回本仓库根。"""
    try:
        proc = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "--git-common-dir"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode == 0 and proc.stdout.strip():
            common = Path(proc.stdout.strip())
            if not common.is_absolute():
                common = (ROOT / common).resolve()
            candidate = common.parent
            if candidate.exists():
                return candidate
    except OSError:
        pass
    return ROOT


def resolve_input(arg: str) -> Path:
    path = Path(arg)
    if path.exists():
        return path
    if not path.is_absolute():
        candidate = main_worktree_root() / path
        if candidate.exists():
            return candidate
    return path


def usage(stream=sys.stdout):
    print("用法：python tools/brief_gate.py <brief.md>", file=stream)


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args in (["-h"], ["--help"]):
        usage(sys.stderr if not args else sys.stdout)
        return 0 if args else 2
    if len(args) != 1 or args[0].startswith("-"):
        usage(sys.stderr)
        return 2

    path = resolve_input(args[0])
    if not path.is_file():
        print(f"闸门未通过：文件不存在或不可读：{args[0]}", file=sys.stderr)
        return 2
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        print(f"闸门未通过：无法以 UTF-8 读取 {args[0]}：{exc}", file=sys.stderr)
        return 2

    sections, problems = validate(text)

    if problems:
        print(f"闸门未通过：共 {len(problems)} 处问题", file=sys.stderr)
        for item in problems:
            print(f"- {item}", file=sys.stderr)
        return 1

    print("闸门通过：六节齐全且正文非空")
    for name, _aliases in SECTIONS:
        print(f"- {name}：{count_chars(sections.get(name, ''))} 字")
    return 0


if __name__ == "__main__":
    sys.exit(main())

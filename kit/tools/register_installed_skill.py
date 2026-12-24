#!/usr/bin/env python3
"""校验并按 skill 名登记 `.agents/skills/skill-routing/installed-skills.md` 的处置行。

它是「在工单分支里把已装 skill 登记行进仓库」的确定性助手，不是工单替代品：

- 只读写指定的处置表文件（默认仓库内 `installed-skills.md`），不碰
  `~/.agents/skills` 安装位、不自动 `git commit`、不自动开单、不替代 `work_gate`；
- 默认追加一行；同名行已存在时报重复并非零退出，只有显式 `--update` 才原地更新；
- 校验 5 列表格（已装 skill / 来源 / 处置 / 节点或项目面 / 说明），拒绝空名、
  非法处置、缺字段、竖线或换行，任何拒绝都不改文件；
- `--dry-run` 只做全部校验并打印将要做的事，不落盘；
- 写入用同目录临时文件 + `os.replace` 原子替换，失败清理临时文件、原文件不变。

用法（在 ai-workspace 工单分支内）：

    python tools/register_installed_skill.py \\
        --name <skill 名> --source 本机通用 --disposition 明确不接 \\
        --target "业务项目面：..." --note "..." --dry-run

    python tools/register_installed_skill.py ... --update
    python tools/register_installed_skill.py ... --file <临时处置表路径>

退出码：0 校验通过并已写入（或 dry-run 通过）；1 校验/格式/重复等业务拒绝；
2 参数用法或读写文件失败。
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
from pathlib import Path

DEFAULT_FILE = (
    Path(__file__).resolve().parent.parent
    / ".agents"
    / "skills"
    / "skill-routing"
    / "installed-skills.md"
)
HEADER = ["已装 skill", "来源", "处置", "节点 / 项目面", "说明"]
NODE_ID = re.compile(r"^N(0[1-9]|[12]\d|3[01])$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


class RegistrationError(ValueError):
    """输入或处置表格式不合格；调用方据此非零退出且不写文件。"""


def _utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def cells_of(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def is_separator(cells: list[str]) -> bool:
    return bool(cells) and all(cell and set(cell) <= set("|-: ") for cell in cells)


def validate_fields(name: str, source: str, disposition: str, target: str, note: str) -> None:
    fields = {
        "name": name,
        "source": source,
        "disposition": disposition,
        "target": target,
        "note": note,
    }
    for key, value in fields.items():
        if value is None or not value.strip():
            raise RegistrationError("%s 不能为空" % key)
        if any(ch in value for ch in ("\r", "\n", "|")):
            raise RegistrationError("%s 不能包含换行或竖线：%r" % (key, value))
    if not NAME_RE.match(name.strip()):
        raise RegistrationError("skill 名只接受字母数字开头及字母数字/下划线/点/连字符：%r" % name)
    disposition = disposition.strip()
    if disposition == "接入":
        tokens = [token for token in re.split(r"[\s,、/]+", target.strip()) if token]
        if not tokens:
            raise RegistrationError("处置为「接入」时节点列必须写明 N01–N31 节点编号")
        bad = [token for token in tokens if not NODE_ID.match(token)]
        if bad:
            raise RegistrationError(
                "处置为「接入」时节点列只接受 N01–N31 节点编号，不合格：%s" % " ".join(bad)
            )
    elif disposition == "明确不接":
        if not target.strip():
            raise RegistrationError("处置为「明确不接」时必须写明它属于哪个项目面")
    else:
        raise RegistrationError("处置只能是「接入」或「明确不接」，收到：%r" % disposition)


def build_row(name: str, source: str, disposition: str, target: str, note: str) -> str:
    return "| %s | %s | %s | %s | %s |" % (
        name.strip(),
        source.strip(),
        disposition.strip(),
        target.strip(),
        note.strip(),
    )


def _find_table(lines: list[str]) -> tuple[int, int, list[int]]:
    """返回 (表头行索引, 表格结束索引, 数据行索引列表)。"""
    in_section = False
    heading_index = None
    for index, raw in enumerate(lines):
        stripped = raw.strip()
        if stripped.startswith("#"):
            in_section = stripped.startswith("## ") and "处置表" in stripped
            if in_section:
                heading_index = index
            continue
        if not in_section:
            continue
        cells = cells_of(stripped)
        if stripped.startswith("|") and cells and cells[0] == "已装 skill":
            header_index = index
            break
    else:
        raise RegistrationError("找不到「处置表」下的 `已装 skill` 表头")

    header_cells = cells_of(lines[header_index])
    if header_cells != HEADER:
        raise RegistrationError(
            "处置表表头应为 5 列 %s，实际：%s" % (" / ".join(HEADER), " / ".join(header_cells))
        )
    if header_index + 1 >= len(lines):
        raise RegistrationError("处置表缺分隔行")
    separator_cells = cells_of(lines[header_index + 1])
    if len(separator_cells) != 5 or not is_separator(separator_cells):
        raise RegistrationError(
            "处置表分隔行应为 5 列，实际 %d 列：%s"
            % (len(separator_cells), lines[header_index + 1])
        )

    row_indexes: list[int] = []
    index = header_index + 2
    while index < len(lines):
        stripped = lines[index].strip()
        if not stripped.startswith("|"):
            break
        cells = cells_of(stripped)
        if len(cells) != 5:
            raise RegistrationError(
                "处置表第 %d 行应为 5 列，实际 %d 列：%s" % (index + 1, len(cells), lines[index])
            )
        if is_separator(cells):
            raise RegistrationError("处置表第 %d 行出现了多余的分隔行" % (index + 1))
        row_indexes.append(index)
        index += 1
    end_index = index
    return header_index, end_index, row_indexes


def plan_update(text: str, name: str, source: str, disposition: str,
                target: str, note: str, update: bool) -> tuple[str, str]:
    """返回 (new_text, action)；只做纯文本变换，不写盘。"""
    validate_fields(name, source, disposition, target, note)
    newline = "\r\n" if "\r\n" in text else "\n"
    trailing_newline = text.endswith(("\n", "\r"))
    lines = text.splitlines()
    _header, end_index, row_indexes = _find_table(lines)

    matches: list[int] = []
    for row_index in row_indexes:
        cells = cells_of(lines[row_index])
        if cells[0] == name.strip():
            matches.append(row_index)
    if len(matches) > 1:
        raise RegistrationError("处置表里 skill %s 已有 %d 行重复" % (name, len(matches)))

    row = build_row(name, source, disposition, target, note)
    if matches:
        if not update:
            raise RegistrationError(
                "skill %s 已在处置表中（第 %d 行）；要修改已有行请显式传 --update"
                % (name, matches[0] + 1)
            )
        line_index = matches[0]
        lines[line_index] = row
        action = "update"
    else:
        if update:
            raise RegistrationError("skill %s 不在处置表中，--update 只能更新已有行" % name)
        lines.insert(end_index, row)
        action = "append"

    new_text = newline.join(lines)
    if trailing_newline:
        new_text += newline
    return new_text, action


def atomic_write(path: Path, text: str) -> None:
    directory = path.parent
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(directory))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


def register(path: Path, name: str, source: str, disposition: str,
             target: str, note: str, update: bool = False,
             dry_run: bool = False) -> tuple[str, str]:
    """校验并按需原子写入；返回 (action, row)。"""
    if not path.is_file():
        raise OSError("处置表文件不存在：%s" % path)
    text = path.read_text(encoding="utf-8")
    new_text, action = plan_update(text, name, source, disposition, target, note, update)
    if not dry_run:
        atomic_write(path, new_text)
    return action, build_row(name, source, disposition, target, note)


def main(argv: list[str] | None = None) -> int:
    _utf8_streams()
    parser = argparse.ArgumentParser(
        description="校验并登记 installed-skills.md 的已装 skill 处置行（不自动提交/开单）"
    )
    parser.add_argument("--file", type=Path, default=DEFAULT_FILE,
                        help="处置表路径（默认仓库内 .agents/skills/skill-routing/installed-skills.md）")
    parser.add_argument("--name", required=True, help="已装 skill 名称（唯一键）")
    parser.add_argument("--source", required=True, help="来源列，如 本机通用 / 本仓库 / Cindy 托管")
    parser.add_argument("--disposition", required=True, help="处置列：接入 或 明确不接")
    parser.add_argument("--target", required=True,
                        help="节点列（接入时写 N01–N31）或项目面（明确不接时写项目面）")
    parser.add_argument("--note", required=True, help="说明列")
    parser.add_argument("--update", action="store_true", help="按 skill 名原地更新已有行")
    parser.add_argument("--dry-run", action="store_true", help="只校验并打印计划，不改写文件")
    args = parser.parse_args(argv)

    try:
        action, row = register(
            args.file, args.name, args.source, args.disposition,
            args.target, args.note, update=args.update, dry_run=args.dry_run,
        )
    except RegistrationError as exc:
        print("拒绝：%s" % exc, file=sys.stderr)
        return 1
    except OSError as exc:
        print("读写失败：%s" % exc, file=sys.stderr)
        return 2

    prefix = "[dry-run] " if args.dry_run else ""
    verb = "追加" if action == "append" else "更新"
    print("%s%s %s：%s" % (prefix, verb, args.file, row))
    return 0


if __name__ == "__main__":
    sys.exit(main())

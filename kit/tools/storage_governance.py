#!/usr/bin/env python
"""R7 存储治理：会话日志与 `.data/untracked/` 的清点账本、可逆归档/压缩与清单找回。

为什么要有这个脚本：会话日志与 `.data/untracked/` 里的取证/临时输出会持续累积，
但直接删文件既危险又不可追溯。PRD-018 v0.1 R7 / AC06–AC07 的口径只有一条：
**先清点、再清单、后归档；任何被挪动的文件都能按清单逐项找回；永久删除不在本脚本范围。**

动作面只有这些（没有任何永久删除的实现）：

    inventory        清点：只读扫描两个来源（`.data/untracked/` 与会话日志目录），
                     打印每个文件的来源、大小、修改时间与分类，不写不挪不删
    manifest         清单：清点结果落成 manifest JSON（记录来源、目标路径、sha256），
                     此时原文件仍在原地
    archive          归档：移动原文件到归档目录，逐项写账本与 manifest
    compress         压缩：gzip 写入归档目录，校验压缩包可还原且 sha256 一致后才移除原件，
                     同样逐项写账本与 manifest
    restore          找回：按 manifest 把归档/压缩文件逐项还原到原路径并核对 sha256
    deletion-request 删除诉求登记：只往账本写一条 `pending-confirmation` 记录，
                     文件一个字节都不动；真要永久删除必须另开议题并有人明确确认

默认运行（不带动作参数，等价于 `--dry-run`）只做清点并打印清单，**不移动、不删除任何文件，
也不创建归档目录或账本**。归档/压缩/找回都不会碰工单库业务记录、会话原文内容或仓库历史；
清点范围只限那两个来源目录，`.git`、工单库文件（如 `.data/task-center.sqlite3`）不在清单里。
不新增定时任务，不启动常驻服务；脚本只在人明确调用时运行一次。

用法（仓库根 {{WORKSPACE}}）：

    python tools/storage_governance.py                    # 默认 --dry-run：只清点、打印清单
    python tools/storage_governance.py --dry-run
    python tools/storage_governance.py --manifest         # 清点并写 manifest，不移动文件
    python tools/storage_governance.py --archive          # 清点 → 写 manifest → 移动归档
    python tools/storage_governance.py --archive --compress
    python tools/storage_governance.py --archive --manifest <manifest.json>
    python tools/storage_governance.py --restore <manifest.json>
    python tools/storage_governance.py --request-deletion <路径> --reason "理由"
    python tools/storage_governance.py --root <仓库根> --sessions-dir <目录>

退出码：0 成功；1 操作失败（找回冲突、校验失败）；2 参数或环境错误。
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent

CATEGORY_UNTRACKED = "untracked"
CATEGORY_SESSION = "session-log"
CATEGORIES = (CATEGORY_UNTRACKED, CATEGORY_SESSION)

ACTION_ARCHIVE = "archive"
ACTION_COMPRESS = "compress"
ACTION_RESTORE = "restore"
ACTION_DELETION_REQUEST = "deletion-request"

# 动作白名单：这里没有、也不会出现 permanent-delete 之类的动作。
ACTION_KINDS = (
    "inventory",
    "manifest",
    ACTION_ARCHIVE,
    ACTION_COMPRESS,
    ACTION_RESTORE,
    ACTION_DELETION_REQUEST,
)

LEDGER_FILENAME = "storage-ledger.jsonl"
ARCHIVE_DIRNAME = "storage-archive"
MANIFEST_DIRNAME = "manifests"

# 明确不允许进入清点/移动范围的名字（保护工单库与仓库历史；来源目录本身已隔离，
# 这里再挡一层，避免调用方把 --untracked-dir 指到仓库根时误扫）。
PROTECTED_NAMES = frozenset({".git", "task-center.sqlite3", "task-center.sqlite3-wal",
                             "task-center.sqlite3-shm"})


class GovernanceError(RuntimeError):
    """参数或执行层面的失败；CLI 映射成非零退出码。"""


def cindy_home() -> Path:
    override = os.environ.get("CINDY_HOME")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "Cindy"
    return Path.home() / "AppData" / "Roaming" / "Cindy"


def default_sessions_dir() -> Path:
    """会话日志目录：`%APPDATA%/Cindy/pi-agent-home/sessions`（可用 CINDY_HOME 覆盖）。"""
    return cindy_home() / "pi-agent-home" / "sessions"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_protected(path: Path) -> bool:
    return any(part in PROTECTED_NAMES for part in path.parts)


def _walk_regular_files(base: Path, suffix: str | None = None):
    """递归列出 base 下的普通文件（不跟随符号链接），按相对路径排序。"""
    if not base.is_dir():
        return
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in PROTECTED_NAMES)
        for name in sorted(filenames):
            if suffix and not name.endswith(suffix):
                continue
            path = Path(dirpath) / name
            if path.is_symlink() or not path.is_file() or _is_protected(path):
                continue
            yield path


def scan_inventory(root: Path, sessions_dir: Path, untracked_dir: Path | None = None,
                   categories=CATEGORIES, older_than_days: float | None = None,
                   now: float | None = None) -> list[dict]:
    """只读清点：返回两个来源里的文件清单，不写盘、不移动任何文件。

    `older_than_days` 只影响清单里的 `eligible` 标记与归档选材；默认 None 表示全部可选。
    """
    root = Path(root)
    untracked = Path(untracked_dir) if untracked_dir else root / ".data" / "untracked"
    sessions = Path(sessions_dir)
    current = time.time() if now is None else now
    entries: list[dict] = []
    sources = {
        CATEGORY_UNTRACKED: (untracked, None),
        CATEGORY_SESSION: (sessions, ".jsonl"),
    }
    for category in categories:
        if category not in sources:
            raise GovernanceError(f"未知来源分类：{category}")
        base, suffix = sources[category]
        for path in _walk_regular_files(base, suffix):
            if suffix is None and any(
                part == ARCHIVE_DIRNAME or part == LEDGER_FILENAME for part in path.parts
            ):
                continue
            stat = path.stat()
            age_days = (current - stat.st_mtime) / 86400.0
            eligible = older_than_days is None or age_days >= older_than_days
            entries.append({
                "category": category,
                "source_root": str(base),
                "path": str(path),
                "relative": path.relative_to(base).as_posix(),
                "size": stat.st_size,
                "mtime": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                "age_days": round(age_days, 3),
                "eligible": eligible,
            })
    entries.sort(key=lambda item: (item["category"], item["relative"]))
    return entries


def format_inventory(entries: list[dict], root: Path, sessions_dir: Path,
                     untracked_dir: Path) -> str:
    lines = [
        "存储清点（只读，不移动不删除任何文件）",
        f"仓库根：{root}",
        f"来源：{untracked_dir}（{CATEGORY_UNTRACKED}） / {sessions_dir}（{CATEGORY_SESSION}）",
    ]
    total = 0
    by_cat: dict[str, int] = {}
    for entry in entries:
        total += entry["size"]
        by_cat[entry["category"]] = by_cat.get(entry["category"], 0) + 1
        mark = "" if entry["eligible"] else "（未达年龄阈值）"
        lines.append(
            f"  [{entry['category']}]\t{entry['size']}B\t{entry['mtime']}\t"
            f"{entry['path']}{mark}"
        )
    summary = "、".join(f"{name} {by_cat.get(name, 0)} 个" for name in CATEGORIES)
    lines.append(f"合计：{len(entries)} 个文件（{summary}），{total} 字节")
    lines.append("动作说明：默认只清点；归档/压缩可逆且按 manifest 找回；不含永久删除")
    return "\n".join(lines)


def append_ledger(ledger_path: Path, entry: dict) -> None:
    """账本按行追加 JSON，只增不改；每行自带时间戳与动作。"""
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    record = {"timestamp": now_iso(), **entry}
    with open(ledger_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")


def _unique_destination(archive_dir: Path, category: str, relative: str, suffix: str) -> Path:
    base = archive_dir / "files" / category / relative
    if suffix:
        base = base.with_name(base.name + suffix)
    candidate = base
    counter = 1
    while candidate.exists():
        candidate = base.with_name(f"{base.name}.{counter}")
        counter += 1
    candidate.parent.mkdir(parents=True, exist_ok=True)
    return candidate


def build_manifest(entries: list[dict], archive_dir: Path, root: Path,
                   action: str = ACTION_ARCHIVE) -> dict:
    """把清点结果做成清单：先算 sha256、定下目标去向，原文件此时不动。"""
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid4().hex[:8]
    if action not in (ACTION_ARCHIVE, ACTION_COMPRESS):
        raise GovernanceError(f"清单动作只能是归档或压缩：{action}")
    planned = []
    for entry in entries:
        source = Path(entry["path"])
        if not source.is_file():
            continue
        destination = _unique_destination(
            archive_dir, entry["category"], entry["relative"],
            ".gz" if action == ACTION_COMPRESS else "",
        )
        planned.append({
            "category": entry["category"],
            "source": str(source),
            "destination": str(destination),
            "size": entry["size"],
            "mtime": entry["mtime"],
            "sha256": sha256_file(source),
            "action": action,
        })
    manifest = {
        "run_id": run_id,
        "created_at": now_iso(),
        "root": str(root),
        "action": action,
        "permanent_delete": False,
        "entries": planned,
    }
    return manifest


def write_manifest(manifest: dict, archive_dir: Path) -> Path:
    manifest_dir = Path(archive_dir) / MANIFEST_DIRNAME
    manifest_dir.mkdir(parents=True, exist_ok=True)
    path = manifest_dir / f"manifest-{manifest['run_id']}.json"
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
    return path


def _compress_to_archive(source: Path, destination: Path, expected_sha: str) -> None:
    """gzip 写到归档路径；先验证压缩包能还原且 sha 一致，之后才移除原件（可逆）。"""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with open(source, "rb") as src, gzip.open(destination, "wb") as dst:
        shutil.copyfileobj(src, dst, length=1024 * 1024)
    # 立刻验证压缩包可还原且字节一致，避免把坏包当成归档。
    digest = hashlib.sha256()
    with gzip.open(destination, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != expected_sha:
        destination.unlink(missing_ok=True)
        raise GovernanceError(f"压缩校验失败：{source}")
    os.remove(source)


def execute_manifest(manifest: dict, manifest_path: Path, ledger_path: Path) -> list[dict]:
    """按清单逐项执行归档/压缩，每项写一条账本；返回实际完成的条目。"""
    done: list[dict] = []
    for item in manifest.get("entries", []):
        source = Path(item["source"])
        destination = Path(item["destination"])
        action = item.get("action") or manifest.get("action") or ACTION_ARCHIVE
        if action not in (ACTION_ARCHIVE, ACTION_COMPRESS):
            raise GovernanceError(f"清单里有不在动作白名单里的动作：{action}")
        if action == ACTION_COMPRESS:
            destination = destination if destination.suffix == ".gz" else Path(str(destination) + ".gz")
            item["destination"] = str(destination)
        if not source.is_file():
            if destination.is_file():
                # 已经归档过：幂等跳过，不重复记一条账。
                continue
            raise GovernanceError(f"清单里的来源文件不存在：{source}")
        if destination.exists():
            raise GovernanceError(f"归档目标已存在，拒绝覆盖：{destination}")
        actual_sha = sha256_file(source)
        if actual_sha != item["sha256"]:
            raise GovernanceError(f"来源文件与清单 sha256 不一致，拒绝移动：{source}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        if action == ACTION_COMPRESS:
            _compress_to_archive(source, destination, item["sha256"])
        else:
            shutil.move(str(source), str(destination))
        record = {
            "action": action,
            "category": item["category"],
            "source": str(source),
            "destination": str(destination),
            "size": item["size"],
            "sha256": item["sha256"],
            "manifest": str(manifest_path),
            "run_id": manifest.get("run_id"),
        }
        append_ledger(ledger_path, record)
        done.append({**item, "destination": str(destination)})
    # 清单里补上执行状态（原文件已按清单移动），方便事后对账。
    manifest["status"] = "archived"
    manifest["executed_at"] = now_iso()
    with open(manifest_path, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
    return done


def restore_manifest(manifest_path: Path, ledger_path: Path) -> list[dict]:
    """按清单逐项找回原文件并核对 sha256；原路径有不同内容时拒绝覆盖。"""
    manifest_path = Path(manifest_path)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise GovernanceError(f"读不了 manifest：{manifest_path}（{exc}）") from exc
    restored: list[dict] = []
    for item in manifest.get("entries", []):
        source = Path(item["source"])
        destination = Path(item["destination"])
        action = item.get("action") or manifest.get("action") or ACTION_ARCHIVE
        if action not in (ACTION_ARCHIVE, ACTION_COMPRESS):
            raise GovernanceError(f"清单里有不在动作白名单里的动作：{action}")
        if source.exists():
            if source.is_file() and sha256_file(source) == item["sha256"]:
                continue
            raise GovernanceError(f"原路径已有不同内容，拒绝覆盖：{source}")
        if not destination.is_file():
            raise GovernanceError(f"归档文件不存在，无法找回：{destination}")
        source.parent.mkdir(parents=True, exist_ok=True)
        if action == ACTION_COMPRESS:
            with gzip.open(destination, "rb") as src, open(source, "wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
        else:
            shutil.move(str(destination), str(source))
        if not source.is_file() or sha256_file(source) != item["sha256"]:
            raise GovernanceError(f"找回后 sha256 校验失败：{source}")
        if action == ACTION_COMPRESS and destination.exists():
            os.remove(destination)
        record = {
            "action": ACTION_RESTORE,
            "category": item["category"],
            "source": str(source),
            "destination": str(destination),
            "size": item["size"],
            "sha256": item["sha256"],
            "manifest": str(manifest_path),
            "run_id": manifest.get("run_id"),
        }
        append_ledger(ledger_path, record)
        restored.append(item)
    return restored


def record_deletion_request(path: Path, reason: str, ledger_path: Path) -> dict:
    """只登记删除诉求，不动文件；永久删除不在本工具范围。"""
    entry = {
        "action": ACTION_DELETION_REQUEST,
        "source": str(path),
        "destination": None,
        "status": "pending-confirmation",
        "reason": reason,
        "note": "永久删除不在 PRD-018 R7 范围，须另开议题并有人明确确认；本工具只登记不执行",
    }
    append_ledger(ledger_path, entry)
    return entry


def _select_entries(entries: list[dict], older_than_days: float | None) -> list[dict]:
    if older_than_days is None:
        return entries
    return [entry for entry in entries if entry["eligible"]]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="R7 存储治理：清点账本、可逆归档/压缩与清单找回（无永久删除）"
    )
    parser.add_argument("--dry-run", action="store_true",
                        help="只清点并打印清单（默认行为）")
    parser.add_argument("--manifest", nargs="?", const="__auto__", default=None,
                        metavar="PATH",
                        help="写清单；带 PATH 时表示按已有清单执行归档")
    parser.add_argument("--archive", action="store_true",
                        help="清点 → 写清单 → 归档/压缩（可逆）")
    parser.add_argument("--compress", action="store_true",
                        help="归档时用 gzip 压缩（仍需配合 --archive）")
    parser.add_argument("--restore", metavar="MANIFEST", default=None,
                        help="按清单逐项找回原文件")
    parser.add_argument("--request-deletion", metavar="PATH", default=None,
                        help="只登记删除诉求（不删除文件）")
    parser.add_argument("--reason", default="", help="删除诉求的理由")
    parser.add_argument("--root", default=str(ROOT), help="仓库根")
    parser.add_argument("--sessions-dir", default=None, help="会话日志目录")
    parser.add_argument("--untracked-dir", default=None, help=".data/untracked 目录")
    parser.add_argument("--archive-dir", default=None, help="归档目录")
    parser.add_argument("--ledger", default=None, help="账本 JSONL 路径")
    parser.add_argument("--category", choices=["all", *CATEGORIES], default="all")
    parser.add_argument("--older-than-days", type=float, default=None,
                        help="只选修改时间早于 N 天的文件归档（默认全部）")
    parser.add_argument("--json", action="store_true", help="结构化输出")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    sessions_dir = Path(args.sessions_dir) if args.sessions_dir else default_sessions_dir()
    untracked_dir = (Path(args.untracked_dir) if args.untracked_dir
                     else root / ".data" / "untracked")
    archive_dir = (Path(args.archive_dir) if args.archive_dir
                   else root / ".data" / ARCHIVE_DIRNAME)
    ledger_path = Path(args.ledger) if args.ledger else root / ".data" / LEDGER_FILENAME
    categories = CATEGORIES if args.category == "all" else (args.category,)

    actions = sum(bool(x) for x in (
        args.archive, args.restore, args.request_deletion,
        args.manifest == "__auto__",
    ))
    if actions > 1:
        print("参数错误：一次只能做一个动作（--archive / --restore / "
              "--request-deletion / --manifest）", file=sys.stderr)
        return 2
    if args.compress and not args.archive:
        print("参数错误：--compress 必须配合 --archive 使用", file=sys.stderr)
        return 2
    if args.dry_run and actions:
        print("参数错误：--dry-run 不能与写动作同时使用", file=sys.stderr)
        return 2

    try:
        if args.request_deletion:
            entry = record_deletion_request(
                Path(args.request_deletion), args.reason or "未写明理由", ledger_path
            )
            if args.json:
                print(json.dumps(entry, ensure_ascii=False, indent=2))
            else:
                print(f"已登记删除诉求（未删除任何文件）：{entry['source']} → 待另行确认")
                print(f"账本：{ledger_path}")
            return 0

        if args.restore:
            restored = restore_manifest(Path(args.restore), ledger_path)
            if args.json:
                print(json.dumps({"restored": restored}, ensure_ascii=False, indent=2))
            else:
                for item in restored:
                    print(f"已找回：{item['source']}（sha256 一致）")
                print(f"合计找回 {len(restored)} 个文件")
            return 0

        entries = scan_inventory(
            root, sessions_dir, untracked_dir, categories,
            older_than_days=args.older_than_days,
        )
        selected = _select_entries(entries, args.older_than_days)

        if args.manifest == "__auto__":
            action = ACTION_COMPRESS if args.compress else ACTION_ARCHIVE
            manifest = build_manifest(selected, archive_dir, root, action=action)
            path = write_manifest(manifest, archive_dir)
            if args.json:
                print(json.dumps({"manifest": str(path), **manifest}, ensure_ascii=False, indent=2))
            else:
                print(f"已写清单：{path}（{len(manifest['entries'])} 个文件，原文件未移动）")
                print(f"清单动作：{action}；永久删除：否")
            return 0

        if args.archive:
            if args.manifest:
                manifest_path = Path(args.manifest)
                try:
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    raise GovernanceError(f"读不了 manifest：{manifest_path}（{exc}）") from exc
            else:
                action = ACTION_COMPRESS if args.compress else ACTION_ARCHIVE
                manifest = build_manifest(selected, archive_dir, root, action=action)
                manifest_path = write_manifest(manifest, archive_dir)
            done = execute_manifest(manifest, manifest_path, ledger_path)
            if args.json:
                print(json.dumps({"manifest": str(manifest_path), "archived": done},
                                 ensure_ascii=False, indent=2))
            else:
                print(f"清单：{manifest_path}")
                for item in done:
                    print(f"已{item['action']}：{item['source']} → {item['destination']}")
                print(f"合计处理 {len(done)} 个文件；账本：{ledger_path}")
                print(f"找回命令：python tools/storage_governance.py --restore {manifest_path}")
            return 0

        # 默认 / --dry-run：只打印清点清单，不建目录、不写账本、不移动任何文件。
        if args.json:
            print(json.dumps({"inventory": entries}, ensure_ascii=False, indent=2))
        else:
            print(format_inventory(entries, root, sessions_dir, untracked_dir))
        return 0
    except GovernanceError as exc:
        print(f"失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

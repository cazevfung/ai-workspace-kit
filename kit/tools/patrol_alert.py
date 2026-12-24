#!/usr/bin/env python
"""无人值守告警去重与冷却：AW-241（PRD-001 §24 / AC39）。

为什么要有它：无人值守代理每 30 分钟新起一个会话，各轮之间没有记忆。过去同一张单
（例如 CH-242 的 5KPBB 锁屏）连续几十轮重复调用 `schedule_notify_current_run`，
把真正需要人处理的提醒淹没在同义消息里。只在提示词里写「别重复」记不住，也判不了；
这里给「叫人」一份跨轮可持久化的状态账本与确定性判定入口。

用法（在仓库根 {{WORKSPACE}}）：

    python tools/patrol_alert.py check --key ticket:CH-242 --fingerprint "rework|dispatch_execute|5KPBB 锁屏"
    python tools/patrol_alert.py record --key ticket:CH-242 --fingerprint "rework|dispatch_execute|5KPBB 锁屏"
    python tools/patrol_alert.py check --key ... --fingerprint ... --json
    python tools/patrol_alert.py check --key ... --fingerprint ... --cooldown-hours 2 --now 2026-12-22T02:00:00+08:00

契约：

- `check` 只读：不建文件、不建目录、不改台账。按 key + fingerprint + 时间给出
  `decision: notify` 或 `decision: silence`、`next_allowed_at` 与 `stored_fingerprint`
  （该 canonical key 上次已通知的 fingerprint，无记录为 `null`）。
  首次出现 key、fingerprint 变化、或同一指纹超过冷却窗口 -> `notify`；
  同一 key 同一 fingerprint 且仍在冷却窗口内 -> `silence`。
- `wait:<session_id>` 是 `session:<session_id>` 的已知别名：check / record 输出与写入
   canonical `session:<session_id>`；读取时同对象两别名并存按较新 `last_notified_at`
  合并（同时间优先 canonical 原键）。
- `record` 在通知成功后调用：原子写入（同目录临时文件 + `os.replace`），
  记录该 canonical key 的 fingerprint 与 last_notified_at，并清理同对象别名重复项。
- 冷却窗口默认 6 小时，常量 `DEFAULT_COOLDOWN_HOURS` 只在本文件一处维护；
  `--cooldown-hours` 可覆盖。`--now` 支持 ISO 时间，用于回放与测试。
- 默认状态文件 `{{WORKSPACE}}/.data/patrol-alerts.json`（`--state-file` 可覆盖）。
- 不写中心库、不发消息、不改调度。

退出码：`0` 判定成功 / 记录成功；`1` 参数写错；`2` 状态文件损坏或读写出错
（stderr 点名路径与错误，**不静默当成首次、也不覆盖损坏文件**）。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent

# 默认冷却窗口的唯一来源：文档只写「默认 6 小时」，改数就改这里。
DEFAULT_COOLDOWN_HOURS = 6.0
STATE_VERSION = 1

# 已知告警 key 别名：wait:<session_id> 只是 session:<session_id> 的旧写法。
KEY_ALIASES = (("wait:", "session:"),)

EXIT_OK = 0
EXIT_ARG = 1
EXIT_STATE = 2


class ArgError(RuntimeError):
    """参数写错：退出码 1，点名哪一项。"""


class StateError(RuntimeError):
    """状态文件损坏或读写出错：退出码 2，点名路径与错误。"""

    def __init__(self, path: Path, detail: str):
        super().__init__(f"{path}（{detail}）")
        self.path = path
        self.detail = detail


def default_state_file() -> Path:
    """默认状态文件：`.data/patrol-alerts.json`，在工单工作树里也能找到主检出那份。"""
    local = ROOT / ".data" / "patrol-alerts.json"
    if local.is_file():
        return local
    try:
        found = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "--git-common-dir"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=10,
        )
        output = (found.stdout or "").strip()
        if found.returncode == 0 and output:
            common = Path(output)
            if not common.is_absolute():
                common = (ROOT / common).resolve()
            candidate = common.parent / ".data" / "patrol-alerts.json"
            if candidate.is_file() or (common.parent / ".data").is_dir():
                return candidate
    except (OSError, subprocess.SubprocessError):
        pass
    return local


def parse_now(raw: str | None) -> datetime:
    """解析 `--now`：接受 ISO 时间与 Z 后缀；不带时区的按 UTC。"""
    if raw is None or not str(raw).strip():
        return datetime.now(timezone.utc)
    text = str(raw).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        value = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ArgError(f"--now 不是合法 ISO 时间：{raw!r}（{exc}）") from exc
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def parse_cooldown(raw) -> float:
    try:
        hours = float(raw)
    except (TypeError, ValueError) as exc:
        raise ArgError(f"--cooldown-hours 不是数字：{raw!r}") from exc
    if hours <= 0:
        raise ArgError(f"--cooldown-hours 必须大于 0，收到 {raw!r}")
    return hours


def canonical_key(key: str) -> str:
    """把已知别名（wait:<session_id>）归一为 canonical key（session:<session_id>）。"""
    text = (key or "").strip()
    for alias, canonical in KEY_ALIASES:
        if text.startswith(alias) and len(text) > len(alias):
            return canonical + text[len(alias):]
    return text


def _prefer_entry(candidate_key: str, candidate_entry: dict,
                  current_key: str, current_entry: dict) -> bool:
    """同对象两条记录里选哪条：较新 last_notified_at 优先，同时间优先 canonical 原键。"""
    candidate_time = parse_now(candidate_entry["last_notified_at"])
    current_time = parse_now(current_entry["last_notified_at"])
    if candidate_time != current_time:
        return candidate_time > current_time
    candidate_is_canonical = candidate_key == canonical_key(candidate_key)
    current_is_canonical = current_key == canonical_key(current_key)
    return candidate_is_canonical and not current_is_canonical


def _find_entry(alerts: dict, canonical: str):
    """在 alerts 里找同一 canonical 对象的记录（兼容未归一的两别名并存）。"""
    best_key, best_entry = None, None
    for raw_key, entry in alerts.items():
        if canonical_key(raw_key) != canonical:
            continue
        if best_entry is None or _prefer_entry(raw_key, entry, best_key, best_entry):
            best_key, best_entry = raw_key, entry
    return best_entry


def load_state(path: Path, *, must_exist: bool = False) -> dict:
    """读状态文件。不存在时返回空账本（check 不建文件）；损坏时抛 StateError。

    读入校验后按 canonical key 合并同一对象的别名记录（较新优先、同时间优先
    canonical 原键）；合并只在内存完成，不改状态文件。
    """
    if not path.exists():
        if must_exist and path.is_dir():
            raise StateError(path, "状态文件路径是目录")
        return {"version": STATE_VERSION, "alerts": {}}
    if path.is_dir():
        raise StateError(path, "状态文件路径是目录")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise StateError(path, f"读不出状态文件：{exc}") from exc
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise StateError(path, f"状态文件损坏，不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("alerts"), dict):
        raise StateError(path, "状态文件损坏：缺少 alerts 对象")
    alerts = data["alerts"]
    cleaned = {}
    for key, entry in alerts.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("fingerprint"), str) \
                or not isinstance(entry.get("last_notified_at"), str):
            raise StateError(path, f"状态文件损坏：key {key!r} 的记录字段不对")
        try:
            parse_now(entry["last_notified_at"])
        except ArgError as exc:
            raise StateError(path, f"状态文件损坏：key {key!r} 的 last_notified_at 无效（{exc}）") from exc
        cleaned[str(key)] = dict(entry)
    merged = {}
    sources = {}
    for raw_key, entry in cleaned.items():
        canonical = canonical_key(raw_key)
        if canonical not in merged:
            merged[canonical] = dict(entry)
            sources[canonical] = raw_key
            continue
        if _prefer_entry(raw_key, entry, sources[canonical], merged[canonical]):
            merged[canonical] = dict(entry)
            sources[canonical] = raw_key
    return {"version": data.get("version", STATE_VERSION), "alerts": merged}


def atomic_write_state(path: Path, state: dict) -> None:
    """原子写入：同目录临时文件 + fsync + os.replace；出错保留旧文件。"""
    parent = path.parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise StateError(path, f"建不出状态目录：{exc}") from exc
    payload = json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    tmp_name = None
    try:
        fd, tmp_name = tempfile.mkstemp(dir=str(parent), prefix=".patrol-alerts-", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
        tmp_name = None
    except OSError as exc:
        raise StateError(path, f"写不出状态文件：{exc}") from exc
    finally:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def decide(state: dict, key: str, fingerprint: str, now: datetime,
           cooldown_hours: float) -> dict:
    """按 key + fingerprint + 时间给出判定；不修改 state。"""
    cooldown = timedelta(hours=cooldown_hours)
    canonical = canonical_key(key)
    entry = _find_entry(state["alerts"], canonical)
    stored_fingerprint = entry["fingerprint"] if entry is not None else None
    if entry is None:
        return {
            "decision": "notify",
            "reason": "first_seen",
            "key": canonical,
            "fingerprint": fingerprint,
            "stored_fingerprint": stored_fingerprint,
            "cooldown_hours": cooldown_hours,
            "last_notified_at": None,
            "next_allowed_at": (now + cooldown).isoformat(),
        }
    last = parse_now(entry["last_notified_at"])
    if entry["fingerprint"] != fingerprint:
        return {
            "decision": "notify",
            "reason": "fingerprint_changed",
            "key": canonical,
            "fingerprint": fingerprint,
            "stored_fingerprint": stored_fingerprint,
            "cooldown_hours": cooldown_hours,
            "last_notified_at": last.isoformat(),
            "next_allowed_at": (now + cooldown).isoformat(),
        }
    allowed_at = last + cooldown
    if now >= allowed_at:
        return {
            "decision": "notify",
            "reason": "cooldown_expired",
            "key": canonical,
            "fingerprint": fingerprint,
            "stored_fingerprint": stored_fingerprint,
            "cooldown_hours": cooldown_hours,
            "last_notified_at": last.isoformat(),
            "next_allowed_at": (now + cooldown).isoformat(),
        }
    return {
        "decision": "silence",
        "reason": "cooldown_active",
        "key": canonical,
        "fingerprint": fingerprint,
        "stored_fingerprint": stored_fingerprint,
        "cooldown_hours": cooldown_hours,
        "last_notified_at": last.isoformat(),
        "next_allowed_at": allowed_at.isoformat(),
    }


def render_text(result: dict) -> str:
    lines = [
        f"decision: {result['decision']}",
        f"reason: {result['reason']}",
        f"key: {result['key']}",
        f"stored_fingerprint: {result.get('stored_fingerprint') or '无'}",
    ]
    if result["decision"] == "silence":
        lines.append(f"下一次允许提醒: {result['next_allowed_at']}")
    else:
        lines.append(f"上次提醒: {result.get('last_notified_at') or '无'}")
    lines.append(f"state_file: {result.get('state_file', '')}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    class Parser(argparse.ArgumentParser):
        def error(self, message):
            self.print_usage(sys.stderr)
            print(f"ARG_ERROR: {message}", file=sys.stderr)
            raise SystemExit(EXIT_ARG)

    parser = Parser(description="无人值守告警去重与冷却：先 check，通知成功后 record。")
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="只读判定当前 key+fingerprint 该 notify 还是 silence")
    check.add_argument("--key", required=True, help="告警对象键，例如 ticket:CH-242")
    check.add_argument("--fingerprint", required=True, help="当前阻塞状态的稳定指纹")
    check.add_argument("--cooldown-hours", default=str(DEFAULT_COOLDOWN_HOURS),
                       help=f"冷却窗口小时数（默认 {DEFAULT_COOLDOWN_HOURS:g}）")
    check.add_argument("--now", default=None, help="ISO 时间（回放与测试用；默认当前 UTC）")
    check.add_argument("--state-file", default=None, help="状态文件路径")
    check.add_argument("--json", action="store_true", help="输出结构化结果")

    record = sub.add_parser("record", help="通知成功后写入台账（原子写入）")
    record.add_argument("--key", required=True, help="告警对象键，例如 ticket:CH-242")
    record.add_argument("--fingerprint", required=True, help="当前阻塞状态的稳定指纹")
    record.add_argument("--now", default=None, help="ISO 时间（回放与测试用；默认当前 UTC）")
    record.add_argument("--state-file", default=None, help="状态文件路径")
    record.add_argument("--json", action="store_true", help="输出结构化结果")
    return parser


def run(args) -> int:
    key = (args.key or "").strip()
    fingerprint = (args.fingerprint or "").strip()
    if not key:
        raise ArgError("--key 不能为空")
    if not fingerprint:
        raise ArgError("--fingerprint 不能为空")
    now = parse_now(args.now)
    path = Path(args.state_file).expanduser().absolute() if args.state_file \
        else default_state_file()

    if args.command == "check":
        cooldown_hours = parse_cooldown(DEFAULT_COOLDOWN_HOURS
                                        if getattr(args, "cooldown_hours", None) is None
                                        else args.cooldown_hours)
        state = load_state(path)
        result = decide(state, key, fingerprint, now, cooldown_hours)
        result["state_file"] = str(path)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(render_text(result))
        return EXIT_OK

    if args.command == "record":
        canonical = canonical_key(key)
        state = load_state(path, must_exist=True)
        state["version"] = STATE_VERSION
        for existing_key in list(state["alerts"]):
            if existing_key != canonical and canonical_key(existing_key) == canonical:
                del state["alerts"][existing_key]
        state["alerts"][canonical] = {
            "fingerprint": fingerprint,
            "last_notified_at": now.isoformat(),
        }
        atomic_write_state(path, state)
        result = {
            "recorded": True,
            "key": canonical,
            "fingerprint": fingerprint,
            "last_notified_at": now.isoformat(),
            "state_file": str(path),
        }
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"recorded: {canonical}（{fingerprint}）at {now.isoformat()}")
        return EXIT_OK

    raise ArgError(f"未知子命令：{args.command}")


def main(argv=None) -> int:
    try:  # Windows 控制台默认 GBK，中文一打印就 UnicodeEncodeError
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_ARG
    try:
        return run(args)
    except ArgError as exc:
        print(f"ARG_ERROR: {exc}", file=sys.stderr)
        return EXIT_ARG
    except StateError as exc:
        print(f"STATE_ERROR: {exc.path}：{exc.detail}", file=sys.stderr)
        return EXIT_STATE


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python
"""主持直发派发包运行时台账核对（PRD-001 v0.29 §26 / AW-244）。

只读扫描 `.data/untracked/dispatch-packs/*/dispatch.json`，列出「超期没有回执或
产物落点未核验通过」的派发包，并区分取不到（missing）、不可达（unreachable）与
大小/哈希/状态/内容不符（mismatch）。交付实测复用 `delivery_verification` 同一口径；
告警冷却复用 `patrol_alert` 的 `load_state` / `decide`，本命令只计算 `notify` /
`silence`，不写告警状态、不发消息、不自动重传或唤醒下游。

历史派发包只有 `dispatch.md` 没有 `dispatch.json` 时跳过、不报错、不回溯。

退出码：0 没有发现；1 有超期未回执或交付核验失败；2 参数错误、台账损坏或告警状态文件错误。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import dispatch_ledger  # noqa: E402


def parse_now_ms(raw):
    if raw is None or not str(raw).strip():
        return None
    return dispatch_ledger.parse_iso_ms(raw)


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="check_dispatch_packs.py",
        description="只读核对主持直发派发包运行时台账：超期未回执、交付落点核验失败。",
        epilog="退出码：0 没有发现；1 有超期或核验失败；2 参数、台账或告警状态文件错误。",
    )
    parser.add_argument("--packs-dir", default=None, metavar="PATH",
                        help="派发包根目录；默认主检出的 .data/untracked/dispatch-packs")
    parser.add_argument("--now", default=None, metavar="ISO",
                        help="回放时间（ISO，测试或排查用；默认当前 UTC）")
    parser.add_argument("--default-timeout-minutes", type=float,
                        default=dispatch_ledger.DEFAULT_TIMEOUT_MINUTES,
                        metavar="N",
                        help="台账超时解析不了时的回退分钟数（默认 45）")
    parser.add_argument("--alert-state-file", default=None, metavar="PATH",
                        help="patrol_alert 告警状态文件；默认 .data/patrol-alerts.json")
    parser.add_argument("--cooldown-hours", type=float, default=None,
                        help="告警冷却小时数（默认沿用 patrol_alert 的默认值）")
    parser.add_argument("--no-alert", action="store_true",
                        help="不计算 patrol_alert 去重判定")
    parser.add_argument("--json", action="store_true", help="输出结构化结果")
    return parser.parse_args(argv)


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    parser = parse_args(sys.argv[1:] if argv is None else list(argv))
    if args_invalid := (
        parser.default_timeout_minutes <= 0
        or (parser.cooldown_hours is not None and parser.cooldown_hours <= 0)
    ):
        print("错误：--default-timeout-minutes 与 --cooldown-hours 必须大于 0", file=sys.stderr)
        return 2
    try:
        now_ms = parse_now_ms(parser.now)
    except dispatch_ledger.LedgerError as exc:
        print(f"错误：--now 无法解析：{exc}", file=sys.stderr)
        return 2
    result = dispatch_ledger.scan_packs(
        parser.packs_dir,
        now_ms=now_ms,
        default_timeout_minutes=parser.default_timeout_minutes,
        alert_state_file=parser.alert_state_file,
        cooldown_hours=parser.cooldown_hours,
        include_alert=not parser.no_alert,
    )
    if parser.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(dispatch_ledger.render_human(result))
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())

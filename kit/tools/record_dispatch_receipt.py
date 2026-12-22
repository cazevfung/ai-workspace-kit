#!/usr/bin/env python
"""登记主持直发派发包的远端 / 人工核验回执（PRD-001 v0.29 §26 / AW-250）。

只在该派发包目录下原子写入独立侧车文件 `receipt.json`（至少含 `receipt_at`、
`note`、`recorded_at`），不改写 `dispatch.json`、不写 `.data/patrol-alerts.json`、
不写中心库 / 会话库。`check_dispatch_packs.py` 只对远端 / 人工核验包用该侧车
消除 finding；本地 / HTTP 核验包即使有回执仍按真实落点结果判定失败。

退出码：0 登记成功；2 参数错误、派发包不存在或侧车写不出。
"""
from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import dispatch_ledger  # noqa: E402


def _now_ms():
    return int(datetime.datetime.now(datetime.timezone.utc).timestamp() * 1000)


def _normalize_iso(raw):
    return dispatch_ledger.iso_from_ms(dispatch_ledger.parse_iso_ms(raw))


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="record_dispatch_receipt.py",
        description="登记派发包已收到远端 / 人工核验回执：只原子写该派发包目录下的 receipt.json 侧车。",
        epilog="退出码：0 登记成功；2 参数错误、派发包不存在或侧车写不出。",
    )
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--pack-dir", metavar="PATH",
                        help="派发包目录（含 dispatch.json）")
    target.add_argument("--slug", metavar="SLUG",
                        help="派发包 slug；与 --packs-dir 一起定位目录")
    parser.add_argument("--packs-dir", default=None, metavar="PATH",
                        help="派发包根目录；默认主检出的 .data/untracked/dispatch-packs")
    parser.add_argument("--receipt-at", default=None, metavar="ISO",
                        help="收到回执的时间（ISO；默认当前 UTC）")
    parser.add_argument("--recorded-at", default=None, metavar="ISO",
                        help="登记时间（ISO；默认当前 UTC）")
    parser.add_argument("--note", required=True, metavar="TEXT",
                        help="回执要点（必填，非空）")
    return parser.parse_args(argv)


def resolve_pack_dir(args):
    if args.pack_dir:
        return Path(args.pack_dir)
    base = Path(args.packs_dir) if args.packs_dir else dispatch_ledger.default_packs_dir()
    return base / args.slug


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    parser = parse_args(sys.argv[1:] if argv is None else list(argv))
    note = str(parser.note or "").strip()
    if not note:
        print("错误：--note 不能为空", file=sys.stderr)
        return 2
    now_ms = _now_ms()
    try:
        receipt_at = _normalize_iso(parser.receipt_at) if parser.receipt_at else dispatch_ledger.iso_from_ms(now_ms)
        recorded_at = _normalize_iso(parser.recorded_at) if parser.recorded_at else dispatch_ledger.iso_from_ms(now_ms)
    except dispatch_ledger.LedgerError as exc:
        print(f"错误：时间无法解析：{exc}", file=sys.stderr)
        return 2
    pack_dir = resolve_pack_dir(parser)
    if not (pack_dir / dispatch_ledger.LEDGER_FILENAME).is_file():
        print(
            f"错误：派发包目录不存在或缺少 {dispatch_ledger.LEDGER_FILENAME}：{pack_dir}",
            file=sys.stderr,
        )
        return 2
    try:
        path = dispatch_ledger.write_receipt_sidecar(pack_dir, {
            "receipt_at": receipt_at,
            "note": note,
            "recorded_at": recorded_at,
        })
    except (dispatch_ledger.LedgerError, OSError) as exc:
        print(f"错误：登记回执侧车失败：{exc}", file=sys.stderr)
        return 2
    print(json.dumps({
        "ok": True,
        "receipt_path": str(path),
        "receipt_at": receipt_at,
        "note": note,
        "recorded_at": recorded_at,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

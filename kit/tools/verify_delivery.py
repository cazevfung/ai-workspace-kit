#!/usr/bin/env python
"""交付核验工具：按本地路径或 HTTP URL 核对交付落点（PRD-001 v0.28 §25 / AW-243）。

    python tools/verify_delivery.py --path D:/out/成片.mp4
    python tools/verify_delivery.py --path D:/out/成片.mp4 --expect-size 123456 --expect-sha256 <64hex>
    python tools/verify_delivery.py --url http://192.168.1.20:8765/scripts/warm_v5.md
    python tools/verify_delivery.py --url http://... --expect-status 200 --expect-length 4096 --expect-sha256 <64hex>
    python tools/verify_delivery.py --url http://... --expect-contains "笑点节拍"

（也可以把目标作为位置参数：`verify_delivery.py D:/out/成片.mp4` / `verify_delivery.py http://...`。）

只做可机械核对的检查：本地文件存在、字节数、SHA-256；HTTP GET 状态 200、响应长度、
SHA-256 与可选内容包含。**只读**，不修改文件、不自动重传、不判内容质量、不访问给定
URL 之外的地址。核验失败区分「不可达（连接失败 / 超时 / 非 HTTP URL）」与「内容 / 状态
不符」。

输出：stdout 一段结构化 JSON（`ok` / `kind` / `target` / `reason_code` / `message` /
`checks` / `actual`）。
退出码：0 核验通过；1 核验失败（文件不存在 / 大小不符 / 哈希不符 / HTTP 状态不符 /
长度不符 / 内容不符 / 不可达等，JSON 里 `reason_code` 区分）；2 参数错误。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import delivery_verification  # noqa: E402


def build_parser():
    parser = argparse.ArgumentParser(
        prog="verify_delivery.py",
        description="交付核验：按本地路径或 HTTP URL 核对存在 / 字节数 / SHA-256 / HTTP 200 与长度 / 内容。只读、不重传。",
    )
    parser.add_argument("target", nargs="?", default=None,
                        help="交付落点：本地绝对路径或 http(s) URL（也可用 --path / --url）")
    parser.add_argument("--path", default=None, help="本地文件路径")
    parser.add_argument("--url", default=None, help="HTTP / HTTPS URL")
    parser.add_argument("--expect-size", type=int, default=None, help="期望本地文件字节数")
    parser.add_argument("--expect-sha256", default=None, help="期望 SHA-256（64 位十六进制）")
    parser.add_argument("--expect-status", type=int, default=200, help="期望 HTTP 状态码（默认 200）")
    parser.add_argument("--expect-length", type=int, default=None, help="期望 HTTP 响应字节数")
    parser.add_argument("--expect-contains", default=None, help="期望 HTTP 响应正文包含的文本")
    parser.add_argument("--timeout", type=float, default=10.0, help="HTTP 请求超时秒数（默认 10）")
    parser.add_argument("--json", action="store_true", help="输出 JSON（默认就是 JSON，保留参数兼容）")
    return parser


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    parser = build_parser()
    args = parser.parse_args(argv)

    targets = [value for value in (args.path, args.url, args.target) if value is not None]
    if len(targets) != 1:
        print(
            "错误：必须且只能指定一个交付落点（--path <本地路径> 或 --url <http(s) URL> 或位置参数 target）",
            file=sys.stderr,
        )
        return 2
    if args.expect_sha256 is not None and not delivery_verification.SHA256_RE.match(args.expect_sha256.strip()):
        print("错误：--expect-sha256 必须是 64 位十六进制 SHA-256", file=sys.stderr)
        return 2
    if args.expect_size is not None and args.expect_size < 0:
        print("错误：--expect-size 不能为负数", file=sys.stderr)
        return 2
    if args.expect_length is not None and args.expect_length < 0:
        print("错误：--expect-length 不能为负数", file=sys.stderr)
        return 2
    if args.timeout <= 0:
        print("错误：--timeout 必须大于 0", file=sys.stderr)
        return 2

    if args.url is not None or (args.target and args.target.lower().startswith(("http://", "https://"))):
        url = args.url if args.url is not None else args.target
        result = delivery_verification.verify_http(
            url,
            expect_status=args.expect_status,
            expect_length=args.expect_length,
            expect_sha256=args.expect_sha256.strip() if args.expect_sha256 else None,
            expect_contains=args.expect_contains,
            timeout=args.timeout,
        )
    else:
        path = args.path if args.path is not None else args.target
        result = delivery_verification.verify_local(
            path,
            expect_size=args.expect_size,
            expect_sha256=args.expect_sha256.strip() if args.expect_sha256 else None,
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

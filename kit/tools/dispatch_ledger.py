#!/usr/bin/env python
"""主持直发运行时台账与产物落地核验（PRD-001 v0.29 §26 / AW-244）。

主持非工单直发跑 `host_dispatch_payload.py` 校验合格写盘时，同时在派发包同目录
落一份结构化运行台账 `dispatch.json`（派发对象、派发时间、期望回执/交付时限、
交付落点与可机械核对的断言）。本模块集中提供：

- 原始超时文本解析（`15 分钟` / `2 小时` 等）与交付核验断言解析；
- 台账读写（只读扫描；历史派发包没有 `dispatch.json` 时跳过、不报错、不回溯）；
- 交付落点实测：直接复用 `delivery_verification.verify_local` / `verify_http`，
  区分取不到、不可达、大小/哈希/状态/内容不符；
- 超期与核验失败判定：只读，不写中心库/会话库，不自动发消息、重传或唤醒下游；
- 告警冷却判定：复用 `patrol_alert.check` 同一套 `load_state` / `decide` 语义，
  只计算 `notify` / `silence`，写状态仍由调用方在通知成功后走 `patrol_alert record`。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import delivery_verification
import patrol_alert

ROOT = Path(__file__).resolve().parent.parent
LEDGER_FILENAME = "dispatch.json"
RECEIPT_FILENAME = "receipt.json"
RECEIPT_REQUIRED_FIELDS = ("receipt_at", "note", "recorded_at")
LEDGER_VERSION = 1
DEFAULT_TIMEOUT_MINUTES = 45.0
HTTP_TIMEOUT_SECONDS = 10.0
RECEIPT_MATCH_WINDOW_MS = 6 * 60 * 60 * 1000

TIME_UNITS = (
    ("小时", 3600.0),
    ("分钟", 60.0),
    ("秒钟", 1.0),
    ("秒", 1.0),
    ("分", 60.0),
    ("时", 3600.0),
    ("天", 86400.0),
    ("周", 604800.0),
)
TIME_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(小时|分钟|秒钟|秒|分|时|天|周)")
BAD_TIMEOUT_RE = re.compile(r"无期限|一直等|无限等待|尽快|及时|马上|待定")
SHA256_RE = re.compile(r"(?<![0-9a-fA-F])([0-9a-fA-F]{64})(?![0-9a-fA-F])")
SIZE_RE = re.compile(r"(?:期望|目标|大小|字节数?|size|length|长度)[^0-9]{0,10}(\d+)\s*(?:字节|bytes?)?", re.I)
BYTES_RE = re.compile(r"(\d+)\s*(?:字节|bytes?)", re.I)
STATUS_RE = re.compile(r"(?:状态码?|status)\s*[:：=]?\s*(\d{3})", re.I)
CONTAINS_RE = re.compile(r"包含\s*[\"“'「]?([^\"”'」\s，。;；]+)")
DISPATCH_SLUG_RE = re.compile(r"主持直发派发包：([^\s/\\]+)")
PACK_SLUG_RE = re.compile(r"dispatch-packs[/\\]([^/\\\s]+)[/\\]dispatch\.md")


NEXT_DAY_DEADLINE_RE = re.compile(r"(?:到\s*)?次日\s*(\d{1,2})\s*[:：]\s*(\d{2})(?!\d)")
SHANGHAI_TZ = datetime.timezone(datetime.timedelta(hours=8))


class LedgerError(ValueError):
    """台账无法解析或字段形状不对。"""


def default_data_dir() -> Path:
    """与 host_dispatch_payload 相同：落到主检出的 `.data`，工作树里也找对。"""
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
            return common.parent / ".data"
    except (OSError, subprocess.SubprocessError):
        pass
    return ROOT / ".data"


def default_packs_dir() -> Path:
    return default_data_dir() / "untracked" / "dispatch-packs"


def parse_timeout_seconds(text):
    """从超时文本解析秒数；解析不了返回 None（由调用方回退默认值并写明）。"""
    raw = str(text or "").strip()
    if not raw or BAD_TIMEOUT_RE.search(raw):
        return None
    match = TIME_RE.search(raw)
    if not match:
        return None
    number = float(match.group(1))
    unit = match.group(2)
    if number <= 0:
        return None
    for name, seconds in TIME_UNITS:
        if unit == name:
            return number * seconds
    return None


def parse_deadline_seconds(text, dispatched_at_ms):
    """解析「到次日 HH:MM 截止」/「次日 HH:MM 截止」等明确截止时间。

    以派发时刻（UTC 时间戳）在 Asia/Shanghai 取派发后最近一次该 HH:MM：
    当日该时刻严格晚于派发本地时刻则取当日，否则取下一日；没有可识别截止时间、
    时刻非法或已过期时返回 None，由调用方回退既有逻辑。
    """
    raw = str(text or "")
    if not raw or BAD_TIMEOUT_RE.search(raw):
        return None
    match = NEXT_DAY_DEADLINE_RE.search(raw)
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        return None
    try:
        dispatched_ms = int(dispatched_at_ms)
    except (TypeError, ValueError):
        return None
    if dispatched_ms <= 0:
        return None
    dispatched = datetime.datetime.fromtimestamp(
        dispatched_ms / 1000.0, tz=SHANGHAI_TZ)
    deadline = datetime.datetime.combine(
        dispatched.date(), datetime.time(hour, minute), tzinfo=SHANGHAI_TZ)
    if deadline <= dispatched:
        deadline += datetime.timedelta(days=1)
    deadline_ms = int(deadline.timestamp() * 1000)
    seconds = (deadline_ms - dispatched_ms) / 1000.0
    if seconds <= 0:
        return None
    return seconds


def extract_target(raw_target):
    """从交付落点字段里取出第一个本地绝对路径或 HTTP(S) URL。"""
    return delivery_verification.extract_absolute_target(raw_target)


def _size_from_method(method):
    """从核验方式里解析期望字节数；先清掉 SHA-256 字样免得 256 被误当大小。"""
    cleaned = re.sub(r"SHA[- ]?256|\bhash\b|哈希", " ", str(method or ""), flags=re.I)
    match = BYTES_RE.search(cleaned) or SIZE_RE.search(cleaned)
    if not match:
        return None
    try:
        return int(match.group(1))
    except (TypeError, ValueError):
        return None


def parse_assertions(fields):
    """把交付核验七字段里能机械核对的断言提取出来。"""
    raw_target = fields.get("target") or ""
    method = fields.get("method") or ""
    failure_handling = fields.get("failure") or ""
    dir_spec = delivery_verification.resolve_declared_local_dir_targets(
        method, raw_target, failure_handling)
    declared_local = None if dir_spec else delivery_verification.resolve_declared_local_target(
        method, raw_target, failure_handling)
    expect_files = None
    if dir_spec:
        target = dir_spec["directory"]
        kind = "local_dir"
        expect_files = [item["path"] for item in dir_spec["files"]]
    elif declared_local:
        target = declared_local
        kind = "local"
    elif delivery_verification.is_remote_manual_verification(
            method, raw_target, failure_handling):
        target = extract_target(raw_target)
        kind = "remote"
    else:
        target = extract_target(raw_target)
        kind = "local"
        if target and target.lower().startswith(("http://", "https://")):
            kind = "http"
        elif not target:
            kind = "unknown"
    combined = " ".join([raw_target, method, failure_handling])
    sha_match = SHA256_RE.search(combined)
    size = _size_from_method(method)
    status_match = STATUS_RE.search(method)
    status = int(status_match.group(1)) if status_match else 200
    contains_match = CONTAINS_RE.search(method)
    assertions = {
        "target": target,
        "kind": kind,
        "verification_method": method,
        "expect_files": expect_files,
        "expect_size": size if kind in ("local", "local_dir") else None,
        "expect_length": size if kind == "http" else None,
        "expect_sha256": sha_match.group(1).lower() if sha_match else None,
        "expect_status": status if kind == "http" else None,
        "expect_contains": contains_match.group(1) if contains_match else None,
    }
    return assertions


def iso_from_ms(at_ms):
    return datetime.datetime.fromtimestamp(
        at_ms / 1000.0, tz=datetime.timezone.utc
    ).isoformat()


def parse_iso_ms(value):
    if value is None or not str(value).strip():
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.datetime.fromisoformat(text)
    except ValueError as exc:
        raise LedgerError(f"时间不是合法 ISO：{value!r}（{exc}）") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return int(parsed.astimezone(datetime.timezone.utc).timestamp() * 1000)


def build_record(slug, fields, message, *, now_ms=None, target_session_id=None,
                 target_note=None, session_id=None):
    """由已校验通过的交付块生成结构化运行台账（不写盘）。"""
    now_ms = int(now_ms if now_ms is not None else datetime.datetime.now(
        datetime.timezone.utc).timestamp() * 1000)
    assertions = parse_assertions(fields)
    timeout_seconds = parse_deadline_seconds(fields.get("timeout"), now_ms)
    if timeout_seconds is None:
        timeout_seconds = parse_timeout_seconds(fields.get("timeout"))
    timeout_at = (iso_from_ms(now_ms + int(round(timeout_seconds * 1000)))
                  if timeout_seconds else None)
    message_sha = hashlib.sha256((message or "").encode("utf-8")).hexdigest()
    target_label = target_session_id or target_note or f"派发包：{slug}"
    record = {
        "version": LEDGER_VERSION,
        "slug": slug,
        "dispatch_target": target_label,
        "target_session_id": target_session_id or None,
        "session_id": session_id or None,
        "dispatched_at": iso_from_ms(now_ms),
        "dispatched_at_ms": now_ms,
        "wait_timeout_raw": fields.get("timeout"),
        "wait_timeout_seconds": timeout_seconds,
        "timeout_at": timeout_at,
        "receipt_at": None,
        "delivery": {
            "raw_target": fields.get("target"),
            "target": assertions["target"],
            "kind": assertions["kind"],
            "verification_method": assertions["verification_method"],
            "failure_handling": fields.get("failure"),
            "timeout_check": fields.get("timeout_check"),
            "escalation": fields.get("escalation"),
            "long_check": fields.get("long_check"),
            "expect_files": assertions.get("expect_files"),
            "expect_size": assertions["expect_size"],
            "expect_length": assertions["expect_length"],
            "expect_sha256": assertions["expect_sha256"],
            "expect_status": assertions["expect_status"],
            "expect_contains": assertions["expect_contains"],
        },
        "message_sha256": message_sha,
    }
    return record


def ledger_path_for(output_path: Path) -> Path:
    return Path(output_path).parent / LEDGER_FILENAME


def write_record(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8", newline="\n",
    )


def receipt_sidecar_path_for(ledger_path) -> Path:
    return Path(ledger_path).parent / RECEIPT_FILENAME


def load_sidecar_receipt(path):
    """只读读取派发包目录下的独立回执侧车 receipt.json。

    文件不存在返回 `(None, None)`；存在但读不出 / 不是对象 / 缺必填字段时
    返回 `(None, 原因)`，由调用方记入 errors 而不是静默当无回执。
    """
    sidecar = Path(path)
    if not sidecar.is_file():
        return None, None
    try:
        data = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"回执侧车读不出或不是合法 JSON：{type(exc).__name__}: {exc}"
    if not isinstance(data, dict):
        return None, "回执侧车顶层不是对象"
    missing = [
        key for key in RECEIPT_REQUIRED_FIELDS
        if not str(data.get(key) or "").strip()
    ]
    if missing:
        return None, "回执侧车缺少必填字段：" + "、".join(missing)
    return data, None


def write_receipt_sidecar(pack_dir, receipt: dict) -> Path:
    """原子写入派发包目录下的独立 receipt.json 侧车；不改 dispatch.json。"""
    pack = Path(pack_dir)
    if not (pack / LEDGER_FILENAME).is_file():
        raise LedgerError(f"派发包目录没有 {LEDGER_FILENAME}：{pack}")
    missing = [
        key for key in RECEIPT_REQUIRED_FIELDS
        if not str(receipt.get(key) or "").strip()
    ]
    if missing:
        raise LedgerError("回执缺少必填字段：" + "、".join(missing))
    payload = json.dumps({
        "receipt_at": str(receipt["receipt_at"]),
        "note": str(receipt["note"]),
        "recorded_at": str(receipt["recorded_at"]),
    }, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    target = pack / RECEIPT_FILENAME
    fd, tmp_name = tempfile.mkstemp(prefix=".receipt.", suffix=".tmp", dir=str(pack))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def _receipt_info(record):
    sidecar = record.get("_receipt_sidecar")
    if isinstance(sidecar, dict):
        return {
            "present": True,
            "source": "sidecar",
            "receipt_at": sidecar.get("receipt_at"),
            "note": sidecar.get("note"),
            "recorded_at": sidecar.get("recorded_at"),
        }
    for key in ("receipt_at", "receipt_received_at", "receipt"):
        value = record.get(key)
        if value:
            nested = value if isinstance(value, dict) else {}
            return {
                "present": True,
                "source": "ledger",
                "receipt_at": nested.get("receipt_at") or (value if isinstance(value, str) else None),
                "note": nested.get("note"),
                "recorded_at": nested.get("recorded_at"),
            }
    return {
        "present": False,
        "source": None,
        "receipt_at": None,
        "note": None,
        "recorded_at": None,
    }


def validate_record(data, path=None) -> dict:
    where = str(path) if path else "dispatch.json"
    if not isinstance(data, dict):
        raise LedgerError(f"{where} 顶层不是对象")
    if not isinstance(data.get("delivery"), dict):
        raise LedgerError(f"{where} 缺少 delivery 对象")
    dispatched_ms = data.get("dispatched_at_ms")
    if dispatched_ms is None:
        dispatched_ms = parse_iso_ms(data.get("dispatched_at"))
    try:
        dispatched_ms = int(dispatched_ms)
    except (TypeError, ValueError) as exc:
        raise LedgerError(f"{where} 缺少合法的 dispatched_at_ms / dispatched_at") from exc
    if dispatched_ms <= 0:
        raise LedgerError(f"{where} 的 dispatched_at_ms 必须为正数")
    record = dict(data)
    delivery = dict(record["delivery"])
    raw_target = delivery.get("raw_target")
    method = delivery.get("verification_method") or ""
    failure_handling = delivery.get("failure_handling") or ""
    dir_spec = delivery_verification.resolve_declared_local_dir_targets(
        method, raw_target, failure_handling)
    declared_local = None if dir_spec else delivery_verification.resolve_declared_local_target(
        method, raw_target, failure_handling)
    if dir_spec:
        delivery["target"] = dir_spec["directory"]
        delivery["kind"] = "local_dir"
        delivery["expect_files"] = [item["path"] for item in dir_spec["files"]]
        delivery["expect_length"] = None
        delivery["expect_status"] = None
    elif declared_local:
        delivery["target"] = declared_local
        delivery["kind"] = "local"
    elif delivery_verification.is_remote_manual_verification(
            method, raw_target, failure_handling):
        normalized = extract_target(raw_target) if raw_target else None
        if normalized:
            delivery["target"] = normalized
        elif not delivery.get("target"):
            delivery["target"] = raw_target
        delivery["kind"] = "remote"
    elif raw_target:
        normalized = extract_target(raw_target)
        if normalized:
            delivery["target"] = normalized
            if delivery.get("kind") not in ("http", "local"):
                delivery["kind"] = (
                    "http" if normalized.lower().startswith(("http://", "https://"))
                    else "local"
                )
    record["delivery"] = delivery
    record["dispatched_at_ms"] = dispatched_ms
    record["_path"] = where
    return record


def load_ledgers(packs_dir):
    """只读扫派发包目录：返回 `(records, legacy_skipped, errors)`。

    只有 `dispatch.md` 没有 `dispatch.json` 的历史派发包只计数、不报错、不回溯。
    """
    base = Path(packs_dir)
    if not base.is_dir():
        return [], 0, []
    records, errors, legacy = [], [], 0
    for pack_dir in sorted(path for path in base.iterdir() if path.is_dir()):
        ledger_file = pack_dir / LEDGER_FILENAME
        dispatch_file = pack_dir / "dispatch.md"
        if not ledger_file.is_file():
            if dispatch_file.is_file():
                legacy += 1
            continue
        try:
            raw = json.loads(ledger_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            errors.append({"slug": pack_dir.name, "path": str(ledger_file),
                           "reason": f"台账读不出或不是合法 JSON：{type(exc).__name__}: {exc}"})
            continue
        try:
            records.append(validate_record(raw, ledger_file))
        except LedgerError as exc:
            errors.append({"slug": pack_dir.name, "path": str(ledger_file), "reason": str(exc)})
            continue
        sidecar_path = receipt_sidecar_path_for(ledger_file)
        sidecar, sidecar_error = load_sidecar_receipt(sidecar_path)
        if sidecar_error:
            errors.append({"slug": pack_dir.name, "path": str(sidecar_path),
                           "reason": sidecar_error})
        elif sidecar:
            records[-1]["_receipt_sidecar"] = sidecar
    return records, legacy, errors


def record_timeout_seconds(record, default_timeout_minutes=DEFAULT_TIMEOUT_MINUTES,
                           dispatched_at_ms=None):
    """计算台账超时秒数；明确「次日 HH:MM 截止」优先于台账旧秒数与数字子时长。"""
    if dispatched_at_ms is None:
        dispatched_at_ms = record.get("dispatched_at_ms")
        if dispatched_at_ms is None:
            try:
                dispatched_at_ms = parse_iso_ms(record.get("dispatched_at"))
            except LedgerError:
                dispatched_at_ms = None
    deadline = parse_deadline_seconds(
        record.get("wait_timeout_raw"), dispatched_at_ms)
    if deadline:
        return deadline, "deadline"
    value = record.get("wait_timeout_seconds")
    if isinstance(value, (int, float)) and value > 0:
        return float(value), "ledger"
    parsed = parse_timeout_seconds(record.get("wait_timeout_raw"))
    if parsed:
        return parsed, "ledger"
    return float(default_timeout_minutes) * 60.0, "default"


def verify_record(record, http_timeout=HTTP_TIMEOUT_SECONDS):
    """按台账里的交付落点与断言实测，复用 delivery_verification 同一口径。"""
    delivery = record.get("delivery") or {}
    assertions = delivery.get("assertions") if isinstance(delivery.get("assertions"), dict) else delivery
    target = assertions.get("target")
    method = (delivery.get("verification_method")
              or assertions.get("verification_method") or "")
    raw_target = delivery.get("raw_target")
    failure_handling = (delivery.get("failure_handling")
                        or assertions.get("failure_handling") or "")
    dir_spec = delivery_verification.resolve_declared_local_dir_targets(
        method, raw_target, failure_handling)
    declared_local = None if dir_spec else delivery_verification.resolve_declared_local_target(
        method, raw_target, failure_handling)
    remote_manual = (not dir_spec and not declared_local
                     and delivery_verification.is_remote_manual_verification(
                         method, raw_target, failure_handling))
    if dir_spec:
        expect_size = assertions.get("expect_size")
        if expect_size is None:
            expect_size = _size_from_method(method)
        expect_sha256 = assertions.get("expect_sha256")
        if expect_sha256 is None:
            combined = " ".join([method, failure_handling or ""])
            sha_match = SHA256_RE.search(combined)
            expect_sha256 = sha_match.group(1).lower() if sha_match else None
        files = dir_spec["files"]
        if not files:
            receipt = _receipt_info(record)
            if receipt["present"]:
                names = delivery_verification.extract_filenames_from_note(
                    receipt.get("note") or "")
                base = dir_spec["directory"].rstrip("/\\")
                files = [
                    {"name": name, "path": f"{base}/{name}"}
                    for name in names
                ]
        return delivery_verification.verify_local_dir(
            dir_spec["directory"],
            files,
            expect_size=expect_size,
            expect_sha256=expect_sha256,
        )
    if declared_local:
        target = declared_local
        kind = "local"
    elif remote_manual:
        if raw_target:
            extracted = extract_target(raw_target)
            if extracted:
                target = extracted
        kind = "remote"
    else:
        if raw_target:
            extracted = extract_target(raw_target)
            if extracted:
                target = extracted
        kind = assertions.get("kind") or ("http" if str(target or "").lower().startswith(
            ("http://", "https://")) else "local")
        if str(target or "").lower().startswith(("http://", "https://")):
            kind = "http"
        elif kind not in ("http", "local", "remote"):
            kind = "local"
        if kind == "remote" and not remote_manual:
            kind = "local"
    if kind == "remote":
        shown = target or str(raw_target or "")
        receipt = _receipt_info(record)
        if receipt["present"]:
            return delivery_verification._result(
                "remote", shown, "RECEIPT_REGISTERED",
                f"远端/人工核验已登记回执：{shown}（receipt_at={receipt['receipt_at']}）",
                [{"name": "manual_receipt", "expected": True, "actual": True, "ok": True}],
                {"kind": "remote", "receipt_registered": True,
                 "receipt_source": receipt["source"], "receipt_at": receipt["receipt_at"],
                 "recorded_at": receipt["recorded_at"], "note": receipt["note"]},
            )
        return delivery_verification._result(
            "remote", shown, "MANUAL_VERIFY",
            f"远端/人工核验：{shown} 为远端路径或需人工核对，本机不自动核验；"
            f"等待远端回执并用 tools/record_dispatch_receipt.py 登记 {RECEIPT_FILENAME}",
            [{"name": "manual_receipt", "expected": True, "actual": False, "ok": False}],
            {"kind": "remote", "receipt_registered": False},
        )
    if not target:
        return delivery_verification._result(
            "unknown", str(delivery.get("raw_target") or ""), "NO_TARGET",
            "核验失败（取不到）：台账没有可识别为本地路径或 HTTP 地址的交付落点",
            [{"name": "target_recognized", "expected": True, "actual": False, "ok": False}],
        )
    if kind == "http":
        return delivery_verification.verify_http(
            target,
            expect_status=int(assertions.get("expect_status") or 200),
            expect_length=assertions.get("expect_length"),
            expect_sha256=assertions.get("expect_sha256"),
            expect_contains=assertions.get("expect_contains"),
            timeout=http_timeout,
        )
    expect_size = assertions.get("expect_size")
    if expect_size is None:
        expect_size = _size_from_method(method)
    expect_sha256 = assertions.get("expect_sha256")
    if expect_sha256 is None:
        combined = " ".join([method, delivery.get("failure_handling") or ""])
        sha_match = SHA256_RE.search(combined)
        expect_sha256 = sha_match.group(1).lower() if sha_match else None
    return delivery_verification.verify_local(
        target,
        expect_size=expect_size,
        expect_sha256=expect_sha256,
    )


def classify_reason(reason_code):
    if reason_code in ("NOT_FOUND", "NOT_A_FILE", "UNREADABLE", "NO_TARGET"):
        return "missing"
    if reason_code == "UNREACHABLE":
        return "unreachable"
    if reason_code == "MANUAL_VERIFY":
        return "manual"
    if reason_code in ("SIZE_MISMATCH", "HASH_MISMATCH", "HTTP_STATUS",
                       "LENGTH_MISMATCH", "CONTENT_MISMATCH"):
        return "mismatch"
    return "failed"


def alert_identity(finding):
    key = f"dispatch-pack:{finding['slug']}"
    fingerprint = "|".join([
        finding["kind"],
        finding["category"],
        finding["verification"]["reason_code"],
        str(finding.get("target") or ""),
        str(finding.get("timeout_minutes")),
    ])
    return key, fingerprint


def scan_packs(packs_dir=None, *, now_ms=None, default_timeout_minutes=DEFAULT_TIMEOUT_MINUTES,
               alert_state_file=None, cooldown_hours=None, include_alert=True,
               http_timeout=HTTP_TIMEOUT_SECONDS):
    """只读扫描派发包台账，列出超期未回执或交付核验失败的派发包。"""
    base = Path(packs_dir) if packs_dir else default_packs_dir()
    now_ms = int(now_ms if now_ms is not None else datetime.datetime.now(
        datetime.timezone.utc).timestamp() * 1000)
    records, legacy, errors = load_ledgers(base)
    cooldown = float(patrol_alert.DEFAULT_COOLDOWN_HOURS
                     if cooldown_hours is None else cooldown_hours)
    now_utc = datetime.datetime.fromtimestamp(now_ms / 1000.0, tz=datetime.timezone.utc)
    details = []
    findings = []
    for record in records:
        dispatched_ms = record["dispatched_at_ms"]
        timeout_seconds, timeout_source = record_timeout_seconds(
            record, default_timeout_minutes, dispatched_at_ms=dispatched_ms)
        timeout_minutes = round(timeout_seconds / 60.0, 1)
        timeout_ms = dispatched_ms + int(round(timeout_seconds * 1000))
        waited_minutes = round(max(0.0, (now_ms - dispatched_ms) / 60000.0), 1)
        overdue = now_ms >= timeout_ms
        try:
            verification = verify_record(record, http_timeout=http_timeout)
        except Exception as exc:  # 单包核验异常只记入该包，不中断其余包扫描
            slug = record.get("slug") or Path(record.get("_path", "")).parent.name
            delivery = record.get("delivery") or {}
            target_text = str(delivery.get("target") or delivery.get("raw_target") or "")
            verification = delivery_verification._result(
                "unknown", target_text, "VERIFY_ERROR",
                f"核验异常（{type(exc).__name__}: {exc}）",
                [{"name": "verify", "expected": "structured result",
                  "actual": type(exc).__name__, "ok": False}],
                {"error": str(exc)},
            )
            errors.append({
                "slug": slug,
                "path": record.get("_path"),
                "reason": f"核验异常（{type(exc).__name__}: {exc}）",
            })
        category = "ok" if verification.get("ok") else classify_reason(
            verification.get("reason_code"))
        receipt = _receipt_info(record)
        receipt_present = receipt["present"]
        finding = None
        state = "delivered"
        if not verification.get("ok"):
            mismatch = category == "mismatch"
            if mismatch or receipt_present or overdue:
                kind = "delivery_failed" if (mismatch or receipt_present and not overdue) \
                    else "overdue_no_receipt"
                if overdue and kind == "delivery_failed":
                    kind = "delivery_failed"
                target_display = (record.get("delivery") or {}).get("target") or str(
                    (record.get("delivery") or {}).get("raw_target") or "")
                message = verification.get("message") or ""
                if category == "manual" and overdue:
                    message = (
                        f"远端/人工核验超时未登记回执：{target_display} "
                        f"（已等待 {waited_minutes} 分钟，超时 {timeout_minutes} 分钟；"
                        f"收到远端回执后用 python tools/record_dispatch_receipt.py 登记 {RECEIPT_FILENAME}）"
                    )
                finding = {
                    "slug": record.get("slug") or Path(record.get("_path", "")).parent.name,
                    "kind": kind,
                    "overdue": overdue,
                    "category": category,
                    "target": (record.get("delivery") or {}).get("target"),
                    "dispatched_at": iso_from_ms(dispatched_ms),
                    "waited_minutes": waited_minutes,
                    "timeout_minutes": timeout_minutes,
                    "timeout_source": timeout_source,
                    "timeout_at": iso_from_ms(timeout_ms),
                    "ledger_path": record.get("_path"),
                    "verification": verification,
                    "message": message,
                }
                findings.append(finding)
            else:
                state = "pending"
        else:
            state = "delivered"
        details.append({
            "slug": record.get("slug"),
            "state": state,
            "overdue": overdue,
            "receipt_present": receipt_present,
            "receipt_source": receipt["source"],
            "receipt_at": receipt["receipt_at"],
            "receipt_registered": bool(
                receipt_present and verification.get("kind") == "remote"
                and verification.get("ok")),
            "dispatched_at": iso_from_ms(dispatched_ms),
            "waited_minutes": waited_minutes,
            "timeout_minutes": timeout_minutes,
            "timeout_source": timeout_source,
            "timeout_at": iso_from_ms(timeout_ms),
            "category": category,
            "reason_code": verification.get("reason_code"),
            "verification_kind": verification.get("kind"),
            "target": (record.get("delivery") or {}).get("target"),
            "ledger_path": record.get("_path"),
        })
    if include_alert and findings:
        state_path = (Path(alert_state_file) if alert_state_file
                      else patrol_alert.default_state_file())
        try:
            alert_state = patrol_alert.load_state(state_path)
            for finding in findings:
                key, fingerprint = alert_identity(finding)
                decision = patrol_alert.decide(
                    alert_state, key, fingerprint, now_utc, cooldown)
                decision["state_file"] = str(state_path)
                finding["alert"] = decision
        except patrol_alert.StateError as exc:
            errors.append({"slug": None, "path": str(state_path),
                           "reason": f"告警状态文件损坏或读不出：{exc}"})
    overdue_count = sum(1 for item in findings if item["kind"] == "overdue_no_receipt")
    failed_count = sum(1 for item in findings if item["kind"] == "delivery_failed")
    exit_code = 2 if errors else (1 if findings else 0)
    return {
        "generated_at": iso_from_ms(now_ms),
        "packs_dir": str(base),
        "read_only": True,
        "scanned": len(records),
        "legacy_skipped": legacy,
        "records": details,
        "findings": findings,
        "errors": errors,
        "summary": {
            "scanned": len(records),
            "delivered": sum(1 for item in details if item["state"] == "delivered"),
            "pending": sum(1 for item in details if item["state"] == "pending"),
            "findings": len(findings),
            "overdue_no_receipt": overdue_count,
            "delivery_failed": failed_count,
            "legacy_skipped": legacy,
            "errors": len(errors),
        },
        "exit_code": exit_code,
    }


def finding_lines(result):
    lines = []
    for finding in result.get("findings") or []:
        alert = finding.get("alert") or {}
        alert_text = f" alert={alert.get('decision')}" if alert else ""
        target = finding.get("target") or "（无落点）"
        lines.append(
            f"{finding['kind'].upper()} {finding['slug']} "
            f"waited={finding['waited_minutes']}min timeout={finding['timeout_minutes']}min "
            f"category={finding['category']} reason={finding['verification'].get('reason_code')} "
            f"target={target}{alert_text}"
        )
        if finding.get("message"):
            lines.append(f"  原因：{finding['message']}")
    for error in result.get("errors") or []:
        lines.append(f"LEDGER_ERROR {error.get('path') or error.get('slug')}: {error.get('reason')}")
    return lines


def summary_line(result):
    summary = result["summary"]
    return (
        f"合计：扫描 {summary['scanned']} 个派发包；"
        f"超期未回执 {summary['overdue_no_receipt']} 条；"
        f"交付核验失败 {summary['delivery_failed']} 条；"
        f"历史无台账跳过 {summary['legacy_skipped']} 条；"
        f"错误 {summary['errors']} 条"
    )


def render_human(result):
    lines = list(finding_lines(result))
    lines.append(summary_line(result))
    return "\n".join(lines)

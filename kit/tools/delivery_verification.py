#!/usr/bin/env python
"""交付核验执行与主持直发派发包的交付核验/等待超时兜底块校验（PRD-001 v0.28 §25 / AW-243）。

两部分：

1. **只读核验事实**：`verify_local` / `verify_http` 只读取本地文件或对给定 HTTP URL
   发起 GET，核对存在、字节数、SHA-256、HTTP 状态 200、长度与可选内容包含；返回
   结构化结果，区分「不可达（连接失败 / 超时 / 非 HTTP URL）」与「内容 / 状态不符」。
   不修改文件、不重传、不判内容质量、不访问给定 URL 之外的地址。
2. **派发包字段校验**：校验主持直发派发包中的「交付核验 / 等待超时兜底」块七个字段
   （交付落点、核验方式、核验失败处理、超时时间、超时后主动检查、升级动作、长等待
   或夜间检查）；缺失、空字段、裸占位、只写「无」/空泛套话或明显不合格的落点 /
   超时时间时抛 `DeliveryVerificationError`，调用方非零退出、stdout 零字节。
"""
from __future__ import annotations

import hashlib
import http.client
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

WORKSPACE_HINT = "{{WORKSPACE}}"

PLACEHOLDER = re.compile(r"\bTODO\b|\bTBD\b|\[待定\]|\{\{[^}]*\}\}|<[^<>]{1,80}>")
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
URL_TERMINATORS = r"\s；;，,。、：（）【】\[\]「」『』《》〈〉〔〕！？`\"“”‘’<>"
# 本地路径可含空格；只以中文 / ASCII 分隔符、括号、引号与换行制表符为边界。
LOCAL_TERMINATORS = r"\t\r\n\f\v；;，,。、：（）【】\[\]「」『』《》〈〉〔〕！？`\"“”‘’<>"
CJK_CHAR = r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
# 未包裹路径遇到「空格 + 中文描述」时在此截断（反引号等包裹的含空格路径保留原样）。
LOCAL_SPACE_CJK_RE = re.compile(rf"[ \t]+(?=[{CJK_CHAR}])")
TARGET_TERMINATORS = URL_TERMINATORS
ABSOLUTE_TARGET_RE = re.compile(
    rf"(https?://[^{URL_TERMINATORS}]+|(?<![A-Za-z0-9])[A-Za-z]:[\\/][^{LOCAL_TERMINATORS}]+|\\\\[^{LOCAL_TERMINATORS}]+|(?<![A-Za-z0-9{CJK_CHAR}_])/(?![ \t\r\n])[^{LOCAL_TERMINATORS}]+)"
)
WRAPPED_TOKEN_RE = re.compile(
    r"`+([^`\n]+)`+"
    r"|“([^”\n]+)”"
    r"|‘([^’\n]+)’"
    r"|\"([^\"\n]+)\""
    r"|'([^'\n]+)'"
    r"|<([^<>\n]+)>"
)
WRAPPED_URL_FULL_RE = re.compile(rf"^https?://[^{URL_TERMINATORS}]+$")
WRAPPED_LOCAL_FULL_RE = re.compile(
    rf"^(?:[A-Za-z]:[\\/]|\\\\|/)[^{LOCAL_TERMINATORS}]+$"
)
TARGET_TRAILING = "。.）)」』】》〉〕"
WRAPPER_CHARS = "`'\"“”‘’<>"
TRAILING_CHARS = TARGET_TRAILING + WRAPPER_CHARS + " \t\r\n"
PATH_ARG_RE = re.compile(r"--path(?:\s+|=)")
LOCAL_PREFERENCE_RE = re.compile(
    r"本地落盘为准|以本地落盘|本地落盘核验|以本地(?:路径|文件)?为准|按本地(?:落盘|路径|文件)核验"
)
LOCAL_LANDING_MARKER_RE = re.compile(
    r"母机收件落点|本地收件落点|本机收件落点|母机落点|本机落点|本地落点|落盘"
)
EXPLICIT_LOCAL_DIR_MARKER_RE = re.compile(
    r"母机收件目录|本地收件目录|本机收件目录|收件目录"
)
LOCAL_VERIFICATION_RE = re.compile(
    r"本地落盘为准|以本地落盘|本地落盘核验|以本地(?:路径|文件)?为准|按本地(?:落盘|路径|文件)核验"
    r"|(?:协调方|母机|本机|本地)\s*落盘为准"
    r"|核对\s*(?:本地|母机|本机|上传|uploads?)?\s*(?:收件)?(?:落点)?\s*文件"
    r"|核对\s*(?:上传|uploads?)\s*落点"
    r"|核验\s*(?:本地|母机|本机)\s*文件"
    r"|(?:本地|母机|本机)\s*(?:收件)?文件\s*(?:存在|为准|核验|核对|检查)"
    r"|GET\s*(?:/\S*)?\s*(?:返回\s*)?404\s*属(?:于)?(?:服务器|服务|上传服务)?设计"
    r"|上传服务\s*GET\s*404\s*属(?:于)?设计",
    re.I,
)
LOCAL_DIR_MARKER_RE = re.compile(
    rf"(?:母机|本机|本地|协调方|协调侧)\s*(?:收件|上传|落地|uploads?)?\s*目录\s*(?:为|是|[:：])\s*([^\n]+)"
)
LOCAL_DIR_VERIFICATION_RE = re.compile(
    r"逐一\s*(?:核对|核验|检查|确认)"
    r"|(?:核对|核验|检查)[^。；;\n]{0,30}(?:母机|本机|本地|上传|uploads?)?\s*(?:收件)?\s*目录"
    r"|(?:母机|本机|本地)\s*(?:uploads?|上传|收件)\s*目录[^。；;\n]{0,24}(?:核对|核验|检查|存在)"
    r"|目录下[^。；;\n]{0,24}(?:逐一|核对|核验|检查|各文件|上述)",
    re.I,
)
URL_CANDIDATE_RE = re.compile(rf"https?://[^{URL_TERMINATORS}]+")
DIRECTORY_CONTEXT_RE = re.compile(
    r"(?:母机|本机|本地|协调方|协调侧|上传)\s*(?:收件|上传|落地|uploads?)?\s*目录"
    r"|收件目录|目录落点"
)
EXPECTED_MARKER_RE = re.compile(r"预期(?:文件|交付|产出|结果|文件名)?\s*[:：]?\s*")
EXPECTED_SEGMENT_SPLIT_RE = re.compile(
    r"[；;。\n\r]|预览|回执|https?://|）|\)"
)
FILENAME_TOKEN_RE = re.compile(
    r"^[^\s/\\:*?\"<>|`'“”‘’，。；、（）()与和及]+\.[A-Za-z0-9]{1,8}$"
)
FILENAME_FIND_RE = re.compile(
    r"(?<![^\s/\\:*?\"<>|`'“”‘’，。；、（）()与和及])"
    r"[^\s/\\:*?\"<>|`'“”‘’，。；、（）()与和及]+\.[A-Za-z0-9]{1,8}"
)
SELF_CHOSEN_NAME_RE = re.compile(
    r"文件名自定|名字自定|自定(?:文件名|命名|名称)|以回执(?:中)?(?:登记|给出|注明)?(?:的)?文件名"
)
REMOTE_VERIFICATION_RE = re.compile(
    r"远端回执"
    r"|父会话\s*(?:回执|核对|核验|检查|确认|复核|验证|读取|说明|回报)"
    r"|回报\s*父会话"
    r"|A-AAA\s*(?:远端|本机|侧)"
    r"|(?:远端|人工)\s*(?:核验|核对|检查|确认|复核|验证)"
    r"|人工核验"
    r"|协调侧\s*(?:读取|读|核对|核验|检查|确认|复核|验证)"
    r"|远端[^。；;\n]{0,20}(?:核对|核验|检查|确认|复核|验证)"
    r"|(?:协调侧|协调方|母机|本机|本地)[^。；;\n]{0,16}(?:核对|核验|检查|确认|复核|验证)[^。；;\n]{0,16}远端"
    r"|(?:核验|核对)?回执\s*(?:结论|给出|声明|确认|不一致|不含)"
    r"|(?:核对|核验|检查|确认)\s*回执",
    re.I,
)


def _trim_target(text):
    return str(text or "").rstrip(TRAILING_CHARS)


def _trim_local_description(candidate):
    """未包裹本地路径遇「空格 + 中文描述」截断；URL 与包裹 token 不受影响。"""
    shown = str(candidate or "")
    if not shown or shown.lower().startswith(("http://", "https://")):
        return _trim_target(shown)
    match = LOCAL_SPACE_CJK_RE.search(shown)
    if match:
        shown = shown[:match.start()]
    return _trim_target(shown)


def _wrapped_candidates(source):
    for match in WRAPPED_TOKEN_RE.finditer(source):
        token = next((group for group in match.groups() if group is not None), "")
        candidate = _trim_target(token.strip())
        if candidate:
            yield candidate


def extract_absolute_target(value):
    """从文本里提取第一个本地绝对路径或 HTTP(S) URL，并去掉包裹符与边界注释。

    先按出现顺序扫描反引号 / 常见引号 / 尖括号包裹的 token：只有整体是
    http(s) URL 或绝对本地路径的 token 才算落点（普通命令 token 跳过），
    内部空格保留；没有合格包裹 token 时再按文本边界提取。
    """
    source = str(value or "")
    for candidate in _wrapped_candidates(source):
        if (WRAPPED_URL_FULL_RE.fullmatch(candidate)
                or WRAPPED_LOCAL_FULL_RE.fullmatch(candidate)):
            return candidate
    match = ABSOLUTE_TARGET_RE.search(source)
    if not match:
        return None
    candidate = _trim_target(match.group(1))
    if not candidate.lower().startswith(("http://", "https://")):
        candidate = _trim_local_description(candidate)
    return candidate or None


def extract_local_target(value):
    """从文本里提取第一个本地绝对路径（跳过 HTTP(S) URL）。"""
    source = str(value or "")
    for candidate in _wrapped_candidates(source):
        if WRAPPED_LOCAL_FULL_RE.fullmatch(candidate):
            return candidate
    for match in ABSOLUTE_TARGET_RE.finditer(source):
        candidate = _trim_target(match.group(1))
        if candidate and not candidate.lower().startswith(("http://", "https://")):
            candidate = _trim_local_description(candidate)
        if candidate and not candidate.lower().startswith(("http://", "https://")):
            return candidate
    return None


def extract_path_argument(text):
    """从核验方式文本里提取显式 `--path <绝对路径>` 参数；只认绝对路径。"""
    source = str(text or "")
    quote_pairs = {"\"": "\"", "'": "'", "`": "`", "“": "”", "‘": "’"}
    for match in PATH_ARG_RE.finditer(source):
        rest = source[match.end():]
        if not rest:
            continue
        if rest[0] in quote_pairs:
            closing = quote_pairs[rest[0]]
            end = rest.find(closing, 1)
            raw = rest[1:end] if end != -1 else rest[1:]
        else:
            raw = re.split(r"[\s`\"'<>“”‘’，。；、）】]", rest, maxsplit=1)[0]
        candidate = _trim_target(raw)
        if not candidate:
            continue
        if re.match(r"^(?:[A-Za-z]:[\\/]|\\\\|/)", candidate):
            return candidate
    return None


def extract_marked_local_target(raw_target):
    """从 `raw_target` 的显式母机/本地收件标记（落盘 / 母机收件落点等）后取本地绝对路径。"""
    source = str(raw_target or "")
    for match in LOCAL_LANDING_MARKER_RE.finditer(source):
        local = extract_local_target(source[match.end():])
        if local:
            return local
    return None


def extract_marked_local_dir(raw_target):
    """从 `raw_target` 的显式母机/本地收件目录标记后取本地绝对目录路径。"""
    source = str(raw_target or "")
    for match in LOCAL_DIR_MARKER_RE.finditer(source):
        local = extract_local_target(match.group(1))
        if local:
            return local.rstrip("/\\")
    return None


def extract_http_urls(value):
    """按出现顺序提取文本里的所有 HTTP(S) URL（去重、去包裹符）。"""
    urls = []
    for match in URL_CANDIDATE_RE.finditer(str(value or "")):
        candidate = _trim_target(match.group(0))
        if candidate and candidate not in urls:
            urls.append(candidate)
    return urls


def expected_file_names_from_urls(urls):
    """由各交付 URL 的 path basename 组成预期文件名清单（保序去重）。"""
    names = []
    for url in urls or []:
        try:
            path = urllib.parse.urlsplit(str(url)).path
        except ValueError:
            continue
        path = path.rstrip("/")
        name = path.rsplit("/", 1)[-1]
        name = urllib.parse.unquote(name).strip()
        if name and name not in names:
            names.append(name)
    return names


def extract_declared_directory(raw_target):
    """从 `raw_target` 取明确标注为收件目录的本地绝对路径。

    支持「母机收件目录为/是/：<路径>」的既有标记、路径以 `/` 或反斜杠结尾，
    以及路径前后紧邻「母机收件目录 / 收件目录 / 目录落点」标记的写法。
    """
    source = str(raw_target or "")
    marked = extract_marked_local_dir(source)
    if marked:
        return marked
    candidates = []
    for match in WRAPPED_TOKEN_RE.finditer(source):
        token = next((group for group in match.groups() if group is not None), "")
        candidate = _trim_target(token.strip())
        if candidate and WRAPPED_LOCAL_FULL_RE.fullmatch(candidate):
            candidates.append((match.start(), match.end(), candidate))
    for match in ABSOLUTE_TARGET_RE.finditer(source):
        candidate = _trim_target(match.group(1))
        if candidate and not candidate.lower().startswith(("http://", "https://")):
            candidate = _trim_local_description(candidate)
        if candidate and not candidate.lower().startswith(("http://", "https://")):
            candidates.append((match.start(), match.end(), candidate))
    for start, end, candidate in sorted(candidates, key=lambda item: item[0]):
        if candidate.endswith(("/", "\\")):
            return candidate.rstrip("/\\")
        context = source[max(0, start - 16):min(len(source), end + 24)]
        if DIRECTORY_CONTEXT_RE.search(context):
            return candidate.rstrip("/\\")
    return None


def _filename_tokens_from_segment(segment):
    names = []
    for match in WRAPPED_TOKEN_RE.finditer(segment):
        token = next((group for group in match.groups() if group is not None), "").strip()
        if token and FILENAME_TOKEN_RE.fullmatch(token) and token not in names:
            names.append(token)
    for match in FILENAME_FIND_RE.finditer(segment):
        token = _trim_target(match.group(0))
        if token and FILENAME_TOKEN_RE.fullmatch(token) and token not in names:
            names.append(token)
    return names


def extract_expected_file_names_from_text(raw_target):
    """从 `raw_target` 的「预期 …」文本里提取明确列出的单/多预期文件名。"""
    source = str(raw_target or "")
    match = EXPECTED_MARKER_RE.search(source)
    if not match:
        return []
    segment = EXPECTED_SEGMENT_SPLIT_RE.split(source[match.end():], maxsplit=1)[0]
    return _filename_tokens_from_segment(segment)


def extract_filenames_from_note(note):
    """从回执 note 等自由文本里提取明确写出的文件名（丢弃 URL 与目录路径）。"""
    return _filename_tokens_from_segment(str(note or ""))


def _normalized_directory(path):
    return str(path or "").replace("\\", "/").rstrip("/").lower()


def resolve_declared_local_dir_targets(method, raw_target, failure_handling=None):
    """母机收件目录核验：目录 + 明确预期文件名清单。

    支持两类目录落点写法：
    1. `raw_target` 明确写「母机收件目录 / 收件目录 / 目录路径」并在文本「预期 …」
       列出明确预期文件名（单/多 `zip`，反引号/引号、顿号/与等分隔），按这些文件
       逐一核验；
    2. 既有 R-052：`raw_target` 同时列多个 HTTP(S) URL 并给出母机收件目录，按
       各 URL basename 去重成 ≥2 个预期文件，且核验方式/失败处理声明逐目录核对。

    此外，目录本身就是首要落点或写明「文件名自定」时也归为 `local_dir`（预期文件
    清单为空，不当作文件、不因目录存在通过；可再由回执登记文件名核验）。
    显式 `--path <绝对路径>`、单文件母机收件落点、纯 URL 保持原行为。
    """
    method_text = str(method or "")
    failure_text = str(failure_handling or "")
    for text in (method_text, failure_text):
        if extract_path_argument(text):
            return None
    raw = str(raw_target or "")
    if extract_marked_local_target(raw):
        return None
    directory = extract_declared_directory(raw)
    if not directory:
        return None
    base = directory.rstrip("/\\")
    urls = extract_http_urls(raw)
    text_names = extract_expected_file_names_from_text(raw)
    if text_names:
        return {
            "kind": "local_dir",
            "directory": base,
            "urls": urls,
            "files": [
                {"name": name, "path": f"{base}/{name}"}
                for name in text_names
            ],
            "expected_names": text_names,
        }
    if len(urls) >= 2:
        names = expected_file_names_from_urls(urls)
        if len(names) >= 2:
            combined = "\n".join([method_text, failure_text])
            if LOCAL_DIR_VERIFICATION_RE.search(combined):
                return {
                    "kind": "local_dir",
                    "directory": base,
                    "urls": urls,
                    "files": [
                        {"name": name, "path": f"{base}/{name}"}
                        for name in names
                    ],
                    "expected_names": names,
                }
    primary = extract_absolute_target(raw)
    if primary and _normalized_directory(primary) == _normalized_directory(base):
        return {
            "kind": "local_dir",
            "directory": base,
            "urls": urls,
            "files": [],
            "expected_names": [],
        }
    if SELF_CHOSEN_NAME_RE.search(raw):
        return {
            "kind": "local_dir",
            "directory": base,
            "urls": urls,
            "files": [],
            "expected_names": [],
        }
    return None


def resolve_declared_local_target(method, raw_target, failure_handling=None):
    """核验方式 / 失败处理声明的本地收件落点；显式 `--path` 始终最高优先。

    仅当 `raw_target` 明确标注母机/本地收件绝对路径（如「（落盘 `D:/...`）」
    「（母机收件落点为 `D:/...`）」）且核验方式或失败处理明确声明核对本地文件 /
    本地落盘为准 / 上传服务 GET 404 属设计时，才切换到该本地路径；纯 URL 仍走 HTTP。
    """
    method_text = str(method or "")
    failure_text = str(failure_handling or "")
    for text in (method_text, failure_text):
        declared = extract_path_argument(text)
        if declared:
            return declared
    combined = "\n".join([method_text, failure_text])
    if LOCAL_PREFERENCE_RE.search(combined):
        local = extract_local_target(raw_target)
        if local:
            return local
    marked = extract_marked_local_target(raw_target)
    if marked and LOCAL_VERIFICATION_RE.search(combined):
        return marked
    return None


def is_remote_manual_verification(method, raw_target, failure_handling=None):
    """核验方式 / 失败处理是否明确声明远端回执或协调侧核对远端路径。

    仅当同时满足：① 核验方式或失败处理明确写「远端回执」「远端核对」
    「协调侧核对…远端」等；② `raw_target` 不是 HTTP(S) URL；③ 没有 R-050
    的母机 / 本地收件落点标注或显式本地落盘声明时，才识别为远端 / 人工核验。
    普通本地路径、纯 URL 与本地收件包保持各自原行为。
    """
    raw = str(raw_target or "")
    method_text = str(method or "")
    failure_text = str(failure_handling or "")
    combined = "\n".join([method_text, failure_text, raw])
    if not REMOTE_VERIFICATION_RE.search(combined):
        return False
    if resolve_declared_local_target(method_text, raw, failure_text):
        return False
    if LOCAL_LANDING_MARKER_RE.search(raw) or EXPLICIT_LOCAL_DIR_MARKER_RE.search(raw):
        return False
    target = extract_absolute_target(raw)
    if target and target.lower().startswith(("http://", "https://")):
        return False
    return True


def _prepare_http_url(url):
    """把展示用 URL 规范成可请求的 ASCII URL；不合法时返回 `(None, 原因)`。"""
    shown = str(url)
    if not re.match(r"^https?://", shown, re.I):
        return None, "不是 http:// 或 https:// 地址"
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in shown):
        return None, "URL 含空白或控制字符（畸形 URL）"
    try:
        parts = urllib.parse.urlsplit(shown)
    except ValueError as exc:
        return None, f"URL 畸形（{type(exc).__name__}: {exc}）"
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return None, "URL 缺少主机名或协议不合法（畸形 URL）"
    try:
        quoted_path = urllib.parse.quote(parts.path, safe="/%:@!$&'()*+,;=-._~")
        quoted_query = urllib.parse.quote(parts.query, safe="/?%:@!$&'()*+,;=-._~")
        normalized = urllib.parse.urlunsplit(
            (parts.scheme, parts.netloc, quoted_path, quoted_query, parts.fragment)
        )
        normalized.encode("ascii")
    except (UnicodeEncodeError, ValueError) as exc:
        return None, f"URL 含非 ASCII 主机或无法编码字符（{type(exc).__name__}: {exc}）"
    return normalized, None
GENERIC_VAGUE = re.compile(
    r"^(无|没有|暂无|略|n/a|na|none|nil|不适用|待定|有需要再查(看)?|需要时再?查(看)?|"
    r"看情况|视情况|确认一下|注意一下|随时查看|及时处理|稍后再看|以后再说)$"
)
HAS_TIME_UNIT = re.compile(r"\d+\s*(秒|分钟|分|小时|时|天|周)")
DELIVERY_SECTIONS = (
    ("target", ("交付落点", "落点"), "交付落点"),
    ("method", ("核验方式", "核验口径"), "核验方式"),
    ("failure", ("核验失败处理", "失败处理"), "核验失败处理"),
    ("timeout", ("超时时间",), "超时时间"),
    ("timeout_check", ("超时后主动检查", "主动检查"), "超时后主动检查"),
    ("escalation", ("升级动作",), "升级动作"),
    ("long_check", ("长等待或夜间检查", "长等待/夜间检查", "夜间检查", "定时检查"), "长等待或夜间检查"),
)
DELIVERY_LABELS = {key: label for key, _aliases, label in DELIVERY_SECTIONS}
DELIVERY_SEPARATOR = "--- 交付核验与等待超时兜底（自动注入，不是协调会话手写） ---"

FIELD_TOKENS = {
    "method": ("存在", "字节", "大小", "sha", "sha-256", "哈希", "hash", "http", "200", "长度", "get", "内容"),
    "failure": ("重试", "重传", "回报", "报回", "纠偏", "通知", "阻塞", "失败", "处理"),
    "timeout_check": ("任务摘要", "队列", "上传目录", "日志", "文件", "http", "get",
                      "get_task_digest", "list_session_queue", "wait_audit", "巡检", "状态", "落点"),
    "escalation": ("催办", "重发", "重传", "通知", "用户", "标记阻塞", "阻塞",
                   "steer", "升级", "重试"),
    "long_check": ("cindy_scheduler", "scheduler", "定时", "周期", "巡检", "检查点", "每小时", "每小时检查"),
}


class DeliveryVerificationError(ValueError):
    """派发包的交付核验 / 等待超时兜底块缺失或不合格。"""


def _cleaned(value):
    return re.sub(r"[#>*_`|\-\s:：，,。.；;、…（）()\[\]【】]+", "", value or "")


def _generic_or_empty(value):
    cleaned = _cleaned(value).lower()
    if not cleaned or cleaned in ("无", "没有", "暂无", "略", "na", "n/a", "none", "nil", "不适用"):
        return True
    return bool(GENERIC_VAGUE.fullmatch(cleaned))


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def _result(kind, target, code="OK", message="", checks=None, actual=None):
    checks = checks or []
    return {
        "ok": code in ("OK", "RECEIPT_REGISTERED"),
        "kind": kind,
        "target": target,
        "reason_code": code,
        "message": message,
        "checks": checks,
        "actual": actual or {},
    }


def verify_local(path, expect_size=None, expect_sha256=None):
    shown = str(path)
    target = Path(path)
    if not target.exists():
        return _result(
            "local", shown, "NOT_FOUND",
            f"核验失败（未找到）：{shown} 不存在",
            [{"name": "exists", "expected": True, "actual": False, "ok": False}],
            {"exists": False},
        )
    if not target.is_file():
        return _result(
            "local", shown, "NOT_A_FILE",
            f"核验失败（落点不是文件）：{shown} 是目录或非常规文件",
            [{"name": "is_file", "expected": True, "actual": False, "ok": False}],
            {"exists": True, "is_file": False},
        )
    try:
        data = target.read_bytes()
    except OSError as exc:
        return _result(
            "local", shown, "UNREADABLE",
            f"核验失败（读不出）：{shown}（{type(exc).__name__}: {exc}）",
            [{"name": "readable", "expected": True, "actual": False, "ok": False}],
        )
    size = len(data)
    digest = _sha256_bytes(data)
    checks = [{"name": "exists", "expected": True, "actual": True, "ok": True},
              {"name": "size", "expected": expect_size, "actual": size, "ok": True}]
    if expect_size is not None and size != expect_size:
        return _result(
            "local", shown, "SIZE_MISMATCH",
            f"核验失败（大小不符）：{shown} 期望 {expect_size} 字节，实际 {size} 字节",
            [{"name": "exists", "expected": True, "actual": True, "ok": True},
             {"name": "size", "expected": expect_size, "actual": size, "ok": False}],
            {"exists": True, "size": size, "sha256": digest},
        )
    checks.append({"name": "sha256", "expected": expect_sha256.lower() if expect_sha256 else None,
                   "actual": digest, "ok": True})
    if expect_sha256 is not None and digest != expect_sha256.lower():
        return _result(
            "local", shown, "HASH_MISMATCH",
            f"核验失败（哈希不符）：{shown} 期望 sha256 {expect_sha256.lower()}，实际 {digest}",
            [{"name": "exists", "expected": True, "actual": True, "ok": True},
             {"name": "size", "expected": expect_size, "actual": size, "ok": True},
             {"name": "sha256", "expected": expect_sha256.lower(), "actual": digest, "ok": False}],
            {"exists": True, "size": size, "sha256": digest},
        )
    return _result(
        "local", shown, "OK",
        f"核验通过：{shown} 存在，{size} 字节，sha256 {digest}",
        checks,
        {"exists": True, "size": size, "sha256": digest},
    )


def verify_local_dir(directory, expected_files, expect_size=None, expect_sha256=None):
    """按预期文件清单逐一核验母机收件目录；目录存在本身不算通过。"""
    shown_dir = str(directory)
    files = [
        item if isinstance(item, dict) else {"name": Path(str(item)).name, "path": str(item)}
        for item in (expected_files or [])
    ]
    missing = []
    mismatched = []
    per_file = []
    checks = []
    for item in files:
        path = item["path"]
        name = item.get("name") or Path(path).name
        result = verify_local(path, expect_size=expect_size,
                              expect_sha256=expect_sha256)
        per_file.append({
            "name": name,
            "path": path,
            "ok": bool(result.get("ok")),
            "reason_code": result.get("reason_code"),
            "message": result.get("message"),
        })
        checks.append({
            "name": f"file:{name}",
            "expected": True,
            "actual": result.get("ok"),
            "ok": bool(result.get("ok")),
        })
        if not result.get("ok"):
            if result.get("reason_code") == "NOT_FOUND":
                missing.append(name)
            else:
                mismatched.append({
                    "name": name,
                    "reason_code": result.get("reason_code"),
                    "message": result.get("message"),
                })
    actual = {
        "directory": shown_dir,
        "expected_files": [item["name"] for item in files],
        "present_files": [
            row["name"] for row in per_file if row["ok"]
        ],
        "missing": missing,
        "mismatched": mismatched,
        "files": per_file,
    }
    if not files:
        return _result(
            "local_dir", shown_dir, "NO_TARGET",
            f"核验失败（取不到）：母机收件目录 {shown_dir} 没有明确的预期文件清单"
            f"（自定文件名需在回执登记文件名；目录存在不算通过）",
            [{"name": "expected_files", "expected": ">=1", "actual": 0, "ok": False}],
            actual,
        )
    if mismatched:
        first = mismatched[0]
        detail = "；".join(
            f"{row['name']}（{row['reason_code']}）" for row in mismatched
        )
        message = f"核验失败（多文件母机收件目录不符）：{shown_dir} 中 {detail}"
        if missing:
            message += f"；缺失：{'、'.join(missing)}"
        return _result(
            "local_dir", shown_dir, first["reason_code"], message, checks, actual,
        )
    if missing:
        message = (
            f"核验失败（多文件母机收件目录未齐全）：{shown_dir} 缺 {len(missing)} 个预期文件："
            f"{'、'.join(missing)}（已到 {len(files) - len(missing)}/{len(files)}）"
        )
        return _result("local_dir", shown_dir, "NOT_FOUND", message, checks, actual)
    return _result(
        "local_dir", shown_dir, "OK",
        f"核验通过：多文件母机收件目录 {shown_dir} 预期 {len(files)} 个文件齐全"
        f"（{'、'.join(item['name'] for item in files)}）",
        checks, actual,
    )


def verify_http(url, expect_status=200, expect_length=None, expect_sha256=None,
                expect_contains=None, timeout=10):
    shown = str(url)
    if not re.match(r"^https?://", shown, re.I):
        return _result(
            "http", shown, "UNREACHABLE",
            f"核验失败（不可达 / 非 HTTP URL）：{shown} 不是 http:// 或 https:// 地址",
            [{"name": "url_scheme", "expected": "http(s)", "actual": shown, "ok": False}],
        )
    request_url, url_problem = _prepare_http_url(shown)
    if url_problem:
        return _result(
            "http", shown, "UNREACHABLE",
            f"核验失败（不可达 / 无效 URL）：{shown}（{url_problem}）",
            [{"name": "url_valid", "expected": True, "actual": False, "ok": False}],
        )
    try:
        request = urllib.request.Request(request_url, method="GET")
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", None)
            if status is None:
                status = response.getcode()
            body = response.read()
    except urllib.error.HTTPError as exc:
        status = exc.code
        return _result(
            "http", shown, "HTTP_STATUS",
            f"核验失败（HTTP 状态不符）：{shown} GET 返回 {status}，期望 {expect_status}",
            [{"name": "http_status", "expected": expect_status, "actual": status, "ok": False}],
            {"status": status},
        )
    except (urllib.error.URLError, socket.timeout, TimeoutError, OSError,
            ValueError, http.client.HTTPException) as exc:
        reason = getattr(exc, "reason", exc)
        return _result(
            "http", shown, "UNREACHABLE",
            f"核验失败（不可达 / URL 无效）：{shown} 连接失败、超时或无法编码请求"
            f"（{type(exc).__name__}: {reason}）",
            [{"name": "reachable", "expected": True, "actual": False, "ok": False}],
        )
    size = len(body)
    digest = _sha256_bytes(body)
    checks = [{"name": "http_status", "expected": expect_status, "actual": status,
               "ok": status == expect_status}]
    if status != expect_status:
        return _result(
            "http", shown, "HTTP_STATUS",
            f"核验失败（HTTP 状态不符）：{shown} GET 返回 {status}，期望 {expect_status}",
            checks, {"status": status, "length": size},
        )
    checks.append({"name": "length", "expected": expect_length, "actual": size, "ok": True})
    if expect_length is not None and size != expect_length:
        return _result(
            "http", shown, "LENGTH_MISMATCH",
            f"核验失败（长度不符）：{shown} 期望 {expect_length} 字节，实际 {size} 字节",
            [{"name": "http_status", "expected": expect_status, "actual": status, "ok": True},
             {"name": "length", "expected": expect_length, "actual": size, "ok": False}],
            {"status": status, "length": size, "sha256": digest},
        )
    checks.append({"name": "sha256", "expected": expect_sha256.lower() if expect_sha256 else None,
                   "actual": digest, "ok": True})
    if expect_sha256 is not None and digest != expect_sha256.lower():
        return _result(
            "http", shown, "HASH_MISMATCH",
            f"核验失败（哈希不符）：{shown} 期望 sha256 {expect_sha256.lower()}，实际 {digest}",
            [{"name": "http_status", "expected": expect_status, "actual": status, "ok": True},
             {"name": "length", "expected": expect_length, "actual": size, "ok": True},
             {"name": "sha256", "expected": expect_sha256.lower(), "actual": digest, "ok": False}],
            {"status": status, "length": size, "sha256": digest},
        )
    if expect_contains is not None:
        contains = expect_contains in body.decode("utf-8", errors="replace")
        checks.append({"name": "contains", "expected": expect_contains, "actual": contains, "ok": contains})
        if not contains:
            return _result(
                "http", shown, "CONTENT_MISMATCH",
                f"核验失败（内容不符）：{shown} 响应中未找到期望内容 {expect_contains!r}",
                checks, {"status": status, "length": size, "sha256": digest},
            )
    return _result(
        "http", shown, "OK",
        f"核验通过：{shown} GET 200，{size} 字节，sha256 {digest}",
        checks,
        {"status": status, "length": size, "sha256": digest},
    )


def parse_block(text):
    """从交付核验 / 等待超时兜底块中解析 7 个字段；返回 `(fields, missing)`。"""
    fields = {}
    for raw_line in (text or "").splitlines():
        stripped = raw_line.strip().lstrip("-*#> \t").strip()
        if not stripped:
            continue
        match = re.match(r"^([^:：]{1,30})[:：]\s*(.*)$", stripped)
        if not match:
            continue
        label, body = match.group(1).strip(), match.group(2).strip()
        for key, aliases, canonical in DELIVERY_SECTIONS:
            if key in fields:
                continue
            if label in aliases or any(label.startswith(alias) for alias in aliases):
                fields[key] = body
                break
    missing = [DELIVERY_LABELS[key] for key, _aliases, _canonical in DELIVERY_SECTIONS if key not in fields]
    return fields, missing


def validate_block(text):
    """校验交付核验与等待超时兜底块，返回 `(fields, problems)`。"""
    if not (text or "").strip():
        return {}, ["交付核验与等待超时兜底块是空的"]
    fields, missing = parse_block(text)
    problems = []
    if missing:
        problems.append("缺字段：" + "、".join(missing))
    placeholders = sorted({match.group(0) for match in PLACEHOLDER.finditer(text or "")})
    if placeholders:
        problems.append("含裸占位（还没填写）：" + "、".join(placeholders[:5]))
    for key, _aliases, label in DELIVERY_SECTIONS:
        if key not in fields:
            continue
        value = fields[key].strip()
        if _generic_or_empty(value):
            problems.append(f"「{label}」为空或只写了「无」/空泛套话：{value!r}")
            continue
        if key == "target":
            if not ABSOLUTE_TARGET_RE.search(value):
                problems.append(
                    f"「{label}」必须是可验证落点（本地绝对路径或 HTTP / 共享地址，例如 D:/out/v.mp4 或 http://...）：{value!r}"
                )
        elif key == "timeout":
            cleaned = _cleaned(value)
            if not HAS_TIME_UNIT.search(value) or re.search(r"无期限|一直等|无限等待|尽快|及时|马上|待定", cleaned):
                problems.append(f"「{label}」要写具体时间数值与单位（如 15 分钟 / 2 小时）：{value!r}")
        elif key in FIELD_TOKENS:
            low = value.lower()
            if not any(token in low for token in FIELD_TOKENS[key]):
                problems.append(
                    f"「{label}」空泛，没写具体可执行动作（要含 " + " / ".join(FIELD_TOKENS[key][:5]) + " 之类具体内容）：{value!r}"
                )
    return fields, problems


def load_block(path):
    source = Path(path)
    if not source.is_file():
        raise DeliveryVerificationError(f"--delivery-verification 文件不存在或不可读：{path}")
    try:
        text = source.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise DeliveryVerificationError(
            f"--delivery-verification 文件读不出来：{path}（{type(exc).__name__}: {exc}）"
        ) from exc
    fields, problems = validate_block(text)
    if problems:
        raise DeliveryVerificationError(
            f"--delivery-verification 不合格（{path}）：" + "；".join(problems)
            + "。一条派发包消息都不打印——半条消息被贴出去比没有更贵"
        )
    return {"path": str(path), "fields": fields}


def validate_options(delivery_verification_file=None, require=True):
    if not delivery_verification_file:
        if require:
            raise DeliveryVerificationError(
                "缺 --delivery-verification <文件>：主持非工单直发派发包必须包含交付核验与等待超时兜底块"
                "（交付落点、核验方式、核验失败处理、超时时间、超时后主动检查、升级动作、长等待或夜间检查）"
            )
        return None
    return load_block(delivery_verification_file)


def render_injection(info):
    fields = info["fields"]
    lines = [DELIVERY_SEPARATOR, f"delivery_verification_path：{info['path']}"]
    lines.append(f"delivery_target：{fields['target']}")
    lines.append(f"verification_method：{fields['method']}")
    lines.append(f"verification_failure_handling：{fields['failure']}")
    lines.append(f"wait_timeout：{fields['timeout']}")
    lines.append(f"timeout_check：{fields['timeout_check']}")
    lines.append(f"escalation：{fields['escalation']}")
    lines.append(f"long_wait_or_night_check：{fields['long_check']}")
    declared_local = resolve_declared_local_target(
        fields.get("method") or "", fields["target"], fields.get("failure") or "")
    remote_manual = (not declared_local) and is_remote_manual_verification(
        fields.get("method") or "", fields["target"], fields.get("failure") or "")
    if remote_manual:
        lines.append(
            "交付核验命令提示：远端/人工核验——本机不自动核验远端路径；收到远端回执后运行 "
            "python {{WORKSPACE}}/tools/record_dispatch_receipt.py --pack-dir \"<派发包目录>\" "
            "--receipt-at \"<回执时间 ISO>\" --note \"<回执要点>\" 登记 receipt.json（不改 dispatch.json）"
        )
    else:
        dir_spec = None if declared_local else resolve_declared_local_dir_targets(
            fields.get("method") or "", fields["target"], fields.get("failure") or "")
        target = declared_local or extract_absolute_target(fields["target"])
        if dir_spec and dir_spec.get("files"):
            hints = [
                f'python {WORKSPACE_HINT}/tools/verify_delivery.py --path "{item["path"]}"'
                for item in dir_spec["files"]
            ]
            lines.append("交付核验命令提示：" + "；".join(hints))
        elif dir_spec:
            lines.append(
                "交付核验命令提示：母机收件目录需逐一核对目录内预期文件"
                "（自定文件名在回执登记文件名后按该文件核验），目录存在不算通过"
            )
        elif target:
            if not declared_local and target.lower().startswith(("http://", "https://")):
                hint = f'python {WORKSPACE_HINT}/tools/verify_delivery.py --url "{target}"'
            else:
                hint = f'python {WORKSPACE_HINT}/tools/verify_delivery.py --path "{target}"'
            lines.append(f"交付核验命令提示：{hint}")
    lines.append(
        "交付核验要求：接收方按交付落点当场核验通过才算交付并放行下游；口头「已完成 / 已上传」或未送达回执不算交付；"
        "核验失败按失败处理回报并重试 / 重传。等待超时后按超时后主动检查与升级动作执行，不得无期限等待或静默过夜；"
        "夜间 / 长等待按长等待或夜间检查安排定时检查。"
    )
    return lines


def add_arguments(parser):
    parser.add_argument(
        "--delivery-verification", default=None,
        help="交付核验与等待超时兜底块文件（交付落点 / 核验方式 / 核验失败处理 / 超时时间 / 超时后主动检查 / 升级动作 / 长等待或夜间检查）",
    )
    return parser


def from_args(args, require=True):
    return validate_options(getattr(args, "delivery_verification", None), require=require)

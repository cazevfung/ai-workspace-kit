#!/usr/bin/env python3
"""补帧成品四道硬闸门：timeline / stutter / static_edge / contract。

用法
----
    python scripts/verify_gates.py --src 原片.mp4 --out 成品.mp4 --fps 60 \
        [--json 闸门结果.json] [--rife rife-ncnn-vulkan(.exe)]

四道闸门（任何一道不通过或依赖缺失都以非零退出）：
  timeline    源片第 t 秒帧与成品同时间帧的偏移 ≤ --max-offset 输出帧（默认 1）
              且内容匹配；抽样切点 ±2 帧、开场淡入、片尾与随机点。
  stutter     运动中卡住帧对比例（前后都在动、中间两帧几乎不变）：
              输出比例 ≤ 源片比例 × --stutter-factor（默认 1.0）。
  static_edge 字幕/UI 等高对比静态区域锐度不低于源片 --min-sharpness（默认 0.9），
              并做边缘锯齿/过度锐化检查。
  contract    视频流时长对视频流时长、音频时长对音频时长、音频包 MD5、
              目标帧率与码率/体积合同（--max-bitrate-ratio / --max-size-ratio）。

缺 numpy、Pillow、ffmpeg、ffprobe 或 RIFE 时直接非零退出并写明缺什么，
不静默跳过、不把未验记为通过。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys

try:
    import numpy as np
    _NUMPY_ERR = ""
except Exception as exc:  # pragma: no cover
    np = None
    _NUMPY_ERR = str(exc)

try:
    from PIL import Image  # noqa: F401
    _PIL_ERR = ""
except Exception as exc:  # pragma: no cover
    _PIL_ERR = str(exc)

HERE = os.path.dirname(os.path.abspath(__file__))


def resolve_rife() -> str:
    rel = os.path.join("rife", "rife-ncnn-vulkan-20221029-windows", "rife-ncnn-vulkan.exe")
    root = os.path.dirname(os.path.dirname(HERE))
    candidates = [
        os.path.join(HERE, rel),
        os.path.join(root, "tools", rel),
        os.path.join(os.getcwd(), "tools", rel),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return candidates[0]


def missing_dependencies(rife_arg: str = "") -> list[str]:
    missing = []
    if np is None:
        missing.append(f"numpy（{_NUMPY_ERR or 'import 失败'}）")
    if _PIL_ERR:
        missing.append(f"Pillow（{_PIL_ERR}）")
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            missing.append(tool)
    rife = rife_arg or resolve_rife()
    if not rife or not os.path.isfile(rife):
        missing.append(f"RIFE（{rife or '未配置 --rife'}）")
    return missing


def run_cmd(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def probe_media(path: str) -> dict:
    r = run_cmd(["ffprobe", "-v", "error", "-of", "json",
                 "-show_entries",
                 "stream=index,codec_type,codec_name,width,height,r_frame_rate,"
                 "avg_frame_rate,nb_frames,duration,bit_rate,channels,sample_rate",
                 "-show_entries", "format=duration,size,bit_rate", path])
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe 失败：{r.stderr.strip()}")
    data = json.loads(r.stdout or "{}")
    streams = data.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = data.get("format") or {}

    def fps_of(s):
        if not s:
            return 0.0
        text = s.get("avg_frame_rate") or s.get("r_frame_rate") or "0/1"
        if "/" in text:
            num, den = text.split("/", 1)
            try:
                return float(num) / float(den) if float(den) else 0.0
            except ValueError:
                return 0.0
        try:
            return float(text)
        except ValueError:
            return 0.0

    vdur = float(v.get("duration") or 0.0) if v else 0.0
    if v and vdur <= 0:
        fps = fps_of(v)
        nb = int(v.get("nb_frames") or 0)
        if fps and nb:
            vdur = nb / fps
    if v is None:
        vdur = 0.0
    adur = float(a.get("duration") or 0.0) if a else 0.0
    size = int(fmt.get("size") or (os.path.getsize(path) if os.path.exists(path) else 0))
    return {
        "path": os.path.abspath(path),
        "video": v or {},
        "audio": a or {},
        "has_video": v is not None,
        "has_audio": a is not None,
        "video_duration": vdur,
        "audio_duration": adur,
        "format_duration": float(fmt.get("duration") or 0.0),
        "fps": fps_of(v),
        "nb_frames": int(v.get("nb_frames") or 0) if v else 0,
        "width": int(v.get("width") or 0) if v else 0,
        "height": int(v.get("height") or 0) if v else 0,
        "width_height": f"{v.get('width')}x{v.get('height')}" if v else "",
        "size_bytes": size,
        "bitrate_bps": float((v or {}).get("bit_rate") or
                             ((size * 8.0 / vdur) if vdur > 0 else 0.0)),
    }


def audio_packet_md5(path: str, has_audio: bool) -> str:
    if not has_audio:
        return "none"
    r = run_cmd(["ffmpeg", "-v", "error", "-i", path, "-map", "0:a:0",
                 "-c", "copy", "-f", "hash", "-hash", "md5", "-"])
    if r.returncode != 0:
        raise RuntimeError(f"音频包 MD5 计算失败：{r.stderr.strip()}")
    text = (r.stdout or "").strip()
    return text.split("MD5=")[-1].strip() if "MD5=" in text else text


def decode_gray(path: str, width: int, height: int):
    """整段解成低分辨率灰度帧序列（uint8，n×H×W）。"""
    if np is None:
        raise RuntimeError("numpy 未安装")
    cmd = ["ffmpeg", "-v", "error", "-i", path, "-an", "-sn",
           "-vf", f"scale={width}:{height}:flags=area,format=gray",
           "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    raw = p.stdout.read()
    err = p.stderr.read().decode("utf-8", "replace").strip()
    p.wait()
    if p.returncode != 0:
        raise RuntimeError(f"ffmpeg 解码失败：{err}")
    n = len(raw) // (width * height)
    if n <= 0:
        raise RuntimeError(f"{path} 解不出视频帧")
    return np.frombuffer(raw[:n * width * height], dtype=np.uint8).reshape(n, height, width)


def _mae(a, b) -> float:
    return float(np.abs(a.astype(np.float32) - b.astype(np.float32)).mean())


def _frame_diffs(seq) -> "np.ndarray":
    if len(seq) < 2:
        return np.zeros(0, dtype=np.float64)
    return np.abs(seq[1:].astype(np.float32) -
                  seq[:-1].astype(np.float32)).mean(axis=(1, 2))


def timeline_gate(src_arr, out_arr, src_fps: float, out_fps: float,
                  max_offset: int = 1, mae_max: float = 9.0,
                  window: int = 6) -> dict:
    ns = len(src_arr)
    no = len(out_arr)
    sd = _frame_diffs(src_arr)
    hold = 0.5
    # 硬切：相邻帧差明显高于中位数，间隔至少 6 帧
    cuts = []
    if len(sd):
        med = float(np.median(sd))
        thr = max(10.0, med * 3.0)
        last = -999
        for i, v in enumerate(sd):
            if v >= thr and (i + 1) - last >= 6:
                cuts.append(i + 1)
                last = i + 1
    cand = []
    for c in cuts[:12]:
        cand.extend([c - 2, c - 1, c, c + 1, c + 2])
    for t in (0.2, 0.5, 1.0):
        cand.append(int(round(t * src_fps)))
    cand.extend([ns - 2, ns - 1, 0])
    step = max(1, ns // 12)
    cand.extend(range(0, ns, step))
    rng = np.random.default_rng(42)
    cand.extend(int(x) for x in rng.integers(0, max(1, ns), size=6))

    def unique_frame(i: int) -> int | None:
        if i < 0 or i >= ns:
            return None
        # 源片重复帧（拍二停顿）没有独立内容；取最近的有独立内容的源帧
        if i == 0 or sd[min(i - 1, len(sd) - 1)] > hold if len(sd) else True:
            return i
        for k in range(1, 4):
            for j in (i - k, i + k):
                if 0 <= j < ns and (j == 0 or (len(sd) and sd[j - 1] > hold)):
                    return j
        return None

    samples = []
    used = set()
    for i in sorted(set(cand)):
        if i in used:
            continue
        ui = unique_frame(i)
        if ui is None or ui in used:
            continue
        used.add(ui)
        t = ui / src_fps
        j0 = int(round(t * out_fps))
        lo = max(0, j0 - window)
        hi = min(no, j0 + window + 1)
        if hi <= lo:
            samples.append({"src_frame": ui, "time_s": round(t, 4),
                            "expected_out_frame": j0, "best_out_frame": None,
                            "offset": None, "mae": None, "pass": False,
                            "why": "输出没有可比较的帧"})
            continue
        best_j, best_mae = None, 1e9
        maes = []
        for j in range(lo, hi):
            m = _mae(src_arr[ui], out_arr[j])
            maes.append((j, m))
            if m < best_mae:
                best_mae, best_j = m, j
        exp_mae = _mae(src_arr[ui], out_arr[j0]) if 0 <= j0 < no else None
        # 同样通过内容阈值时优先取离预期时间最近的那一帧（避免噪声/静态帧的
        # MAE 平台让「最优」随机跳到远处，仍用最大偏移判真实错位）
        if best_mae <= mae_max:
            near = [j for j, m in maes if m <= min(mae_max, best_mae + 0.75)]
            best_j = min(near, key=lambda j: (abs(j - j0), j)) if near else best_j
        offset = best_j - j0
        ok = abs(offset) <= max_offset and best_mae <= mae_max
        samples.append({
            "src_frame": ui, "time_s": round(t, 4),
            "expected_out_frame": j0, "best_out_frame": best_j,
            "offset": int(offset), "mae": round(best_mae, 3),
            "expected_mae": round(exp_mae, 3) if exp_mae is not None else None,
            "pass": bool(ok),
            "why": "" if ok else (
                f"偏移 {offset} 帧超过容差 {max_offset}" if abs(offset) > max_offset
                else f"内容 MAE {best_mae:.2f} > {mae_max}"),
        })
    if not samples:
        return {"pass": False, "reason": "没有可抽样的源帧",
                "max_abs_offset": None, "samples": [], "cuts": cuts}
    max_abs = max(abs(s["offset"]) for s in samples if s["offset"] is not None)
    max_mae = max(s["mae"] for s in samples if s["mae"] is not None)
    passed = all(s["pass"] for s in samples)
    return {
        "pass": bool(passed),
        "max_abs_offset": int(max_abs),
        "max_mae": round(max_mae, 3),
        "max_offset_allowed": int(max_offset),
        "mae_max": mae_max,
        "sample_count": len(samples),
        "cuts": cuts,
        "samples": samples,
        "reason": "" if passed else "; ".join(
            f"src_frame {s['src_frame']}: {s['why']}" for s in samples if not s["pass"])[:500],
    }


def _stuck_ratio(seq, hold_thresh: float = 0.5,
                 motion_thresh: float = 1.0) -> tuple[float, int, int]:
    d = _frame_diffs(seq)
    if len(d) < 3:
        return 0.0, 0, len(d)
    count = 0
    for i in range(1, len(d) - 1):
        if (d[i] < hold_thresh and d[i - 1] > motion_thresh
                and d[i + 1] > motion_thresh):
            count += 1
    return round(count / max(1, len(d)), 5), count, len(d)


def stutter_gate(src_arr, out_arr, src_fps: float, out_fps: float,
                 factor: float = 1.0) -> dict:
    # 统一在源帧率时间轴上量：输出按源帧显示区间的中点取帧，避免把噪声/静止直出的
    # 合法重复帧当成卡顿，也避免高帧率分母把比例摊薄。
    ns = len(src_arr)
    ratio_src, count_src, total_src = _stuck_ratio(src_arr)
    idx = [min(len(out_arr) - 1,
               max(0, int((i + 0.5) * out_fps / src_fps)))
           for i in range(ns)]
    sampled = out_arr[idx]
    ratio_out, count_out, total_out = _stuck_ratio(sampled)
    limit = ratio_src * factor
    passed = ratio_out <= limit + 0.002 and ratio_out <= ratio_src + 0.002
    return {
        "pass": bool(passed),
        "out_ratio": round(ratio_out, 5),
        "src_ratio": round(ratio_src, 5),
        "out_count": int(count_out),
        "src_count": int(count_src),
        "frames": int(total_out),
        "factor": factor,
        "out_le_half_src": bool(ratio_out <= ratio_src * 0.5 + 1e-9),
        "reason": "" if passed else
        f"运动中卡住帧对比例 {ratio_out:.4f} > 源片 {ratio_src:.4f} × {factor}",
    }


def _sharpness(img) -> float:
    x = img.astype(np.float32)
    if x.shape[0] < 3 or x.shape[1] < 3:
        return 0.0
    lap = np.abs(4 * x[1:-1, 1:-1] - x[:-2, 1:-1] - x[2:, 1:-1]
                 - x[1:-1, :-2] - x[1:-1, 2:])
    return float(lap.mean())


def static_edge_gate(src_hi, out_hi, src_fps: float, out_fps: float,
                     min_sharpness: float = 0.9,
                     max_alias_ratio: float = 2.0) -> dict:
    ns = len(src_hi)
    no = len(out_hi)
    sd = _frame_diffs(src_hi)
    hold = 0.5
    frames = []
    used = set()
    candidate = list(range(0, ns, max(1, ns // 8)))
    for i in candidate:
        if i in used:
            continue
        ui = i
        if len(sd) and i > 0 and sd[min(i - 1, len(sd) - 1)] <= hold:
            continue
        used.add(ui)
        j = min(no - 1, max(0, int(round(ui / src_fps * out_fps))))
        frames.append((ui, j))
    if not frames:
        frames = [(0, 0), (ns // 2, min(no - 1, no // 2)), (ns - 1, no - 1)]

    # 源片高对比静态区域：多数时间不变且空间细节明显
    xf = src_hi.astype(np.float32)
    if ns >= 4:
        temporal_range = xf.max(axis=0) - xf.min(axis=0)
        mid = xf[ns // 2]
        lap_map = np.abs(4 * mid[1:-1, 1:-1] - mid[:-2, 1:-1] - mid[2:, 1:-1]
                         - mid[1:-1, :-2] - mid[1:-1, 2:])
        static_region = (temporal_range[1:-1, 1:-1] < 8.0) & (lap_map > 12.0)
        has_static = bool(static_region.mean() >= 0.002)
    else:
        static_region = None
        has_static = False

    rows = []
    src_sum = out_sum = 0.0
    for (i, j) in frames:
        if static_region is not None and has_static:
            s_val = float(np.abs(
                4 * xf[i, 1:-1, 1:-1] - xf[i, :-2, 1:-1] - xf[i, 2:, 1:-1]
                - xf[i, 1:-1, :-2] - xf[i, 1:-1, 2:])[static_region].mean())
            of = out_hi[j].astype(np.float32)
            o_val = float(np.abs(
                4 * of[1:-1, 1:-1] - of[:-2, 1:-1] - of[2:, 1:-1]
                - of[1:-1, :-2] - of[1:-1, 2:])[static_region].mean())
        else:
            s_val = _sharpness(src_hi[i])
            o_val = _sharpness(out_hi[j])
        if s_val <= 1e-3:
            # 全黑/全平场（淡入首帧等）没有可比的细节：两边都平就记 1.0，
            # 只有成品凭空多出高频时才记为异常
            ratio = 1.0 if o_val <= 1e-3 else max_alias_ratio + 1.0
        else:
            ratio = o_val / s_val
        src_sum += s_val
        out_sum += o_val
        rows.append({"src_frame": int(i), "out_frame": int(j),
                     "src_sharpness": round(s_val, 3),
                     "out_sharpness": round(o_val, 3),
                     "ratio": round(ratio, 4)})
    overall = out_sum / src_sum if src_sum > 1e-6 else 0.0
    ratios = [r["ratio"] for r in rows]
    max_ratio = max(ratios) if ratios else 0.0
    min_ratio = min(ratios) if ratios else 0.0
    passed = (overall >= min_sharpness and max_ratio <= max_alias_ratio
              and min_ratio >= min_sharpness * 0.8)
    return {
        "pass": bool(passed),
        "sharpness_ratio": round(overall, 4),
        "min_ratio": round(min_ratio, 4),
        "max_ratio": round(max_ratio, 4),
        "min_sharpness": min_sharpness,
        "max_alias_ratio": max_alias_ratio,
        "has_static_region": has_static,
        "samples": rows,
        "reason": "" if passed else (
            f"锐度比 {overall:.3f} < {min_sharpness}" if overall < min_sharpness
            else (f"最低锐度比 {min_ratio:.3f} 过低" if min_ratio < min_sharpness * 0.8
                  else f"最大锐度比 {max_ratio:.3f} > {max_alias_ratio}（锯齿/过锐）")),
    }


def contract_gate(src_path: str, out_path: str, target_fps: float,
                  max_size_ratio: float = 1.6,
                  max_bitrate_ratio: float = 2.0,
                  audio_tolerance: float = 0.08) -> dict:
    sp = probe_media(src_path)
    op = probe_media(out_path)
    tol_video = 1.001 / target_fps if target_fps > 0 else 0.02
    vdiff = op["video_duration"] - sp["video_duration"]
    video_pass = (sp["has_video"] and op["has_video"]
                  and abs(vdiff) <= tol_video + 1e-6)
    if sp["has_audio"] != op["has_audio"]:
        audio_pass = False
        audio_md5_src = audio_packet_md5(src_path, sp["has_audio"])
        audio_md5_out = audio_packet_md5(out_path, op["has_audio"])
        adiff = op["audio_duration"] - sp["audio_duration"]
        md5_pass = False
    else:
        audio_md5_src = audio_packet_md5(src_path, sp["has_audio"])
        audio_md5_out = audio_packet_md5(out_path, op["has_audio"])
        adiff = op["audio_duration"] - sp["audio_duration"]
        md5_pass = (audio_md5_src == audio_md5_out)
        audio_pass = md5_pass and abs(adiff) <= audio_tolerance
    fps_pass = abs(op["fps"] - target_fps) <= 0.02
    size_ratio = op["size_bytes"] / sp["size_bytes"] if sp["size_bytes"] else 0.0
    bitrate_ratio = (op["bitrate_bps"] / sp["bitrate_bps"]
                     if sp["bitrate_bps"] > 0 else 0.0)
    size_pass = size_ratio <= max_size_ratio
    bitrate_pass = bitrate_ratio <= max_bitrate_ratio
    resolution_pass = (op["width_height"] == sp["width_height"])
    passed = all([video_pass, audio_pass, fps_pass, size_pass,
                  bitrate_pass, resolution_pass])
    return {
        "pass": bool(passed),
        "video_duration": {
            "pass": bool(video_pass),
            "src": round(sp["video_duration"], 6),
            "out": round(op["video_duration"], 6),
            "diff_s": round(vdiff, 6),
            "tolerance_s": round(tol_video, 6),
        },
        "audio_duration": {
            "pass": bool(audio_pass),
            "md5_pass": bool(md5_pass),
            "src": round(sp["audio_duration"], 6),
            "out": round(op["audio_duration"], 6),
            "diff_s": round(adiff, 6),
            "tolerance_s": audio_tolerance,
            "has_audio": {"src": sp["has_audio"], "out": op["has_audio"]},
            "md5_src": audio_md5_src,
            "md5_out": audio_md5_out,
        },
        "fps": {"pass": bool(fps_pass), "target": target_fps,
                "out": round(op["fps"], 4),
                "out_frames": op["nb_frames"], "src_frames": sp["nb_frames"]},
        "bitrate": {"pass": bool(bitrate_pass),
                    "src_bps": round(sp["bitrate_bps"], 1),
                    "out_bps": round(op["bitrate_bps"], 1),
                    "ratio": round(bitrate_ratio, 4),
                    "max_ratio": max_bitrate_ratio},
        "size": {"pass": bool(size_pass),
                 "src_bytes": sp["size_bytes"],
                 "out_bytes": op["size_bytes"],
                 "ratio": round(size_ratio, 4),
                 "max_ratio": max_size_ratio},
        "resolution": {"pass": bool(resolution_pass),
                       "src": sp["width_height"], "out": op["width_height"]},
        "reason": "" if passed else "; ".join(
            name for name, ok in [
                ("视频时长", video_pass), ("音频时长/包MD5", audio_pass),
                ("目标帧率", fps_pass), ("体积合同", size_pass),
                ("码率合同", bitrate_pass), ("分辨率", resolution_pass)] if not ok),
    }


def run_gates(args, src_arr=None, out_arr=None) -> dict:
    sp = probe_media(args.src)
    src_arr = src_arr if src_arr is not None else decode_gray(args.src, 128, 72)
    out_arr = out_arr if out_arr is not None else decode_gray(args.out, 128, 72)
    out_fps = sp["fps"]
    op = probe_media(args.out)
    if op["fps"] > 0:
        out_fps = op["fps"]
    if args.fps > 0:
        target_fps = args.fps
    else:
        target_fps = out_fps
    timeline = timeline_gate(src_arr, out_arr, sp["fps"], out_fps,
                             max_offset=args.max_offset, mae_max=args.mae_max)
    stutter = stutter_gate(src_arr, out_arr, sp["fps"], out_fps,
                           factor=args.stutter_factor)
    src_hi = decode_gray(args.src, 240, 135)
    out_hi = decode_gray(args.out, 240, 135)
    static_edge = static_edge_gate(src_hi, out_hi, sp["fps"], out_fps,
                                   min_sharpness=args.min_sharpness,
                                   max_alias_ratio=args.max_alias_ratio)
    contract = contract_gate(args.src, args.out, target_fps,
                             max_size_ratio=args.max_size_ratio,
                             max_bitrate_ratio=args.max_bitrate_ratio,
                             audio_tolerance=args.audio_tolerance)
    passed = all(g["pass"] for g in (timeline, stutter, static_edge, contract))
    return {
        "pass": bool(passed),
        "src": os.path.abspath(args.src),
        "out": os.path.abspath(args.out),
        "target_fps": target_fps,
        "source_fps": sp["fps"],
        "gates": {
            "timeline": timeline,
            "stutter": stutter,
            "static_edge": static_edge,
            "contract": contract,
        },
        "reason": "" if passed else "; ".join(
            name for name, g in (("timeline", timeline), ("stutter", stutter),
                                 ("static_edge", static_edge),
                                 ("contract", contract)) if not g["pass"]),
    }


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(
        description="补帧成品四道硬闸门：timeline（时间轴对位）/ stutter（运动中卡住帧对）"
                    "/ static_edge（静态层与边缘锐度）/ contract（时长/音轨/码率合同）")
    ap.add_argument("--src", required=True, help="原片")
    ap.add_argument("--out", required=True, help="成品")
    ap.add_argument("--fps", type=float, default=0.0,
                    help="目标帧率（默认 0 = 读成品帧率；合同按它检查帧率与一帧容差）")
    ap.add_argument("--json", default="", help="把四道闸门结果写成 JSON")
    ap.add_argument("--rife", default="", help="RIFE 可执行文件路径（缺省自动查找）")
    ap.add_argument("--max-offset", type=int, default=1,
                    help="timeline 允许的最大输出帧偏移（默认 1）")
    ap.add_argument("--mae-max", type=float, default=9.0,
                    help="timeline 内容匹配的最大灰度 MAE（默认 9）")
    ap.add_argument("--stutter-factor", type=float, default=1.0,
                    help="stutter 输出比例允许相对源片比例的倍数（默认 1.0）")
    ap.add_argument("--min-sharpness", type=float, default=0.9,
                    help="static_edge 输出锐度相对源片的下限（默认 0.9）")
    ap.add_argument("--max-alias-ratio", type=float, default=2.0,
                    help="static_edge 边缘锐度相对源片的上限，超过视为锯齿/过锐（默认 2.0）")
    ap.add_argument("--max-size-ratio", type=float, default=1.6,
                    help="contract 成品体积 / 源片体积上限（默认 1.6）")
    ap.add_argument("--max-bitrate-ratio", type=float, default=2.0,
                    help="contract 成品视频码率 / 源片码率上限（默认 2.0）")
    ap.add_argument("--audio-tolerance", type=float, default=0.08,
                    help="contract 音频时长差容差秒（默认 0.08）")
    a = ap.parse_args()

    missing = missing_dependencies(a.rife)
    if missing:
        result = {"pass": False, "missing": missing,
                  "reason": "缺少依赖：" + "、".join(missing)}
        if a.json:
            os.makedirs(os.path.dirname(os.path.abspath(a.json)) or ".", exist_ok=True)
            with open(a.json, "w", encoding="utf-8") as fh:
                json.dump(result, fh, ensure_ascii=False, indent=2)
        print("闸门未执行：" + result["reason"], file=sys.stderr)
        return 2

    try:
        result = run_gates(a)
    except Exception as exc:
        result = {"pass": False, "reason": f"闸门执行失败：{exc}"}
        if a.json:
            os.makedirs(os.path.dirname(os.path.abspath(a.json)) or ".", exist_ok=True)
            with open(a.json, "w", encoding="utf-8") as fh:
                json.dump(result, fh, ensure_ascii=False, indent=2)
        print(f"闸门失败：{exc}", file=sys.stderr)
        return 3
    if a.json:
        os.makedirs(os.path.dirname(os.path.abspath(a.json)) or ".", exist_ok=True)
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
    for name, g in result["gates"].items():
        print(f"[{name}] {'PASS' if g['pass'] else 'FAIL'}"
              + (f"  {g.get('reason')}" if g.get("reason") else ""))
    print(f"总判定：{'PASS' if result['pass'] else 'FAIL'}"
          + (f"（{result['reason']}）" if result.get("reason") else ""))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())

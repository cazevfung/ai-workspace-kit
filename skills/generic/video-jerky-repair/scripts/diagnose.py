#!/usr/bin/env python3
"""视频卡顿/掉帧诊断：给定一个视频文件，输出 JSON。

只读，不改素材。三个必需键：
  dup_ratio       重复帧比例（与前一帧几乎逐像素相同的帧占全部帧的比例）
  vfr             是否可变帧率（true / false）
  recommendation  建议路线，取值见下

recommendation 的取值与含义：
  cfr-normalize   时间戳不均匀（VFR）：先归一成恒定帧率，别急着补帧
  dedup-fill      有大量重复帧（掉帧/一拍二/编码器补帧）：按位置原地插帧补位
  interpolate     重复帧不多但运动不连贯（帧率偏低）：整体补帧到更高帧率
  none            没检出上述问题：不要修，修了只会引入伪影

判据都写在 JSON 里（dups_short_ratio / motion / fps），可以人工复核。

依赖：ffmpeg、ffprobe 在 PATH。numpy 可选（没有就退化成纯 Python 逐字节比对，慢一些）。
用法：
    python diagnose.py <视频> [--dup-thresh 0.35] [--fps-hint 25] [--pretty]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys

try:  # numpy 只是加速，不是硬依赖
    import numpy as np
except Exception:  # pragma: no cover
    np = None


def need(tool: str) -> str:
    path = shutil.which(tool)
    if not path:
        sys.exit(f"找不到 {tool}，请先安装并在 PATH 里")
    return path


def ffprobe_json(path: str, args: list[str]) -> dict:
    cmd = [need("ffprobe"), "-v", "error", "-of", "json"] + args + [path]
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if out.returncode != 0:
        sys.exit(f"ffprobe 失败：{out.stderr.strip()}")
    return json.loads(out.stdout or "{}")


def probe_stream(path: str) -> dict:
    data = ffprobe_json(path, [
        "-show_entries",
        "stream=index,codec_type,codec_name,width,height,r_frame_rate,"
        "avg_frame_rate,time_base,nb_frames,duration",
    ])
    for s in data.get("streams", []):
        if s.get("codec_type") == "video":
            return s
    sys.exit(f"{path} 里没有视频轨")


def frame_times(path: str, limit: int = 5000) -> list[float]:
    """取前 limit 帧的显示时间戳，用来判 VFR。"""
    data = ffprobe_json(path, [
        "-select_streams", "v:0",
        "-show_entries", "frame=best_effort_timestamp_time",
        "-read_intervals", f"%+#{limit}",
    ])
    times = []
    for f in data.get("frames", []):
        t = f.get("best_effort_timestamp_time")
        if t is not None:
            times.append(float(t))
    return times


def is_vfr(times: list[float]) -> tuple[bool, float]:
    """时间戳间隔是否明显不均匀。返回 (是否 VFR, 间隔相对离散度)。"""
    if len(times) < 3:
        return False, 0.0
    deltas = [round(times[i + 1] - times[i], 6) for i in range(len(times) - 1)]
    deltas = [d for d in deltas if d > 0]
    if not deltas:
        return False, 0.0
    mean = sum(deltas) / len(deltas)
    var = sum((d - mean) ** 2 for d in deltas) / len(deltas)
    rel = (var ** 0.5) / mean if mean else 1.0
    # 抖动超过 1% 或出现两种以上明显不同的间隔，就当 VFR
    distinct = {round(d / mean, 3) for d in deltas}
    return (rel > 0.01 or len(distinct) > 1), round(rel, 6)


def frame_diffs(path: str, width: int = 64, height: int = 80, fps: str | None = None):
    """把画面缩成小灰度图逐帧求「与上一帧的平均绝对差」。

    返回 (diffs, frames)。diffs[i] 是第 i+1 帧与第 i 帧的差。
    """
    vf = f"scale={width}:{height}:flags=area,format=gray"
    if fps:
        vf = f"fps={fps}," + vf
    cmd = [need("ffmpeg"), "-v", "error", "-i", path, "-an", "-sn",
           "-vf", vf, "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    n = width * height
    diffs: list[float] = []
    count = 0
    prev = None
    while True:
        buf = p.stdout.read(n)
        if len(buf) < n:
            break
        count += 1
        if np is not None:
            cur = np.frombuffer(buf, dtype=np.uint8).astype(np.int16)
            if prev is not None:
                diffs.append(float(np.abs(cur - prev).mean()))
            prev = cur
        else:  # 纯 Python 兜底
            if prev is not None:
                diffs.append(sum(abs(a - b) for a, b in zip(buf, prev)) / n)
            prev = buf
    p.stdout.close()
    err = p.stderr.read().decode("utf-8", "replace").strip()
    p.wait()
    if p.returncode != 0:
        sys.exit(f"ffmpeg 解码失败：{err}")
    return diffs, count


def run_lengths(flags: list[bool]) -> list[int]:
    out = [0] * len(flags)
    i = 0
    while i < len(flags):
        if flags[i]:
            j = i
            while j < len(flags) and flags[j]:
                j += 1
            for k in range(i, j):
                out[k] = j - i
            i = j
        else:
            i += 1
    return out


def diagnose(path: str, dup_thresh: float, fps_hint: float | None) -> dict:
    if not os.path.exists(path):
        sys.exit(f"文件不存在：{path}")
    st = probe_stream(path)
    times = frame_times(path)
    vfr, jitter = is_vfr(times)

    num, den = (st.get("avg_frame_rate") or "0/1").split("/")
    avg_fps = float(num) / float(den) if float(den) else 0.0
    num, den = (st.get("r_frame_rate") or "0/1").split("/")
    r_fps = float(num) / float(den) if float(den) else 0.0
    fps = round(avg_fps or r_fps or (fps_hint or 25.0), 3)

    diffs, frames = frame_diffs(path)
    flags = [d < dup_thresh for d in diffs]
    rl = run_lengths(flags)
    dup_frames = sum(1 for f in flags if f)
    short_dup = sum(1 for i, f in enumerate(flags) if f and rl[i] <= 4)
    long_dup = sum(1 for i, f in enumerate(flags) if f and rl[i] >= 5)
    total = len(diffs) + 1 if frames == 0 else frames
    dup_ratio = round(dup_frames / total, 4) if total else 0.0
    short_ratio = round(short_dup / dup_frames, 4) if dup_frames else 0.0
    long_ratio = round(long_dup / dup_frames, 4) if dup_frames else 0.0
    motion = round(sum(diffs) / len(diffs), 3) if diffs else 0.0

    # 推荐路线：先看时间轴，再看重复帧，最后才谈补帧
    if vfr:
        rec = "cfr-normalize"
        why = (f"时间戳间隔不均匀（相对抖动 {jitter}），先把帧率归一，"
               f"否则任何补帧都会按错误的间隔插")
    elif dup_ratio >= 0.15:
        rec = "dedup-fill"
        why = (f"重复帧占 {dup_ratio:.1%}（其中短游程 {short_ratio:.0%}）——"
               f"帧内容没变但时间在走，看起来就是卡；按重复帧位置原地插帧补位")
    elif fps <= 24 and motion <= 3.0:
        rec = "interpolate"
        why = (f"重复帧不多（{dup_ratio:.1%}），但帧率只有 {fps} 且画面平均运动量偏低"
               f"（{motion}）——运动不连贯，整体补帧到更高帧率")
    else:
        rec = "none"
        why = (f"没检出明显病因：重复帧 {dup_ratio:.1%}、VFR={vfr}、"
               f"{fps} fps、平均运动量 {motion}")

    return {
        "file": os.path.abspath(path),
        "dup_ratio": dup_ratio,
        "vfr": bool(vfr),
        "recommendation": rec,
        "why": why,
        "details": {
            "dup_thresh": dup_thresh,
            "frames": total,
            "duplicate_frames": dup_frames,
            "dups_short_ratio": short_ratio,
            "dups_long_ratio": long_ratio,
            "motion": motion,
            "fps": fps,
            "r_frame_rate": st.get("r_frame_rate"),
            "avg_frame_rate": st.get("avg_frame_rate"),
            "timing_jitter": jitter,
            "codec": st.get("codec_name"),
            "size": f"{st.get('width')}x{st.get('height')}",
            "duration": st.get("duration"),
            "numpy": np is not None,
        },
    }


# ---------------------------------------------------------------------------
# 逐镜头策略计划（--plan）
# ---------------------------------------------------------------------------

STRATEGIES = ("rife", "decimate_then_rife", "inplace_fill",
              "static_repeat", "noise_repeat")


def load_gray_sequence(path: str, width: int = 160, height: int = 90):
    """把整段视频解成低分辨率灰度帧序列（uint8，n×H×W）。"""
    if np is None:
        sys.exit("--plan 需要 numpy，请先 pip install numpy")
    cmd = [need("ffmpeg"), "-v", "error", "-i", path, "-an", "-sn",
           "-vf", f"scale={width}:{height}:flags=area,format=gray",
           "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    raw = p.stdout.read()
    err = p.stderr.read().decode("utf-8", "replace").strip()
    p.wait()
    if p.returncode != 0:
        sys.exit(f"ffmpeg 解码失败：{err}")
    n = len(raw) // (width * height)
    if n <= 0:
        sys.exit(f"{path} 解不出视频帧")
    return np.frombuffer(raw[:n * width * height], dtype=np.uint8).reshape(n, height, width)


def _runs(flags: list[bool]) -> list[int]:
    return run_lengths(flags)


def _shot_metrics(x, dup_thresh: float = 0.35) -> dict:
    """单镜头特征：全部在低分辨率灰度序列上计算，输出可人工复核的数字。"""
    n = int(x.shape[0])
    if n < 2:
        return {
            "dup_ratio": 1.0 if n == 1 else 0.0,
            "duplicates_short_ratio": 0.0, "duplicates_long_ratio": 0.0,
            "motion": 0.0, "static_pixel_ratio": 1.0,
            "noise_frac": 0.0, "smooth_frac": 0.0, "noise_ac": 0.0,
            "spatial_high_freq": 0.0, "has_high_contrast_static": False,
            "motion_dup_slots": 0, "motion_dup_ratio": 0.0,
            "paired_ratio": 0.0, "strategy": "static_repeat",
        }
    xf = x.astype(np.float32)
    d = np.abs(np.diff(xf, axis=0)).mean(axis=(1, 2))
    flags = [float(v) < dup_thresh for v in d]
    rl = _runs(flags)
    dups = [i for i, f in enumerate(flags) if f]
    total_d = max(1, len(d))
    dup_ratio = len(dups) / total_d
    short = sum(1 for i in dups if rl[i] <= 4)
    long_ = sum(1 for i in dups if rl[i] >= 5)
    short_ratio = short / len(dups) if dups else 0.0
    long_ratio = long_ / len(dups) if dups else 0.0
    motion = float(d.mean()) if len(d) else 0.0

    # 运动中的重复帧（拍二/掉帧）：diff 很小，但局部邻域在运动
    motion_dup_slots = 0
    for i, v in enumerate(d):
        if v >= 0.5:
            continue
        lo, hi = max(0, i - 8), min(len(d), i + 9)
        neigh = np.concatenate([d[lo:i], d[i + 1:hi]])
        local_med = float(np.median(neigh)) if len(neigh) else 0.0
        if local_med >= 1.5:
            motion_dup_slots += 1
    motion_dup_ratio = motion_dup_slots / total_d

    # 成对复制：60 fps 容器里每两张同一帧（0-1、2-3 …）
    pair_a = xf[0::2]
    pair_b = xf[1::2]
    m_pairs = min(len(pair_a), len(pair_b))
    if m_pairs:
        pd = np.abs(pair_b[:m_pairs] - pair_a[:m_pairs]).mean(axis=(1, 2))
        paired_ratio = float((pd < dup_thresh).mean())
    else:
        paired_ratio = 0.0

    # 逐像素时间统计：噪声 vs 平滑运动
    if n >= 4:
        mean = xf.mean(axis=0)
        dev = xf - mean
        var = (dev * dev).mean(axis=0)
        std = np.sqrt(var + 1e-6)
        ac = (dev[:-1] * dev[1:]).mean(axis=0) / (var + 1e-6)
        changing = std > 10.0
        noise_frac = float((changing & (ac < 0.15)).mean())
        smooth_frac = float((changing & (ac > 0.5)).mean())
        noise_ac = float(ac[changing].mean()) if changing.any() else 0.0
        static_mask = np.abs(np.diff(xf, axis=0)) < 1.5
        static_pixel_ratio = float(static_mask.mean())
        # 高对比静态层：多数时间不变、且空间细节明显（字幕/UI/LOGO）
        temporal_range = xf.max(axis=0) - xf.min(axis=0)
        mid = xf[n // 2]
        lap = np.abs(4 * mid[1:-1, 1:-1] - mid[:-2, 1:-1] - mid[2:, 1:-1]
                     - mid[1:-1, :-2] - mid[1:-1, 2:])
        spatial_high_freq = float(lap.mean())
        static_pixels = temporal_range < 8.0
        inner_static = static_pixels[1:-1, 1:-1]
        high_contrast_static = bool(float((inner_static & (lap > 12.0)).mean()) >= 0.002)
    else:
        noise_frac = smooth_frac = noise_ac = 0.0
        static_pixel_ratio = 1.0
        spatial_high_freq = 0.0
        high_contrast_static = False

    if dup_ratio >= 0.85 and motion < 1.0:
        strategy = "static_repeat"
    elif paired_ratio >= 0.85 and dup_ratio >= 0.40:
        strategy = "decimate_then_rife"
    elif (noise_frac >= 0.12 and noise_ac <= 0.30
          and smooth_frac <= 0.20 and spatial_high_freq >= 30.0):
        strategy = "noise_repeat"
    elif motion_dup_slots > 0 and motion >= 1.5:
        strategy = "inplace_fill"
    else:
        strategy = "rife"

    return {
        "dup_ratio": round(dup_ratio, 4),
        "duplicates_short_ratio": round(short_ratio, 4),
        "duplicates_long_ratio": round(long_ratio, 4),
        "motion": round(motion, 3),
        "static_pixel_ratio": round(static_pixel_ratio, 4),
        "noise_frac": round(noise_frac, 4),
        "smooth_frac": round(smooth_frac, 4),
        "noise_ac": round(noise_ac, 4),
        "spatial_high_freq": round(spatial_high_freq, 2),
        "has_high_contrast_static": high_contrast_static,
        "motion_dup_slots": int(motion_dup_slots),
        "motion_dup_ratio": round(motion_dup_ratio, 4),
        "paired_ratio": round(paired_ratio, 4),
        "strategy": strategy,
    }


def _find_shot_cuts(path: str, fps: float, n_frames: int) -> list[int]:
    """硬切起点帧号（scene 阈值 0.2、最小间隔 6 帧）；失败时退化为无切点。"""
    try:
        from rife_cutaware import detect_cuts
        cuts = detect_cuts(path, fps, n_frames, 0.2, 6)
        return [int(c["frame"]) for c in cuts if 0 < int(c["frame"]) < n_frames]
    except Exception:
        return []


def build_plan(path: str, dup_thresh: float = 0.35,
               fps_hint: float | None = None) -> dict:
    """逐镜头策略计划：source 事实 + shots[]（五种策略之一）。"""
    if not os.path.exists(path):
        sys.exit(f"文件不存在：{path}")
    st = probe_stream(path)
    num, den = (st.get("avg_frame_rate") or st.get("r_frame_rate") or "0/1").split("/")
    avg_fps = float(num) / float(den) if float(den or 0) else 0.0
    num, den = (st.get("r_frame_rate") or "0/1").split("/")
    r_fps = float(num) / float(den) if float(den or 0) else 0.0
    fps = round(avg_fps or r_fps or (fps_hint or 25.0), 3)

    seq = load_gray_sequence(path)
    n = int(seq.shape[0])
    cuts = _find_shot_cuts(path, fps, n)
    bounds = [0] + [c for c in cuts if 0 < c < n] + [n]
    bounds = sorted(set(bounds))

    shots = []
    for idx in range(len(bounds) - 1):
        start, end = bounds[idx], bounds[idx + 1] - 1
        if end < start:
            continue
        m = _shot_metrics(seq[start:end + 1], dup_thresh)
        shot = {
            "index": idx,
            "start_frame": int(start),
            "end_frame": int(end),
            "start_time_s": round(start / fps, 4),
            "end_time_s": round((end + 1) / fps, 4),
            "hard_cut_start": bool(idx > 0),
        }
        shot.update(m)
        shots.append(shot)

    whole = _shot_metrics(seq, dup_thresh)
    paired = whole["paired_ratio"]
    content_fps = round(fps / 2.0, 3) if paired >= 0.85 else fps
    return {
        "source": {
            "path": os.path.abspath(path),
            "container_fps": fps,
            "content_fps": content_fps,
            "total_frames": n,
            "paired_ratio": paired,
            "width": st.get("width"),
            "height": st.get("height"),
            "duration_s": round(n / fps, 4),
        },
        "shots": shots,
    }


def main() -> int:
    try:  # Windows 控制台默认不是 UTF-8，中文说明会变乱码
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="视频卡顿/掉帧诊断（只读）")
    ap.add_argument("video")
    ap.add_argument("--dup-thresh", type=float, default=0.35,
                    help="相邻两帧平均绝对差低于该值算重复帧（默认 0.35）")
    ap.add_argument("--fps-hint", type=float, default=None)
    ap.add_argument("--plan", action="store_true",
                    help="输出逐镜头策略计划：source 事实 + shots[]（strategy 取 "
                         "rife / decimate_then_rife / inplace_fill / static_repeat / noise_repeat）")
    ap.add_argument("--pretty", action="store_true")
    a = ap.parse_args()
    result = diagnose(a.video, a.dup_thresh, a.fps_hint)
    if a.plan:
        plan = build_plan(a.video, a.dup_thresh, a.fps_hint)
        result.update(plan)
    print(json.dumps(result, ensure_ascii=False,
                     indent=2 if a.pretty else None))
    return 0


if __name__ == "__main__":
    sys.exit(main())

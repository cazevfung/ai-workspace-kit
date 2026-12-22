#!/usr/bin/env python3
"""整条片子补帧（含内容感知智能保护）：拆分 → 切点检测 → 按镜头分段 → 分块串行补帧 → 静态层/噪声保护 → 拼接编码。

本文件是 rife_full.py 的副本，加了 --smart-protect：
  1. 逐镜头体检：识别随机噪声/逐帧闪烁镜头（如电视雪花），整段不做 RIFE，按原帧时间轴重复原始帧；
  2. 像素级保护：每个输出帧里，把「多帧不变的静态像素」（字幕、UI、LOGO、静态背景）
     和「无时间相关的随机噪声像素」从最近的原始帧原样拷贝，只让其余像素走 RIFE。
与 rife_full.py 一样不删源帧、不改时间轴、音轨直通。

为什么有这个脚本
----------------
`rife_cutaware.py` 已经把「先检测切点、按镜头分段、逐段补帧、按原时间轴拼接」跑通了，
但它一次跑完整条：中间帧全留在 `.tmp`、跑一半断了要整条重来。整条 5 分 36 秒的竖版手记
（8400 帧 25 fps → 60 fps 是 20160 帧）拆出来的 PNG 有几十 GB，期间任何一次中断都要从头再来。

本脚本在它之上加了三件事，别的一律复用它的实现（切点检测、分段与每段目标帧数的算法都在
`rife_cutaware.py`，本脚本只 `import`，不复制一份）：

1. **分块串行**：把整条片按「若干连续镜头」切成 20–30 秒一块，一次只跑一块；每跑完一块就把
   进度与耗时写进状态 JSON，下一块接着跑。断了就再跑同一条命令，已完成的块直接跳过。
2. **不合并调用**：块只是「进度与记账的单位」，RIFE 仍然按**镜头段**逐个调用——跨镜头的相邻对
   从头就喂不进 RIFE，混合帧不会被生成。
3. **跑完收尾**：全部分块完成后拼接编码（画面 + 原片音轨 `-c:a copy` 直通）、对整条成品
   逐切点做混帧自检与逐切点时间偏差表、最后删掉中间帧（`--keep-frames` 可留）。
   磁盘峰值随进度记进状态 JSON。

用法
----
    python scripts/rife_full.py <原片> <成品.mp4> --rife <rife-ncnn-vulkan.exe> \
        [--model rife-v4.6] [--out-fps 60] [--chunk-seconds 25] \
        [--scene-threshold 0.2] [--min-cut-gap 6] [--min-segment 2] \
        [--crf 14] [--preset medium] [--audio copy|none] \
        [--state reports/metrics/full-run.json] [--tmp .tmp/full] \
        [--max-chunks 1] [--plan-only] [--encode-only] [--verify-only] \
        [--force] [--keep-frames]

三档断点：默认一次只跑一块就退出（`--max-chunks 1`），这是「慢慢跑、别烧 GPU」的默认值；
`--max-chunks 0` 表示一口气跑完剩下的所有块。`--plan-only` 只做切点检测与分块（不碰帧），
`--encode-only` 只做拼接编码，`--verify-only` 只做整条成品的逐切点混帧自检。

状态 JSON（`--state`）里有：源片事实、目标帧率与总帧数、切点列表、分段表、每块的源/输出
帧范围与拆帧/补帧/落盘耗时、累计墙钟、磁盘峰值、成品体积，以及最后的混帧自检结论。
每跑完一块重写一次，所以它同时也是一份能续跑的断点文件。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


# 切点检测、分段算法、调用外壳都只有一份实现，就在同目录的 rife_cutaware.py；本脚本不复制。
from rife_cutaware import detect_cuts, plan_segments, probe, run  # noqa: E402


def load_sibling(name: str):
    """按文件路径加载同目录模块，不依赖当前工作目录与 sys.path。

    为什么不直接 `import check_full_cuts`：本脚本会被放在别的目录里、也可能被当成
    `python <路径>/rife_full.py` 从任何 cwd 调用。按 `__file__` 旁边找，是唯一不靠外部
    配置的做法。找不到时返回 None，由调用方明确降级（见 verify()）。
    """
    path = os.path.join(HERE, name + ".py")
    if not os.path.isfile(path):
        return None
    import importlib.util
    spec = importlib.util.spec_from_file_location("_".join(["vjr", name]), path)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

STATE_VERSION = 1


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def human(nbytes: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if nbytes < 1024 or unit == "TB":
            return f"{nbytes:.0f} B" if unit == "B" else f"{nbytes:.2f} {unit}"
        nbytes /= 1024.0
    return f"{nbytes:.2f} TB"


def dir_size(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def load_state(path: str):
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def save_state(path: str, state: dict) -> None:
    """原子写：中途被杀也不会留下半个 JSON。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = path + ".tmp"
    state["ts_updated"] = now_iso()
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def extract_range(src: str, start: int, end: int, src_fps: float, dst_dir: str,
                  decimate: int = 1) -> int:
    """按帧号区间拆帧。

    用 `-ss <秒>` 精确定位而不是 `select='between(n,…)'`：后者每次都要把整条片解码一遍，
    分 14 块就是 14 遍。源片是恒定 25 fps，start/src_fps 落在帧边界上，seek 是逐帧精确的
    （`rife_full.py --selftest` 会用两边的输出逐字节比对来证明这一点）。

    `decimate>1` 用于「60 fps 容器里其实是 30 fps 内容」的源：seek 到 start/fps 之后只取
    每 decimate 帧的第一帧，帧号从输出序列重新从 0 数，所以奇偶不会错位。
    """
    os.makedirs(dst_dir, exist_ok=True)
    n = end - start + 1
    cmd = ["ffmpeg", "-v", "error", "-y",
           "-ss", f"{start / src_fps:.6f}", "-i", src,
           "-frames:v", str(n), "-vsync", "0", "-start_number", "0"]
    if decimate > 1:
        cmd += ["-vf", f"select='not(mod(n\\,{decimate}))'"]
    cmd += [os.path.join(dst_dir, "%06d.png")]
    run(cmd)
    return len(glob.glob(os.path.join(dst_dir, "*.png")))


def segment_motion(src: str, start: int, end: int, src_fps: float,
                   width: int = 64, height: int = 40, decimate: int = 1) -> dict:
    """这一段有多动：缩成小灰度逐帧求差，给出平均差与重复帧比例。

    只解码一次（1440p 的 24 秒约 1–2 s）。判据与 diagnose.py 同一个 0.35 阈值，两者结论
    可以直接对照着看。跳过 RIFE 的判据用 dup_ratio，不用 motion——静止图文页里也可能有
    一个缓慢移动的小图标，平均差不为 0，但绝大多帧仍是同一张。
    """
    n = end - start + 1
    vf = f"scale={width}:{height}:flags=area,format=gray"
    if decimate > 1:
        vf = f"select='not(mod(n\\,{decimate}))'," + vf
    cmd = ["ffmpeg", "-v", "error",
           "-ss", f"{start / src_fps:.6f}", "-i", src,
           "-frames:v", str(n), "-an", "-sn",
           "-vf", vf,
           "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace")[-500:])
    size = width * height
    buf = proc.stdout
    frames = len(buf) // size
    diffs: list[float] = []
    prev = None
    for i in range(frames):
        cur = buf[i * size:(i + 1) * size]
        if prev is not None:
            diffs.append(sum(abs(x - y) for x, y in zip(cur, prev)) / size)
        prev = cur
    if not diffs:
        return {"frames": frames, "motion": 0.0, "dup_ratio": 1.0}
    dup = sum(1 for d in diffs if d < 0.35)
    return {"frames": frames,
            "motion": round(sum(diffs) / len(diffs), 4),
            "dup_ratio": round(dup / len(diffs), 4)}


def encode_segment(state: dict, seg: dict, a, paths: dict) -> None:
    """把一个镜头的输出帧编成一个段文件，然后删掉这些 PNG。

    粒度放在「镜头」而不是「块」：RIFE 本来就是逐镜头调的，编完一段落一段磁盘，
    续跑的最小单位也从一块降到一镜。整片最后用 concat `-c copy` 拼，不再压一次。
    """
    frames_dir = paths["combined"]
    out_fps = state["target"]["fps"]
    seg_dir = paths["segs"]
    os.makedirs(seg_dir, exist_ok=True)
    seg_path = os.path.join(seg_dir, f"seg{seg['index']:03d}.mp4")
    files = [os.path.join(frames_dir, f"{seg['out_start'] + k:08d}.png")
             for k in range(seg["out_frames"])]
    missing = [f for f in files if not os.path.exists(f)]
    if missing:
        sys.exit(f"镜头 {seg['index']} 缺帧 {len(missing)} 张，例如 {os.path.basename(missing[0])}")
    t0 = time.perf_counter()
    run(["ffmpeg", "-v", "error", "-y",
         "-framerate", f"{out_fps:g}",
         "-start_number", str(seg["out_start"]),
         "-i", os.path.join(frames_dir, "%08d.png"),
         "-frames:v", str(seg["out_frames"]),
         "-c:v", "libx264", "-crf", str(a.crf), "-preset", a.preset,
         "-pix_fmt", "yuv420p", "-an",
         "-r", f"{out_fps:g}", "-fps_mode", "cfr",
         seg_path])
    for f in files:
        try:
            os.remove(f)
        except OSError:
            pass
    seg["seg_path"] = seg_path.replace("\\", "/")
    seg["seg_bytes"] = os.path.getsize(seg_path)
    seg["encode_s"] = round(time.perf_counter() - t0, 3)


def concat_segments(state: dict, a, paths: dict) -> None:
    """把各镜头的段文件按顺序无损拼起来，再把原片音轨直通接上。"""
    dst = state["output"]["path"]
    items = [(s["index"], s.get("seg_path"))
             for c in state["chunks"] for s in c["segments"]]
    items.sort()
    if not items or not all(p for _, p in items):
        sys.exit("还有镜头没有编码成段文件，先把块跑完")
    segs = [p for _, p in items]
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    list_path = os.path.join(paths["work"], "concat.txt")
    with open(list_path, "w", encoding="utf-8") as fh:
        for p in segs:
            fh.write("file '" + p.replace("'", "'\\''") + "'\n")
    tmp = os.path.join(paths["work"], "concat_video.mp4")
    t0 = time.perf_counter()
    run(["ffmpeg", "-v", "error", "-y", "-fflags", "+genpts",
         "-f", "concat", "-safe", "0", "-i", list_path,
         "-c", "copy", "-an", tmp])

    src = state["source"]["path"]
    src_streams = probe_streams(src)
    audio = [s for s in (src_streams.get("streams") or [])
             if s.get("codec_type") == "audio"]
    use_audio = a.audio == "copy" and bool(audio)
    if a.audio == "copy" and not audio:
        print("提示：原片没有音轨，成品也不带声音")
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", tmp]
    if use_audio:
        cmd += ["-i", src, "-map", "0:v:0", "-map", "1:a:0", "-c:a", "copy"]
    cmd += ["-c:v", "copy", "-movflags", "+faststart", dst]
    run(cmd)
    try:
        os.remove(tmp)
    except OSError:
        pass
    state["encode_s"] = round(time.perf_counter() - t0, 3)
    state["concat_segments"] = len(segs)


def build_chunks(segments: list[dict], chunk_frames: int) -> list[dict]:
    """把镜头段按「若干连续段凑够约 chunk_frames 帧」聚成块。

    块只是记账单位，块内每个镜头仍然是各自独立的 RIFE 调用，所以同一块里有多少镜头都不影响
    跨切保护；块边界只影响「进度多久落一次盘」。
    """
    chunks: list[dict] = []
    current: list[dict] = []
    for seg in segments:
        used = sum(s["src_frames"] for s in current)
        if current and used + seg["src_frames"] > chunk_frames:
            chunks.append({"segments": current})
            current = [seg]
        else:
            current.append(seg)
    if current:
        chunks.append({"segments": current})

    for i, chunk in enumerate(chunks):
        first, last = chunk["segments"][0], chunk["segments"][-1]
        chunk.update({
            "index": i,
            "src_start": first["src_start"],
            "src_end": last["src_end"],
            "src_frames": sum(s["src_frames"] for s in chunk["segments"]),
            "out_start": first["out_start"],
            "out_frames": sum(s["out_frames"] for s in chunk["segments"]),
            "cuts_in_chunk": sum(1 for s in chunk["segments"] if s["start_cut"] is not None),
            "status": "pending",
            "extract_s": 0.0,
            "rife_s": 0.0,
            "stitch_s": 0.0,
            "wall_s": 0.0,
        })
    return chunks


def make_plan(state: dict, a) -> None:
    """切点检测 + 分段 + 分块，全片做一遍。"""
    src = state["source"]["path"]
    src_fps = state["source"]["fps"]
    n_src = state["source"]["frames"]
    total_out = state["target"]["frames"]
    t0 = time.perf_counter()
    if a.cuts.strip():
        cuts = [{"frame": int(x), "time": round(int(x) / src_fps, 4), "score": None,
                 "source": "manual"}
                for x in a.cuts.split(",") if x.strip()]
        cuts = [c for c in cuts if 1 <= c["frame"] <= n_src - 1]
        print(f"切点（手写）：{[c['frame'] for c in cuts]}")
    else:
        cuts = detect_cuts(src, src_fps, n_src, a.scene_threshold, a.min_cut_gap)
        for c in cuts:
            c["source"] = "auto"
        print(f"切点（自动检测，阈值 {a.scene_threshold}，最小间隔 {a.min_cut_gap} 帧）："
              f"{len(cuts)} 处")
        print("  " + (", ".join(f"帧{c['frame']}({c['time']:.2f}s, {c['score']:.3f})"
                                for c in cuts) or "无"))
    state["cut_detect_s"] = round(time.perf_counter() - t0, 3)

    segments = plan_segments(cuts, n_src, total_out, a.min_segment)
    from rife_full import strategy_for_segment
    decimate = int(state["target"].get("src_decimate", 1) or 1)
    plan = state.get("strategy_plan")
    for s in segments:
        s["strategy"] = strategy_for_segment(plan, s["src_start"], s["src_end"], decimate)
    chunk_frames = max(1, int(round(a.chunk_seconds * src_fps)))
    chunks = build_chunks(segments, chunk_frames)

    outs = sum(s["out_frames"] for s in segments)
    if outs != total_out:
        sys.exit(f"分段后输出帧数不符：期望 {total_out}，分段合计 {outs}")

    state["cuts"] = cuts
    state["cut_count"] = len(cuts)
    state["segments"] = [{
        "index": s["index"], "src_start": s["src_start"], "src_end": s["src_end"],
        "src_frames": s["src_frames"], "out_start": s["out_start"],
        "out_frames": s["out_frames"], "start_cut": s["start_cut"],
        "strategy": s.get("strategy", "rife"),
    } for s in segments]
    state["chunks"] = chunks
    state["target"]["chunk_seconds"] = a.chunk_seconds
    state["target"]["chunk_frames"] = chunk_frames
    state["target"]["chunk_count"] = len(chunks)
    print(f"分段：{len(segments)} 个镜头 → {len(chunks)} 块（每块约 {a.chunk_seconds:g} s）")
    for c in chunks:
        print(f"  块 {c['index']:2d}: 源 {c['src_start']}-{c['src_end']}"
              f"（{c['src_frames']} 帧 = {c['src_frames'] / src_fps:.1f} s）"
              f" → 输出 {c['out_start']}-{c['out_start'] + c['out_frames'] - 1}"
              f"（{c['out_frames']} 帧），含切点 {c['cuts_in_chunk']} 处")



# ---------------------------------------------------------------------------
# 智能保护：内容分析 + 静态图层/噪声像素保护（需要 numpy 与 Pillow，仅在
# --smart-protect 时导入；不开这个开关时本脚本行为与原 rife_full.py 完全一致）
# ---------------------------------------------------------------------------

def _np_pil():
    try:
        import numpy as np  # noqa: F401
        from PIL import Image, ImageFilter  # noqa: F401
        return np, Image, ImageFilter
    except Exception as exc:  # pragma: no cover
        sys.exit(f"--smart-protect 需要 numpy 与 Pillow：{exc}")


def _analysis_metrics(x):
    """x: (n,H,W) float32 灰度低分辨率帧序列 → 体检指标。"""
    np, _Image, _ImageFilter = _np_pil()
    n = x.shape[0]
    if n < 4:
        return dict(mean_diff=0.0, change_frac=0.0, noise_frac=0.0, smooth_frac=0.0,
                    noise_ac=0.0, lap=0.0, static_frac=1.0)
    d = np.abs(np.diff(x, axis=0))
    md = float(d.mean())
    changed = float((d > 10).mean())
    static = float((d < 1.5).mean())
    mean = x.mean(0)
    dev = x - mean
    var = (dev * dev).mean(0)
    std = np.sqrt(var + 1e-6)
    ac = (dev[:-1] * dev[1:]).mean(0) / (var + 1e-6)
    changing = std > 10
    noise = changing & (ac < 0.15)
    smooth = changing & (ac > 0.5)
    mid = x[n // 2]
    lap = float(np.abs(4 * mid[1:-1, 1:-1] - mid[:-2, 1:-1] - mid[2:, 1:-1]
                       - mid[1:-1, :-2] - mid[1:-1, 2:]).mean())
    return dict(
        mean_diff=round(md, 2),
        change_frac=round(changed, 3),
        noise_frac=round(float(noise.mean()), 3),
        smooth_frac=round(float(smooth.mean()), 3),
        change_std_frac=round(float(changing.mean()), 3),
        noise_ac=round(float(ac[changing].mean()) if changing.any() else 0.0, 3),
        lap=round(lap, 2),
        static_frac=round(static, 3),
    )


def analyze_segments(state: dict, a, paths: dict) -> None:
    """流式扫一遍低分辨率源片，给每个镜头打 risk 指标与策略。

    strategy = "repeat"：随机噪声/逐帧闪烁主导的镜头，禁止 RIFE，按原帧重复；
    strategy = "rife"  ：其余镜头用 RIFE；输出帧再按像素做静态/噪声保护。
    """
    np, _Image, _ImageFilter = _np_pil()
    if abs(state["source"]["fps"] - state["target"]["fps"]) < 1e-9:
        return
    src = state["source"]["path"]
    fps = state["source"]["fps"]
    if int(getattr(a, "src_decimate", 1)) != 1:
        sys.exit("--smart-protect 目前只支持 --src-decimate 1")
    W, H = 320, 180
    segs = sorted([seg for c in state["chunks"] for seg in c["segments"]],
                  key=lambda s: s["index"])
    by_index = {s["index"]: s for s in state.get("segments", [])}
    t0 = time.perf_counter()
    print(f"智能体检：流式扫 {state['source']['frames']} 帧（{W}x{H} 灰度）…")
    cmd = ["ffmpeg", "-v", "error", "-i", src, "-an", "-sn",
           "-vf", f"scale={W}:{H}:flags=area,format=gray",
           "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            bufsize=W * H * 8)
    frame_bytes = W * H
    si = 0
    buf = []
    total = 0
    try:
        while si < len(segs):
            b = proc.stdout.read(frame_bytes)
            if len(b) < frame_bytes:
                break
            buf.append(b)
            total += 1
            if total - 1 >= segs[si]["src_end"]:
                seg = segs[si]
                arr = np.frombuffer(b"".join(buf), dtype=np.uint8).reshape(-1, H, W).astype(np.float32)
                m = _analysis_metrics(arr)
                m["strategy"] = "rife"
                if (m["noise_frac"] >= a.repeat_noise_frac
                        and m["smooth_frac"] <= a.repeat_smooth_max
                        and m["lap"] >= a.repeat_lap_min
                        and m["mean_diff"] >= 2.0 and seg["src_frames"] >= 8):
                    m["strategy"] = "repeat"
                seg["analysis"] = m
                seg["strategy"] = m["strategy"]
                if seg["index"] in by_index:
                    by_index[seg["index"]]["analysis"] = m
                    by_index[seg["index"]]["strategy"] = m["strategy"]
                buf = []
                si += 1
    finally:
        try:
            proc.stdout.close()
        except Exception:
            pass
        proc.wait()
    if si != len(segs):
        sys.exit(f"智能体检帧数不符：只覆盖了 {si}/{len(segs)} 个镜头（读到 {total} 帧）")

    # 汇总：哪些镜头是「高风险不能强行补帧」，哪些是高运动/可能更吃插值质量的
    repeats, noisy, fast = [], [], []
    for seg in segs:
        m = seg["analysis"]
        if seg["strategy"] == "repeat":
            repeats.append({"index": seg["index"], "start_t": round(seg["src_start"] / fps, 2),
                            "end_t": round(seg["src_end"] / fps, 2), **m})
        if m["noise_frac"] >= 0.08:
            noisy.append({"index": seg["index"], "start_t": round(seg["src_start"] / fps, 2),
                          **{k: m[k] for k in ("noise_frac", "smooth_frac", "lap", "mean_diff")}})
        if m["change_frac"] >= 0.25 and m["mean_diff"] >= 8.0:
            fast.append({"index": seg["index"], "start_t": round(seg["src_start"] / fps, 2),
                         **{k: m[k] for k in ("mean_diff", "change_frac", "smooth_frac")}})
    state["analysis_summary"] = {
        "seconds": round(time.perf_counter() - t0, 1),
        "segments_total": len(segs),
        "repeat_segments": repeats,
        "noise_candidates": noisy,
        "fast_motion_segments": fast,
        "protection": {
            "static_thresh": a.static_thresh, "static_window": a.static_window,
            "noise_std": a.noise_thresh_std, "noise_ac": a.noise_thresh_ac,
            "noise_window": a.noise_window, "mask_scale": a.mask_scale,
            "dilate": a.protect_dilate,
        },
    }
    print(f"  体检完成 {state['analysis_summary']['seconds']}s："
          f"repeat 镜头 {len(repeats)} 个 {[r['index'] for r in repeats]}；"
          f"含噪声候选 {len(noisy)} 个；高运动镜头 {len(fast)} 个")


def ensure_analysis(state: dict, a, paths: dict) -> None:
    if not a.smart_protect:
        return
    segs = [s for c in state["chunks"] for s in c["segments"]]
    if segs and all("strategy" in s and "analysis" in s for s in segs):
        return
    analyze_segments(state, a, paths)
    if getattr(a, "analysis_out", ""):
        out = os.path.abspath(a.analysis_out)
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(state.get("analysis_summary", {}), fh, ensure_ascii=False, indent=2)
        print(f"  体检报告：{out}")


def fill_motion_duplicates(state: dict, seg: dict, src_dir: str, src_fps: float,
                           a, paths: dict) -> dict:
    """把运动镜头里的「源片重复帧/卡住帧」在原位置换成前后真帧的 RIFE 中间帧。

    不删帧、不改时间轴：只动检测出来的重复帧槽位（同一帧连续出现、且前后邻帧运动很大），
    用相邻两张真帧的 RIFE 精确时间步中间帧替换。严格限制在运动语境：局部运动
    < --fill-motion-min 的静止/定格重复帧一律不动；跨越大位移的「丢帧跳变」区间不强行
    多点重插（实测会 ghost/糊），只修重复帧本身。
    """
    np, Image, _ImageFilter = _np_pil()
    src = state["source"]["path"]
    N = seg["src_frames"]
    if N < 5:
        return {"groups": 0, "slots": 0, "s": 0.0}
    t0 = time.perf_counter()
    W, H = 96, 54
    cmd = ["ffmpeg", "-v", "error",
           "-ss", f"{seg['src_start'] / src_fps:.6f}", "-i", src,
           "-frames:v", str(N), "-an", "-sn",
           "-vf", f"scale={W}:{H}:flags=area,format=gray",
           "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0:
        sys.exit(f"重复帧检测读源失败：{proc.stderr.decode('utf-8', 'replace')[-400:]}")
    buf = proc.stdout
    if len(buf) < N * W * H:
        return {"groups": 0, "slots": 0, "s": 0.0}
    x = np.frombuffer(buf, dtype=np.uint8).reshape(-1, H, W)[:N].astype(np.float32)
    d = np.abs(np.diff(x, axis=0)).mean(axis=(1, 2))  # d[i]: 帧 i -> i+1
    low = d < a.fill_dup_thresh
    groups = []
    i = 0
    while i < len(low):
        if not low[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(low) and low[j + 1]:
            j += 1
        lo, hi = i, j
        right = hi + 2
        if right <= N - 1:
            neigh = np.concatenate([d[max(0, lo - 8):lo], d[hi + 1:min(len(d), hi + 9)]])
            local_med = float(np.median(neigh)) if len(neigh) else 0.0
            n_dup = hi - lo + 1
            if (n_dup <= a.fill_max_run
                    and local_med >= a.fill_motion_min
                    and float(d[lo:hi + 1].max()) < local_med * a.fill_dup_ratio):
                # 只补重复帧本身这一小段（邻帧位移小，RIFE 不会糊）；不要跨越大位移的
                # 丢帧跳变去重插整个区间——实测跨 4 帧大位移的 RIFE 中间帧会明显 ghost/糊。
                groups.append((lo, hi + 2, local_med, n_dup))
        i = j + 1
    if not groups:
        return {"groups": 0, "slots": 0, "s": round(time.perf_counter() - t0, 3)}
    rife_exe = paths["rife"]
    model_dir = paths["model_dir"]
    work = paths["work"]
    slots = 0
    for gi, (left, right, local_med, n_dup_src) in enumerate(groups):
        n_span = right - left - 1
        if n_span <= 0:
            continue
        left_png = os.path.join(src_dir, f"{left:06d}.png")
        right_png = os.path.join(src_dir, f"{right:06d}.png")
        if not (os.path.isfile(left_png) and os.path.isfile(right_png)):
            sys.exit(f"重复帧补位缺源帧：{left_png} / {right_png}")
        pair_dir = os.path.join(work, f"_dupfill_{seg['index']:03d}_{gi:02d}_in")
        out_dir = os.path.join(work, f"_dupfill_{seg['index']:03d}_{gi:02d}_out")
        shutil.rmtree(pair_dir, ignore_errors=True)
        shutil.rmtree(out_dir, ignore_errors=True)
        os.makedirs(pair_dir, exist_ok=True)
        os.makedirs(out_dir, exist_ok=True)
        # 用两图模式 + 精确时间步 -s 生成每个中间位置；目录模式在两图时会重复末帧，
        # 不能用（否则会在右端点前多出一张重复帧，等于把卡顿挪到下一格）。
        made = []
        for k in range(n_span):
            frac = (k + 1) / (n_span + 1)
            tmp_out = os.path.join(out_dir, f"fill_{k:02d}.png")
            run([rife_exe, "-0", left_png, "-1", right_png,
                 "-s", f"{frac:.6f}", "-o", tmp_out, "-m", model_dir])
            if not os.path.isfile(tmp_out):
                sys.exit(f"重复帧补位 RIFE 未生成 {tmp_out}")
            made.append(tmp_out)
        for k in range(n_span):
            dst = os.path.join(src_dir, f"{left + 1 + k:06d}.png")
            shutil.copyfile(made[k], dst)
        shutil.rmtree(pair_dir, ignore_errors=True)
        shutil.rmtree(out_dir, ignore_errors=True)
        slots += n_span
        kind = "重复帧+跳变区间" if n_span > n_dup_src else "运动重复帧"
        print(f"      镜头 {seg['index']:3d}: 修{kind} [{left + 1 + seg['src_start']}"
              f"-{right - 1 + seg['src_start']}]（{n_span} 帧，局部运动 {local_med:.1f}）"
              f" → 原位换成两端真帧 RIFE 均匀中间帧")
    dt = time.perf_counter() - t0
    seg["dup_fill_groups"] = int(seg.get("dup_fill_groups", 0) + len(groups))
    seg["dup_fill_slots"] = int(seg.get("dup_fill_slots", 0) + slots)
    seg["dup_fill_s"] = round(seg.get("dup_fill_s", 0.0) + dt, 3)
    return {"groups": len(groups), "slots": slots, "s": round(dt, 3)}


def _protect_slice(payload: dict) -> dict:
    """处理输出帧的一段（可被多进程并行调用）。"""
    np, Image, ImageFilter = _np_pil()
    H, W = payload["height"], payload["width"]
    src_files = payload["src_files"]
    rife_files = payload["rife_files"]
    combined = payload["combined"]
    out_start = payload["out_start"]
    N = payload["N"]
    M = payload["M"]
    k0 = payload["k0"]
    k1 = payload["k1"]
    p = payload["params"]
    scale = max(1, int(p["mask_scale"]))
    Hm, Wm = (H + scale - 1) // scale, (W + scale - 1) // scale
    w_s = max(1, int(p["static_window"]))
    w_n = max(1, int(p["noise_window"]))
    w = max(w_s, w_n)
    rgb_cache = {}
    gray_cache = {}

    def load_frame(i: int):
        if i in gray_cache:
            return
        im = Image.open(src_files[i]).convert("RGB")
        arr = np.asarray(im, dtype=np.uint8)
        rgb_cache[i] = arr
        g = Image.fromarray(arr).convert("L").resize((Wm, Hm), Image.BILINEAR)
        gray_cache[i] = np.asarray(g, dtype=np.uint8)

    def build_mask(ni: int):
        lo = max(0, ni - w)
        hi = min(N - 1, ni + w)
        for j in range(lo, hi + 1):
            load_frame(j)
        slo = max(0, ni - w_s)
        shi = min(N - 1, ni + w_s)
        gs = np.stack([gray_cache[j] for j in range(slo, shi + 1)]).astype(np.int16)
        static = (gs.max(0) - gs.min(0)) < p["static_thresh"]
        # 像素级噪声回退默认关闭：逐像素时间自相关会把「运动物体的高对比边缘」
        # 误判成随机噪声（边缘像素本来随时间就无相关性），抄原帧后会沿轮廓拼出锯齿，
        # 必须由逐镜头 repeat 处理真正的噪声镜头，而不是在这种像素上做硬回退。
        if p.get("noise_pixels"):
            nlo = max(0, ni - w_n)
            nhi = min(N - 1, ni + w_n)
            x = np.stack([gray_cache[j] for j in range(nlo, nhi + 1)]).astype(np.float32)
            if x.shape[0] >= 4:
                dev = x - x.mean(0)
                var = (dev * dev).mean(0)
                std = np.sqrt(var + 1e-6)
                ac = (dev[:-1] * dev[1:]).mean(0) / (var + 1e-6)
                noise = (std > p["noise_std"]) & (ac < p["noise_ac"])
            else:
                noise = np.zeros_like(static)
        else:
            noise = np.zeros_like(static)
        mask = static | noise
        if p["dilate"] > 0:
            mi = Image.fromarray(mask.astype(np.uint8) * 255)
            mi = mi.filter(ImageFilter.MaxFilter(2 * int(p["dilate"]) + 1))
            mask = np.asarray(mi) > 0
        if scale > 1:
            mi = Image.fromarray(mask.astype(np.uint8) * 255).resize((W, H), Image.NEAREST)
            mask = np.asarray(mi) > 0
        return mask, static, noise

    last_ni = None
    last_mask = None
    static_sum = 0.0
    noise_sum = 0.0
    mask_sum = 0.0
    n_changes = 0
    t0 = time.perf_counter()
    for local, rf in enumerate(rife_files):
        k = k0 + local
        if M <= 1 or N <= 1:
            pos = 0.0
        else:
            pos = k * (N - 1) / (M - 1)
        ni = int(round(pos))
        ni = max(0, min(N - 1, ni))
        if ni != last_ni:
            for j in list(rgb_cache):
                if j < ni - w:
                    rgb_cache.pop(j, None)
                    gray_cache.pop(j, None)
            last_mask, st_m, ns_m = build_mask(ni)
            last_ni = ni
            n_changes += 1
            static_sum += float(st_m.mean())
            noise_sum += float(ns_m.mean())
            mask_sum += float(last_mask.mean())
        src_rgb = rgb_cache[ni]
        out_im = Image.open(rf)
        if out_im.mode != "RGB":
            out_im = out_im.convert("RGB")
        arr = np.array(out_im)
        arr[last_mask] = src_rgb[last_mask]
        dst = os.path.join(combined, f"{out_start + k:08d}.png")
        if os.path.exists(dst):
            os.remove(dst)
        Image.fromarray(arr).save(dst, format="PNG", compress_level=1)
    return {"protect_s": time.perf_counter() - t0, "n_changes": n_changes,
            "static_sum": static_sum, "noise_sum": noise_sum, "mask_sum": mask_sum}


def protect_segment(state: dict, seg: dict, src_files: list, rife_files: list,
                    combined: str, a, paths: dict) -> dict:
    """把 RIFE 输出帧里的静态层与随机噪声像素替换为最近原始帧的像素。

    掩膜完全从原始帧的时间窗口计算（低分辨率 luma，再放大回全分辨率 + 膨胀）：
      static: 窗口内 max-min < static_thresh（字幕/UI/LOGO/静态背景）
      noise : 时间标准差 > noise_std 且 lag-1 自相关 < noise_ac（雪花、闪烁等随机噪声）
    其余像素保留 RIFE 插值结果。只替换像素，不改变帧数/时间轴。
    按输出帧切片并行（--protect-workers，默认 min(8,cpu)）以吃满多核。
    """
    H, W = state["source"]["height"], state["source"]["width"]
    N = seg["src_frames"]
    M = seg["out_frames"]
    out_start = seg["out_start"]
    params = {
        "static_thresh": a.static_thresh, "static_window": a.static_window,
        "noise_std": a.noise_thresh_std, "noise_ac": a.noise_thresh_ac,
        "noise_window": a.noise_window, "mask_scale": a.mask_scale,
        "dilate": a.protect_dilate,
        "noise_pixels": bool(getattr(a, "pixel_noise_protect", False)),
    }
    t0 = time.perf_counter()
    workers = int(getattr(a, "protect_workers", 0) or 0)
    if workers <= 0:
        workers = min(8, os.cpu_count() or 1)
    # 太短的镜头不值得起进程池
    if workers <= 1 or M < 48:
        workers = 1
    results = []
    if workers == 1:
        payload = dict(height=H, width=W, src_files=src_files, rife_files=rife_files[:M],
                       combined=combined, out_start=out_start, N=N, M=M, k0=0, k1=M, params=params)
        results.append(_protect_slice(payload))
    else:
        from concurrent.futures import ProcessPoolExecutor
        n_tasks = min(workers * 2, max(1, M // 24))
        n_tasks = max(n_tasks, 1)
        bounds = [round(i * M / n_tasks) for i in range(n_tasks + 1)]
        payloads = []
        for i in range(n_tasks):
            k0, k1 = bounds[i], bounds[i + 1]
            if k1 <= k0:
                continue
            payloads.append(dict(height=H, width=W, src_files=src_files,
                                 rife_files=rife_files[k0:k1], combined=combined,
                                 out_start=out_start, N=N, M=M, k0=k0, k1=k1, params=params))
        with ProcessPoolExecutor(max_workers=workers) as ex:
            results = list(ex.map(_protect_slice, payloads))
    wall = time.perf_counter() - t0
    n_changes = sum(r["n_changes"] for r in results) or 1
    static_sum = sum(r["static_sum"] for r in results)
    noise_sum = sum(r["noise_sum"] for r in results)
    mask_sum = sum(r["mask_sum"] for r in results)
    seg["protect_s"] = round(seg.get("protect_s", 0.0) + wall, 3)
    seg["protect_masks"] = n_changes
    seg["protect_static_avg"] = round(static_sum / n_changes, 4)
    seg["protect_noise_avg"] = round(noise_sum / n_changes, 4)
    seg["protect_mask_avg"] = round(mask_sum / n_changes, 4)
    seg["protect_workers"] = workers
    return {"protect_s": wall, "static_avg": static_sum / n_changes,
            "noise_avg": noise_sum / n_changes}


def process_chunk(state: dict, chunk: dict, a, paths: dict) -> None:
    """跑一块：逐个镜头段拆帧 → RIFE → 落到全局帧号上。"""
    src = state["source"]["path"]
    src_fps = state["source"]["fps"]
    out_fps = state["target"]["fps"]
    rife_exe = paths["rife"]
    model_dir = paths["model_dir"]
    combined = paths["combined"]
    os.makedirs(combined, exist_ok=True)

    t_chunk = time.perf_counter()
    chunk_dir = os.path.join(paths["work"], f"chunk{chunk['index']:02d}")
    shutil.rmtree(chunk_dir, ignore_errors=True)

    for seg in chunk["segments"]:
        dt_protect = 0.0
        src_dir = os.path.join(chunk_dir, f"seg{seg['index']:03d}", "src")
        out_dir = os.path.join(chunk_dir, f"seg{seg['index']:03d}", "out")
        os.makedirs(out_dir, exist_ok=True)

        # 几乎静止的镜头不用 RIFE：插值不会产生新画面，只会把同一张复制两遍。
        # 判据是段内重复帧比例，与 diagnose.py 同一个 0.35 阈值口径。
        static = False
        if a.skip_static and seg["src_frames"] >= 2:
            t0 = time.perf_counter()
            m = segment_motion(src, seg["src_start"], seg["src_end"], src_fps,
                               decimate=a.src_decimate)
            static = m["dup_ratio"] >= a.static_dup
            seg["motion"] = m["motion"]
            seg["dup_ratio"] = m["dup_ratio"]
            seg["static"] = static
            seg["probe_s"] = round(time.perf_counter() - t0, 3)
            if static:
                print(f"      镜头 {seg['index']:3d}: 静止段（重复帧 {m['dup_ratio']:.0%}），"
                      f"跳过 RIFE，直接复制帧")

        # 高风险噪声/逐帧闪烁镜头（smart 体检判定）：不做任何插值，直接按原时间轴重复原始帧。
        strategy = seg.get("strategy", "rife") if getattr(a, "auto_strategy", True) else "rife"
        repeat = ((a.smart_protect and seg.get("strategy") == "repeat")
                  or strategy in ("static_repeat", "noise_repeat"))
        if repeat:
            seg["static"] = False
            seg["strategy_applied"] = strategy if strategy.endswith("repeat") else "repeat"
            print(f"      镜头 {seg['index']:3d}: 高风险噪声/逐帧闪烁段，不做 RIFE/插值，按原时间轴重复原始帧")

        # 静止段 + 逐镜头编码：不落 PNG，直接从原片重采样出段文件。
        # 拆帧 + 均匀复制 + 编码会把同一批像素在磁盘上写三遍，长片里这一项能吃掉一半时间。
        if (static or repeat) and a.encode_per_chunk:
            t0 = time.perf_counter()
            seg_path = os.path.join(paths["segs"], f"seg{seg['index']:03d}.mp4")
            os.makedirs(paths["segs"], exist_ok=True)
            run(["ffmpeg", "-v", "error", "-y",
                 "-ss", f"{seg['src_start'] / src_fps:.6f}", "-i", src,
                 "-frames:v", str(seg["out_frames"]),
                 "-vf", (f"fps={out_fps:g},"
                         f"tpad=stop_mode=clone:stop_duration=1"),
                 "-c:v", "libx264", "-crf", str(a.crf), "-preset", a.preset,
                 "-pix_fmt", "yuv420p", "-an",
                 "-r", f"{out_fps:g}", "-fps_mode", "cfr",
                 seg_path])
            info = probe(seg_path)
            if info["frames"] != seg["out_frames"]:
                sys.exit(f"静止段 {seg['index']} 帧数不符：期望 {seg['out_frames']}，"
                         f"得到 {info['frames']}")
            seg["seg_path"] = seg_path.replace("\\", "/")
            seg["seg_bytes"] = os.path.getsize(seg_path)
            seg["encode_s"] = round(time.perf_counter() - t0, 3)
            chunk["encode_s"] = round(chunk.get("encode_s", 0.0) + seg["encode_s"], 3)
            chunk["seg_bytes"] = chunk.get("seg_bytes", 0) + seg["seg_bytes"]
            shutil.rmtree(os.path.join(chunk_dir, f"seg{seg['index']:03d}"),
                          ignore_errors=True)
            print(f"    镜头 {seg['index']:3d}: {'噪声段按原帧重复' if repeat else '静止段直出'} "
                  f"{seg['src_start']}-{seg['src_end']}（{seg['src_frames']}）→ "
                  f"{seg['out_frames']} 帧 | 编码 {seg['encode_s']:.1f}s")
            continue

        t0 = time.perf_counter()
        got = extract_range(src, seg["src_start"], seg["src_end"], src_fps, src_dir,
                            decimate=a.src_decimate)
        dt_extract = time.perf_counter() - t0
        if got != seg["src_frames"]:
            sys.exit(f"块 {chunk['index']} 镜头 {seg['index']} 拆帧数不符："
                     f"期望 {seg['src_frames']}，得到 {got}")

        dt_fill = 0.0
        if (a.fill_motion_duplicates or strategy == "inplace_fill") and not (static or repeat):
            t0f = time.perf_counter()
            finfo = fill_motion_duplicates(state, seg, src_dir, src_fps, a, paths)
            dt_fill = time.perf_counter() - t0f
            chunk["dup_fill_s"] = round(chunk.get("dup_fill_s", 0.0) + dt_fill, 3)

        t0 = time.perf_counter()
        if static or repeat:
            # 均匀复制：第 k 张输出帧取第 floor(k * n / m) 张源帧，首尾都对得上。
            frames = sorted(glob.glob(os.path.join(src_dir, "*.png")))
            n = len(frames)
            m_out = seg["out_frames"]
            for k in range(m_out):
                idx = min(n - 1, int(k * n / m_out))
                shutil.copy(frames[idx],
                            os.path.join(combined, f"{seg['out_start'] + k:08d}.png"))
            dt_rife = 0.0
        elif seg["src_frames"] == 1:
            first = os.path.join(src_dir, "000000.png")
            for k in range(seg["out_frames"]):
                shutil.copy(first, os.path.join(out_dir, f"{seg['out_start'] + k:08d}.png"))
            dt_rife = 0.0
        else:
            run([rife_exe, "-i", src_dir, "-o", out_dir,
                 "-n", str(seg["out_frames"]), "-m", model_dir]
                + (["-x"] if a.tta else []))
            dt_rife = time.perf_counter() - t0
            got = sorted(glob.glob(os.path.join(out_dir, "*.png")))
            if len(got) != seg["out_frames"]:
                print(f"  提示：镜头 {seg['index']} RIFE 出了 {len(got)} 张，"
                      f"目标 {seg['out_frames']} 张，按末帧补齐")
                while len(got) < seg["out_frames"]:
                    shutil.copy(got[-1], os.path.join(out_dir, f"pad{len(got):06d}.png"))
                    got = sorted(glob.glob(os.path.join(out_dir, "*.png")))
            dt_protect = 0.0
            if a.smart_protect:
                t0p = time.perf_counter()
                src_files = sorted(glob.glob(os.path.join(src_dir, "*.png")))
                pinfo = protect_segment(state, seg, src_files, got[:seg["out_frames"]],
                                        combined, a, paths)
                dt_protect = time.perf_counter() - t0p
                chunk["protect_s"] = round(chunk.get("protect_s", 0.0) + dt_protect, 3)
                print(f"      镜头 {seg['index']:3d}: 智能保护 static {pinfo['static_avg']:.0%} / "
                      f"noise {pinfo['noise_avg']:.1%}，耗时 {dt_protect:.1f}s")
            else:
                for k, f in enumerate(got[:seg["out_frames"]]):
                    dst = os.path.join(combined, f"{seg['out_start'] + k:08d}.png")
                    if os.path.exists(dst):
                        os.remove(dst)
                    # RIFE 的 out_dir 和 combined 在同一块盘上：硬链接是 O(1)，不用把每张
                    # 1440p PNG 再写一遍（长镜头一块 10 GB，机械盘上这一项能吃掉十分钟）。
                    try:
                        os.link(f, dst)
                    except OSError:
                        shutil.copy(f, dst)

        t0 = time.perf_counter()
        shutil.rmtree(os.path.join(chunk_dir, f"seg{seg['index']:03d}", "src"),
                      ignore_errors=True)
        dt_stitch = time.perf_counter() - t0

        chunk["extract_s"] = round(chunk["extract_s"] + dt_extract, 3)
        chunk["rife_s"] = round(chunk["rife_s"] + dt_rife, 3)
        chunk["stitch_s"] = round(chunk["stitch_s"] + dt_stitch, 3)
        # 镜头级分段落盘：这一段跑完就压成 mp4、删 PNG，续跑粒度也是一镜。
        if a.encode_per_chunk:
            encode_segment(state, seg, a, paths)
            chunk["encode_s"] = round(chunk.get("encode_s", 0.0) + seg["encode_s"], 3)
            chunk["seg_bytes"] = chunk.get("seg_bytes", 0) + seg["seg_bytes"]
        print(f"    镜头 {seg['index']:3d}: 源 {seg['src_start']}-{seg['src_end']}"
              f"（{seg['src_frames']}）→ 输出 {seg['out_start']}-"
              f"{seg['out_start'] + seg['out_frames'] - 1}（{seg['out_frames']}）"
              f" | 拆帧 {dt_extract:.1f}s | RIFE {dt_rife:.1f}s"
              + (f" | 补重复帧 {dt_fill:.1f}s" if dt_fill > 0 else "")
              + (f" | 保护 {dt_protect:.1f}s" if a.smart_protect and not (static or repeat) else "")
              + (f" | 编码 {seg['encode_s']:.1f}s" if a.encode_per_chunk else ""))

    shutil.rmtree(chunk_dir, ignore_errors=True)
    chunk["status"] = "done"
    chunk["wall_s"] = round(time.perf_counter() - t_chunk, 3)
    chunk["finished_at"] = now_iso()

    # 每跑完一块更新一次：累计耗时、已落盘帧数、磁盘峰值
    done = [c for c in state["chunks"] if c["status"] == "done"]
    state["totals"]["chunks_done"] = len(done)
    state["totals"]["chunks_pending"] = len(state["chunks"]) - len(done)
    state["totals"]["extract_s"] = round(sum(c["extract_s"] for c in state["chunks"]), 3)
    state["totals"]["rife_s"] = round(sum(c["rife_s"] for c in state["chunks"]), 3)
    state["totals"]["stitch_s"] = round(sum(c["stitch_s"] for c in state["chunks"]), 3)
    state["totals"]["protect_s"] = round(sum(c.get("protect_s", 0.0) for c in state["chunks"]), 3)
    state["totals"]["dup_fill_s"] = round(sum(c.get("dup_fill_s", 0.0) for c in state["chunks"]), 3)
    state["totals"]["chunks_wall_s"] = round(sum(c["wall_s"] for c in state["chunks"]), 3)
    n_combined = (sum(c.get("out_frames", 0) for c in state["chunks"]
                      if c["status"] == "done")
                  if a.encode_per_chunk
                  else len(glob.glob(os.path.join(combined, "*.png"))))
    state["frames_on_disk"] = n_combined
    if a.encode_per_chunk:
        state["totals"]["encode_s"] = round(
            sum(c.get("encode_s", 0.0) for c in state["chunks"]), 3)
        state["segs_bytes"] = sum(c.get("seg_bytes", 0) for c in state["chunks"])
    tmp_now = dir_size(paths["work"])
    state["disk"]["tmp_now_bytes"] = tmp_now
    state["disk"]["tmp_now_human"] = human(tmp_now)
    if tmp_now > state["disk"]["tmp_peak_bytes"]:
        state["disk"]["tmp_peak_bytes"] = tmp_now
        state["disk"]["tmp_peak_human"] = human(tmp_now)
    print(f"  块 {chunk['index']} 完成：{chunk['wall_s']:.1f} s，已落盘 {n_combined}/{state['target']['frames']} 帧，"
          f".tmp 现有 {human(tmp_now)}（峰值 {state['disk']['tmp_peak_human']}）")


def probe_streams(path: str) -> dict:
    """逐流的时长与帧数：音画对不对得上要看这里，不看容器声明的那一个数。"""
    r = run(["ffprobe", "-v", "error",
             "-show_entries", "stream=index,codec_type,codec_name,duration,nb_frames,width,height,r_frame_rate,avg_frame_rate",
             "-show_entries", "format=duration,size",
             "-of", "json", path])
    return json.loads(r.stdout or "{}")


def encode(state: dict, a, paths: dict) -> None:
    combined = paths["combined"]
    out_fps = state["target"]["fps"]
    total_out = state["target"]["frames"]
    per_chunk = bool(state["target"].get("encode_per_chunk"))
    if per_chunk:
        concat_segments(state, a, paths)
    dst = state["output"]["path"]
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    src = state["source"]["path"]

    if not per_chunk:
        n = len(glob.glob(os.path.join(combined, "*.png")))
        if n != total_out:
            sys.exit(f"拼接帧数不符：期望 {total_out}，磁盘上 {n}；先把块跑完")

    # 音轨：原片有几条就直通几条（-c:a copy 不重编码），一条都没有就明说，不要静默哑掉。
    src_streams = probe_streams(src)
    audio = [s for s in (src_streams.get("streams") or []) if s.get("codec_type") == "audio"]
    use_audio = a.audio == "copy" and bool(audio)
    if a.audio == "copy" and not audio:
        print("提示：原片没有音轨，成品也不带声音")

    if not per_chunk:
        t0 = time.perf_counter()
        cmd = ["ffmpeg", "-v", "error", "-y",
               "-framerate", f"{out_fps:g}", "-i", os.path.join(combined, "%08d.png")]
        if use_audio:
            cmd += ["-i", src, "-map", "0:v:0", "-map", "1:a:0"]
        cmd += ["-vf", f"setpts=N/({out_fps:g}*TB)", "-r", f"{out_fps:g}", "-fps_mode", "cfr",
                "-c:v", "libx264", "-crf", str(a.crf), "-preset", a.preset,
                "-pix_fmt", "yuv420p"]
        if use_audio:
            cmd += ["-c:a", "copy"]
        cmd += [dst]
        run(cmd)
        state["encode_s"] = round(time.perf_counter() - t0, 3)

    # 时长校验：视频流按帧数算、音频流读它自己的 duration，两个都跟原片比
    info = probe(dst)
    streams = probe_streams(dst)
    fmt = streams.get("format") or {}
    v = next((s for s in (streams.get("streams") or []) if s.get("codec_type") == "video"), {})
    audio_out = next((s for s in (streams.get("streams") or []) if s.get("codec_type") == "audio"), {})
    src_dur = state["source"]["duration"]
    frames = int(v.get("nb_frames") or info["frames"] or total_out)
    video_dur = frames / out_fps
    audio_dur = float(audio_out.get("duration") or 0.0)
    fmt_dur = float(fmt.get("duration") or 0.0)
    tolerance_ms = round(1000.0 / out_fps, 2)
    diff_ms = round((video_dur - src_dur) * 1000.0, 3)
    state["output"].update({
        "bytes": os.path.getsize(dst),
        "size_human": human(os.path.getsize(dst)),
        "frames": frames,
        "duration": round(video_dur, 6),
        "fps": out_fps,
        "width": int(v.get("width") or state["source"]["width"]),
        "height": int(v.get("height") or state["source"]["height"]),
        "audio": "copy" if use_audio else "none",
        "audio_codec": audio_out.get("codec_name"),
        "audio_duration": round(audio_dur, 6),
        "format_duration": round(fmt_dur, 6),
        "crf": a.crf,
        "preset": a.preset,
    })
    state["duration_check"] = {
        "source_video_duration": src_dur,
        "out_frames": frames,
        "out_video_duration": round(video_dur, 6),
        "out_audio_duration": round(audio_dur, 6),
        "out_format_duration": round(fmt_dur, 6),
        "diff_ms": diff_ms,
        "tolerance_ms": tolerance_ms,
        "pass": abs(diff_ms) <= tolerance_ms,
        "audio_streams_copied": len(audio) if use_audio else 0,
        "note": f"视频时长 = 帧数 / 目标帧率；容差 = 1 帧@{out_fps:g}fps = {tolerance_ms} ms",
    }
    print(f"成品：{dst}（{state['output']['size_human']}，{frames} 帧，"
          f"视频 {video_dur:.3f} s / 原片 {src_dur:.3f} s，差 {diff_ms:+.1f} ms，"
          f"音轨 {'直通 ' + str(audio_out.get('codec_name')) if use_audio else '无'}，"
          f"音频 {audio_dur:.3f} s，编码 {state['encode_s']:.1f} s）")
    if not state["duration_check"]["pass"]:
        print(f"  警告：视频时长与源片差 {diff_ms:+.1f} ms，超过 1 帧容差 {tolerance_ms} ms")


def timeline_check(state: dict) -> dict:
    """逐切点的累计时间偏差：成品里每个切点的那一帧落在第几秒，与原片那一刀差多少。

    读数来自两处实测：切点帧号来自状态文件，成品侧取混帧自检里「离新镜头首帧最近的那一帧」
    （`nearest_src_b_out`，是量出来的，不是按公式推的），时间戳取成品自己的 pts。
    """
    mix = state.get("mix_check") or {}
    rows = []
    src_fps = state["source"]["fps"]
    out_fps = state["target"]["fps"]
    for cut in mix.get("cuts") or []:
        k = cut.get("cut_frame")
        j = cut.get("nearest_src_b_out")
        if k is None or j is None:
            continue
        ideal = k / src_fps
        actual = j / out_fps
        rows.append({
            "cut_frame": k,
            "source_time_s": round(ideal, 6),
            "out_frame": j,
            "out_time_s": round(actual, 6),
            "dev_ms": round((actual - ideal) * 1000.0, 3),
        })
    if not rows:
        return {"rows": [], "max_abs_dev_ms": 0.0, "within_one_frame": True}
    max_abs = max(abs(r["dev_ms"]) for r in rows)
    frame_ms = 1000.0 / out_fps
    return {
        "rows": rows,
        "frame_ms": round(frame_ms, 3),
        "max_abs_dev_ms": round(max_abs, 3),
        "max_abs_dev_frames": round(max_abs / frame_ms, 3),
        "mean_abs_dev_ms": round(sum(abs(r["dev_ms"]) for r in rows) / len(rows), 3),
        "first_cut": rows[0],
        "last_cut": rows[-1],
        "within_one_frame": max_abs <= frame_ms,
    }


def verify(state: dict, a, paths: dict) -> None:
    """逐切点混帧自检。

    判定实现是同目录的 `check_full_cuts.py`（随包发布，不依赖工程目录）。它缺席时不报
    ImportError 把整条流程炸掉，而是明确降级：写进状态 JSON、在控制台说清「少跑的是哪一项
    自检、结论因此缺什么」，其余收尾（逐切点时间偏差、清中间帧）照常跑。

    为什么不能缺了静默跳过：混帧是这条链路唯一看不见的失效模式——时长、帧数、帧率全对，
    只有硬切处那 1–2 帧是两张画面叠在一起。少跑这一项又不说，交付就变成「看着没报错」。
    """
    try:
        check_full_cuts = load_sibling("check_full_cuts")
    except ImportError as exc:
        # 模块在、但它的依赖（numpy / Pillow）不在：同样明确降级，不让整条流程死在 import
        check_full_cuts = None
        state["mix_check"] = {
            "skipped": True,
            "reason": f"check_full_cuts.py 存在但依赖缺失：{exc}",
            "what_is_missing": "跨切混合帧判定与切点对照图（需要 numpy 与 Pillow）",
            "how_to_fix": "pip install numpy pillow",
        }
        print(f"警告：混帧自检缺依赖（{exc}）。")
        print("      少的一项是跨切混合帧判定；先 pip install numpy pillow，再跑 --verify-only。")
        state["timeline"] = timeline_check(state)
        return
    if check_full_cuts is None:
        missing = os.path.join(HERE, "check_full_cuts.py")
        state["mix_check"] = {
            "skipped": True,
            "reason": "check_full_cuts.py 不在本脚本同目录，逐切点混帧自检未跑",
            "missing_path": missing.replace("\\", "/"),
            "what_is_missing": (
                "跨切混合帧判定（每个硬切 ±5 帧内 dA/D 与 dB/D 是否同时落在 0.2–0.8）与"
                "切点对照图；缺它时本状态只有帧数/时长/帧率，无法证明跨切帧不存在"),
            "how_to_fix": "把发布包里的 scripts/check_full_cuts.py 放回同一目录再跑 --verify-only",
        }
        print("警告：同目录没有 check_full_cuts.py，逐切点混帧自检**没跑**。")
        print("      少的一项是跨切混合帧判定与切点对照图：时长/帧数/帧率已验证，"
              "但「每个硬切处没有两张画面叠在一起」这一条没有证据。")
        print(f"      把它放回 {missing} 后重跑 --verify-only 即可补上。")
        state["timeline"] = timeline_check(state)
        return

    t0 = time.perf_counter()
    result = check_full_cuts.check(state, state["output"]["path"], a.crop_debug_dir)
    state["verify_s"] = round(time.perf_counter() - t0, 3)
    state["mix_check"] = result
    print(f"混帧自检：{result['cut_count']} 处切点逐个检查，"
          f"混合帧 {result['mixed_total']} 张，不可判 {result['undecidable']} 处"
          f"（{'通过' if result['mixed_total'] == 0 and result['undecidable'] == 0 else '见 JSON'}）")
    state["timeline"] = timeline_check(state)
    tl = state["timeline"]
    if tl.get("rows"):
        print(f"逐切点时间偏差：最大 {tl['max_abs_dev_ms']:.1f} ms"
              f"（{tl['max_abs_dev_frames']:.2f} 帧@{state['target']['fps']:g}fps），"
              f"首切点 {tl['first_cut']['dev_ms']:+.1f} ms，"
              f"末切点 {tl['last_cut']['dev_ms']:+.1f} ms")



def selftest(a, paths: dict) -> None:
    """证明 `-ss` 区间拆帧与 `select='between(n,…)'` 逐字节一致（两种都跑，比 md5）。"""
    import hashlib
    src = a.src
    info = probe(src)
    fps = info["fps"]
    total = info["frames"]
    probes = [(0, 24), (total // 2 - 12, total // 2 + 12), (total - 25, total - 1)]
    for start, end in probes:
        if start < 0 or end >= total:
            continue
        d1 = os.path.join(paths["work"], "selftest", "seek")
        d2 = os.path.join(paths["work"], "selftest", "select")
        shutil.rmtree(os.path.join(paths["work"], "selftest"), ignore_errors=True)
        os.makedirs(d1, exist_ok=True)
        os.makedirs(d2, exist_ok=True)
        got = extract_range(src, start, end, fps, d1)
        run(["ffmpeg", "-v", "error", "-y", "-i", src,
             "-vf", f"select='between(n\\,{start}\\,{end})'", "-vsync", "0",
             "-start_number", "0", os.path.join(d2, "%06d.png")])
        got2 = len(glob.glob(os.path.join(d2, "*.png")))

        def md5s(d):
            return [hashlib.md5(open(p, "rb").read()).hexdigest()
                    for p in sorted(glob.glob(os.path.join(d, "*.png")))]

        a_md5, b_md5 = md5s(d1), md5s(d2)
        same = a_md5 == b_md5
        print(f"区间 {start}-{end}：seek 拆出 {got} 帧，select 拆出 {got2} 帧，"
              f"逐字节{'一致' if same else '不一致'}")
        if not same:
            sys.exit("拆帧定位不一致：-ss 不能用于分块，改成 select 方案")
    shutil.rmtree(os.path.join(paths["work"], "selftest"), ignore_errors=True)


def resolve_rife() -> str:
    """默认的 rife-ncnn-vulkan 位置：先看本脚本旁边（发布包布局），再看工程根的 tools/rife。

    rife-ncnn-vulkan 不进发布包（几十 MB 的原生二进制 + 模型），装 skill 的人自己下一次；
    所以这里只负责「本地有就用上」，找不到时把路径原样交给后续报错，让人显式 --rife。
    """
    rel = os.path.join("rife", "rife-ncnn-vulkan-20221029-windows", "rife-ncnn-vulkan.exe")
    candidates = [
        os.path.join(HERE, rel),
        os.path.join(os.path.dirname(os.path.dirname(HERE)), "tools", rel),
        os.path.join(os.getcwd(), "tools", rel),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return candidates[0]


def main() -> int:
    ap = argparse.ArgumentParser(
        description="整条片子补帧：切点检测 → 按镜头分段 → 分块串行 RIFE → 拼接编码 → 整条逐切点混帧自检 → 清中间帧",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("src", nargs="?", help="原片（整条）")
    ap.add_argument("dst", nargs="?", help="成品路径，如 out/full/xxx-60fps.mp4")
    ap.add_argument("--rife", default=resolve_rife(),
                    help="rife-ncnn-vulkan 可执行文件（默认先找本脚本旁边的 rife/，再找 tools/rife/；"
                         "都没有就必须显式传）")
    ap.add_argument("--model", default="rife-v4.6")
    ap.add_argument("--out-fps", type=float, default=60.0, help="目标帧率（默认 60）")
    ap.add_argument("--chunk-seconds", type=float, default=25.0,
                    help="每块约多少秒的源素材（默认 25，建议 20–30）")
    ap.add_argument("--scene-threshold", type=float, default=0.2,
                    help="硬切检测的 scene 分数阈值（默认 0.2，宁低勿高）")
    ap.add_argument("--min-cut-gap", type=int, default=6,
                    help="两个切点至少相隔的源帧数（默认 6）")
    ap.add_argument("--min-segment", type=int, default=2,
                    help="短于这个帧数的镜头并入前一段（默认 2）")
    ap.add_argument("--cuts", default="", help="手写切点帧号；给了就跳过自动检测")
    ap.add_argument("--tta", action="store_true", help="开空间 TTA（-x，约 3 倍耗时；默认关）")
    ap.add_argument("--crf", type=int, default=14)
    ap.add_argument("--preset", default="medium")
    ap.add_argument("--audio", choices=("copy", "none"), default="copy",
                    help="成品音轨：copy = 从原片 `-c:a copy` 直通不重编码（默认），none = 不出声")
    ap.add_argument("--state", default="reports/metrics/full-run.json",
                    help="进度/结果 JSON（同时是断点文件）")
    ap.add_argument("--encode-per-chunk", action="store_true",
                    help="每块跑完立刻编码成段文件并删掉 PNG，最后无损拼接（长片省磁盘）")
    ap.add_argument("--skip-static", action="store_true",
                    help="几乎静止的镜头直接复制帧，不调 RIFE（默认关）")
    ap.add_argument("--static-dup", type=float, default=0.85,
                    help="段内重复帧比例达到这个值就跳过 RIFE（默认 0.85）")
    ap.add_argument("--src-decimate", type=int, default=1,
                    help="源是 N 倍帧率的「帧复制」时，拆帧每 N 帧只取第一帧，按降帧后的帧率处理"
                         "（例：30 fps 内容装在 60 fps 容器里，传 2；默认 1 = 不降）")
    ap.add_argument("--tmp", default=".tmp/full", help="中间帧目录（跑完默认清空）")
    ap.add_argument("--max-chunks", type=int, default=1,
                    help="这一轮最多跑几块（默认 1；0 = 跑完剩下全部）")
    ap.add_argument("--plan-only", action="store_true", help="只做切点检测与分块")
    ap.add_argument("--encode-only", action="store_true", help="只做拼接编码")
    ap.add_argument("--verify-only", action="store_true", help="只做整条成品的逐切点混帧自检")
    ap.add_argument("--selftest", action="store_true",
                    help="先证明区间拆帧与 select 逐帧一致（开发用）")
    ap.add_argument("--force", action="store_true", help="忽略已有状态文件，重新规划")
    ap.add_argument("--keep-frames", action="store_true", help="收尾时不删中间帧")
    ap.add_argument("--crop-debug-dir", default="", help="可选：把每处切点的对照帧落盘到该目录")
    ap.add_argument("--smart-protect", action="store_true",
                    help="智能保护：逐镜头体检（噪声/闪烁镜头不插值按原帧重复）+ 输出帧静态层/噪声像素从原帧拷贝")
    ap.add_argument("--auto-strategy", action=argparse.BooleanOptionalAction, default=True,
                    help="默认开启：按 diagnose --plan 逐镜头策略（rife / decimate_then_rife / "
                         "inplace_fill / static_repeat / noise_repeat），默认路径不删源帧")
    ap.add_argument("--strategy-plan", default="",
                    help="读入 diagnose.py --plan 输出的策略计划 JSON；缺省时自动生成")
    ap.add_argument("--static-thresh", type=float, default=8.0,
                    help="静态掩膜阈值：时间窗口内 luma max-min 小于它就当静态层（默认 8）")
    ap.add_argument("--static-window", type=int, default=4,
                    help="静态掩膜窗口：前后各多少源帧（默认 4）")
    ap.add_argument("--noise-thresh-std", type=float, default=12.0,
                    help="噪声掩膜阈值：时间标准差大于它（默认 12）")
    ap.add_argument("--noise-thresh-ac", type=float, default=0.25,
                    help="噪声掩膜阈值：lag-1 时间自相关小于它（默认 0.25）")
    ap.add_argument("--noise-window", type=int, default=4,
                    help="噪声掩膜窗口：前后各多少源帧（默认 4）")
    ap.add_argument("--protect-dilate", type=int, default=1,
                    help="掩膜膨胀像素数（在降采样掩膜尺度上，默认 1，即全分辨率 2px）")
    ap.add_argument("--mask-scale", type=int, default=2,
                    help="掩膜计算降采样倍数（默认 2，即半分辨率算掩膜再放大）")
    ap.add_argument("--protect-workers", type=int, default=0,
                    help="像素保护并行进程数（0=自动 min(8,CPU)；1=单进程）")
    ap.add_argument("--pixel-noise-protect", action="store_true",
                    help="已废弃/默认关闭：像素级时间自相关噪声回退会把运动边缘当噪声造成锯齿；"
                         "真正的噪声镜头由 --smart-protect 的逐镜头 repeat 策略处理")
    ap.add_argument("--fill-motion-duplicates", action="store_true",
                    help="运动镜头里的源片重复帧（前后邻帧运动很大、本身完全重复）原位替换为前后真帧的 RIFE 中间帧；"
                         "静止/定格镜头的重复帧不动")
    ap.add_argument("--fill-dup-thresh", type=float, default=0.6,
                    help="检测重复帧的相邻帧差阈值（96x54 灰度，默认 0.6）")
    ap.add_argument("--fill-dup-ratio", type=float, default=0.15,
                    help="重复帧帧差需小于局部运动中位数的比例（默认 0.15）")
    ap.add_argument("--fill-motion-min", type=float, default=2.0,
                    help="只有局部运动中位数 >= 该值才补位（默认 2.0）")
    ap.add_argument("--fill-max-run", type=int, default=2,
                    help="最多连续补多少帧的重复帧（默认 2；更长的低运动段不动）")
    ap.add_argument("--fill-jump-factor", type=float, default=1.8,
                    help="重复帧附近某步帧差超过局部运动中位数的多少倍就当作丢帧跳变一起修（默认 1.8）")
    ap.add_argument("--fill-max-span", type=int, default=6,
                    help="重复帧+跳变区间最多跨多少源帧（默认 6，含两端真帧）")
    ap.add_argument("--repeat-noise-frac", type=float, default=0.12,
                    help="整段 repeat 判据：噪声像素占比下限（默认 0.12）")
    ap.add_argument("--repeat-smooth-max", type=float, default=0.10,
                    help="整段 repeat 判据：平滑运动像素占比上限（默认 0.10）")
    ap.add_argument("--repeat-lap-min", type=float, default=35.0,
                    help="整段 repeat 判据：空间高频能量下限（默认 35，320x180 灰度）")
    ap.add_argument("--analysis-out", default="",
                    help="可选：把体检摘要另存为 JSON")
    a = ap.parse_args()

    if not a.selftest and not a.src:
        ap.error("需要原片路径")
    if not a.selftest and a.dst is None and not a.verify_only and not a.encode_only:
        ap.error("需要成品路径")

    t_start = time.perf_counter()
    state_path = os.path.abspath(a.state)
    work = os.path.abspath(a.tmp)
    rife_exe = os.path.abspath(a.rife)
    if not os.path.exists(rife_exe):
        sys.exit(f"找不到 rife-ncnn-vulkan：{rife_exe}")
    paths = {"work": work, "combined": os.path.join(work, "combined"),
             "segs": os.path.join(work, "segs"),
             "rife": rife_exe,
             "model_dir": os.path.join(os.path.dirname(rife_exe), a.model)}

    os.makedirs(work, exist_ok=True)
    if a.selftest:
        selftest(a, paths)
        return 0

    state = load_state(state_path)
    if state and a.force:
        state = None
    if state and not a.verify_only and not a.encode_only:
        if state.get("state_version") != STATE_VERSION:
            sys.exit("状态文件版本不符，加 --force 重跑")
        same = (os.path.abspath(state["source"]["path"]) == os.path.abspath(a.src)
                and abs(state["target"]["fps"] - a.out_fps) < 1e-9)
        if not same:
            sys.exit(f"状态文件属于另一个任务：{state['source']['path']} → "
                     f"{state['target']['fps']} fps。要重跑请加 --force")
        if bool(state["target"].get("encode_per_chunk")) != a.encode_per_chunk:
            sys.exit("状态文件的分块编码模式与本次参数不一致，加 --force 重跑")

    if a.verify_only:
        if not state:
            sys.exit("没有状态文件，先跑一遍")
        verify(state, a, paths)
        save_state(state_path, state)
        return 0
    if a.encode_only:
        if not state:
            sys.exit("没有状态文件，先跑一遍")
        encode(state, a, paths)
        save_state(state_path, state)
        return 0

    if state is None:
        info = probe(a.src)
        out_fps = a.out_fps
        plan = None
        from rife_full import load_strategy_plan, dominant_strategy
        if a.strategy_plan:
            plan = load_strategy_plan(a.strategy_plan)
        elif getattr(a, "auto_strategy", True):
            try:
                from diagnose import build_plan
                plan = build_plan(a.src)
            except SystemExit:
                raise
            except Exception as exc:
                print(f"提示：自动策略计划失败（{exc}），退化为逐镜头 rife")
                plan = None
        if plan is not None:
            if dominant_strategy(plan) == "decimate_then_rife" and a.src_decimate <= 1:
                a.src_decimate = 2
        if a.src_decimate > 1:
            # 60 fps 容器里实际是 30 fps 内容（每两张同一张画面）：先按降帧后的帧率算目标，
            # 拆帧时再用 select 丢掉复制帧，避免为了“降帧”多编一代中间文件。
            info["frames"] = int(round(info["frames"] / a.src_decimate))
            info["fps"] = info["fps"] / a.src_decimate
        total_out = int(round(info["frames"] * out_fps / info["fps"]))
        state = {
            "state_version": STATE_VERSION,
            "tool": "scripts/rife_smart.py",
            "cmd": " ".join(sys.argv),
            "ts_started": now_iso(),
            "ts_updated": now_iso(),
            "source": {
                "path": a.src.replace("\\", "/"),
                "fps": info["fps"], "frames": info["frames"],
                "width": info["width"], "height": info["height"],
                "duration": round(info["duration"], 3),
                "bytes": os.path.getsize(a.src),
            },
            "target": {"fps": out_fps, "frames": total_out,
                       "duration": round(total_out / out_fps, 3),
                       "multiplier": round(total_out / info["frames"], 4),
                       "model": a.model, "tta": a.tta, "crf": a.crf,
                       "preset": a.preset, "audio": a.audio,
                       "scene_threshold": a.scene_threshold,
                       "min_cut_gap": a.min_cut_gap, "min_segment": a.min_segment,
                       "encode_per_chunk": a.encode_per_chunk,
                       "skip_static": a.skip_static, "static_dup": a.static_dup,
                       "src_decimate": a.src_decimate,
                       "smart_protect": a.smart_protect},
            "strategy_plan": plan,
            "output": {"path": (a.dst or "").replace("\\", "/"),
                       "bytes": 0, "size_human": "", "frames": 0,
                       "duration": 0.0, "fps": out_fps,
                       "width": info["width"], "height": info["height"]},
            "cuts": [], "cut_count": 0, "segments": [], "chunks": [],
            "frames_on_disk": 0,
            "duration_check": {}, "timeline": {}, "mix_check": {},
            "totals": {"chunks_done": 0, "chunks_pending": 0,
                       "extract_s": 0.0, "rife_s": 0.0, "stitch_s": 0.0,
                       "chunks_wall_s": 0.0},
            "disk": {"tmp_peak_bytes": 0, "tmp_peak_human": "0 B",
                     "tmp_now_bytes": 0, "tmp_now_human": "0 B"},
            "cleanup": {"frames_deleted": False},
        }
        print(f"源：{a.src}  {info['frames']} 帧 @ {info['fps']:g} fps  "
              f"{info['width']}x{info['height']}  {human(os.path.getsize(a.src))}")
        print(f"目标：{total_out} 帧 @ {out_fps:g} fps（{total_out / info['frames']:.4f} 倍）")
        save_state(state_path, state)

    if not state["chunks"]:
        if state["output"]["path"] == "" and a.dst:
            state["output"]["path"] = a.dst.replace("\\", "/")
        make_plan(state, a)
        save_state(state_path, state)

    ensure_analysis(state, a, paths)
    if state.get("analysis_summary") and not state.get("analysis_saved"):
        state["analysis_saved"] = True
        save_state(state_path, state)

    if a.plan_only:
        print(f"规划完成，状态写到 {state_path}")
        return 0

    pending = [c for c in state["chunks"] if c["status"] != "done"]
    limit = len(pending) if a.max_chunks == 0 else min(a.max_chunks, len(pending))
    todo = pending[:limit]
    if todo:
        print(f"本轮跑 {len(todo)} 块（剩 {len(pending)} 块）")
    for chunk in todo:
        print(f"块 {chunk['index'] + 1}/{len(state['chunks'])}："
              f"源 {chunk['src_start']}-{chunk['src_end']}"
              f"（{chunk['src_frames']} 帧），{len(chunk['segments'])} 个镜头")
        process_chunk(state, chunk, a, paths)
        state["totals"]["chunks_wall_s"] = round(
            sum(c["wall_s"] for c in state["chunks"]), 3)
        save_state(state_path, state)

    pending = [c for c in state["chunks"] if c["status"] != "done"]
    if pending:
        print(f"还剩 {len(pending)} 块没跑，再跑同一条命令即可续上（状态：{state_path}）")
        save_state(state_path, state)
        return 0

    # 所有块都完成：编码 → 逐切点混帧自检 → 清中间帧
    if not state["output"]["path"]:
        sys.exit("状态文件里没有成品路径，加 --force 重跑")
    encode(state, a, paths)
    save_state(state_path, state)

    verify(state, a, paths)
    save_state(state_path, state)

    if a.keep_frames:
        print(f"保留中间帧：{work}（{human(dir_size(work))}）")
    else:
        before = dir_size(work)
        shutil.rmtree(work, ignore_errors=True)
        state["cleanup"] = {"frames_deleted": True, "freed_bytes": before,
                            "freed_human": human(before)}
        state["disk"]["tmp_now_bytes"] = dir_size(work) if os.path.exists(work) else 0
        state["disk"]["tmp_now_human"] = human(state["disk"]["tmp_now_bytes"])
    state["totals"]["total_wall_s"] = round(
        sum(c["wall_s"] for c in state["chunks"]) + state.get("encode_s", 0.0)
        + state.get("verify_s", 0.0) + state.get("cut_detect_s", 0.0), 3)
    state["ts_finished"] = now_iso()
    save_state(state_path, state)
    print(f"全部完成：{state['output']['path']}（{state['output']['size_human']}），"
          f"中间帧峰值 {state['disk']['tmp_peak_human']}，现在 .tmp {state['disk']['tmp_now_human']}")
    dc = state.get("duration_check") or {}
    if dc:
        print(f"时长校验：视频 {dc['out_video_duration']:.3f} s / 原片 {dc['source_video_duration']:.3f} s，"
              f"差 {dc['diff_ms']:+.1f} ms（容差 {dc['tolerance_ms']} ms）→ "
              f"{'通过' if dc['pass'] else '超差'}")
        print(f"音轨：{state['output'].get('audio_codec')} 直通，"
              f"{dc['out_audio_duration']:.3f} s")
    print("状态：" + state_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())

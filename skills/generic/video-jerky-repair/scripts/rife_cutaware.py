#!/usr/bin/env python3
"""切点感知的分段补帧（rife-ncnn-vulkan）：自动检测硬切 → 按镜头切开 → 逐段补帧 → 按原时间轴拼接。

为什么需要它
------------
「整段一次性喂给 RIFE」的做法（同一批思路的 `rife_fill.py` / `rife_tune.py`）RIFE 只在相邻两张
源帧之间插值，喂进去的是整段，那么硬切的两侧（前一镜头的最后一帧、后一镜头的第一帧）
也会被当成「相邻两帧」去插，产出一两张两个镜头叠在一起的混合帧。整数倍时能按
「源帧号 × 倍数 - 1」把那一张算出来丢掉；**非整数倍（25 → 60 fps 是 2.4 倍）算不出整数
序号，按帧号丢会破坏 60 fps 的均匀时间栅格**，于是只能留着。

本脚本换了做法：先用 ffmpeg 的 scene 分数自动找硬切，在切点处把源片段切成若干镜头，
每个镜头单独拆帧、单独调 rife（每段各自给目标帧数），最后按原时间轴拼回去。
RIFE 从此看不到「跨镜头的相邻对」，混合帧根本不会被生成，也就不需要按帧号丢帧。

用法
----
    python scripts/rife_cutaware.py <输入> <输出> --rife <rife-ncnn-vulkan.exe> \
        [--model rife-v4.6] [--fps 25] [--out-fps 60] [--target-frames 600] \
        [--scene-threshold 0.2] [--min-cut-gap 6] [--min-segment 2] \
        [--cuts 5,83,164] [--tta] [--crf 14] [--preset medium] [--audio copy|none] \
        [--tmp .tmp/cut-aware] [--json 结果.json]

切点自动检测参数（开关在 `--scene-threshold` / `--min-cut-gap`）：
    --scene-threshold  场景切换分数阈值，默认 0.2（宁低勿高：漏一处就留下 1–2 帧鬼影）
    --min-cut-gap      两个切点之间至少隔多少源帧，默认 6（压掉同一次切换的重复命中）
    --cuts             手写切点帧号，给了就跳过自动检测（只用于复现已知结论的对照）

分段补帧参数（分段开关在 `--min-segment` / `--target-frames` / `--out-fps`）：
    --min-segment      短于这个帧数的镜头并入前一段（默认 2；1 帧的镜头直接靠复制补齐）
    --out-fps          目标帧率，可以是非整数倍（25 → 60 = 2.4 倍）
    --target-frames    直接给目标总帧数；给了就以它为准，`--out-fps` 自动算出来
    --tta              给每段 RIFE 加 `-x`（空间 TTA，3 倍耗时，默认关）

每段的输出帧数按「累计源帧号 × 倍率」四舍五入后相减得到，所以各段之和恒等于目标总帧数，
整段时长与原片一致（误差只出现在每段边界，≤ 半帧）。脚本会打印切点、分段表、每段耗时
与边界时间误差；`--json` 把同一份数据落盘。

音轨（`--audio`，默认 `copy`）：装帧那一步默认就把原片音轨 `-map` 进来、`-c:a copy` 直通
（不重编码）。原片没有音轨时会明确提示「成品不带声音」，不静默哑掉；装完自己量视频时长
（帧数 ÷ 目标帧率）与音频流时长、跟原片比，差超一帧就打警告——补帧最常见的漏项就是这里。
`--audio none` 才产出无声文件，用于「我自己只看画面」的场合。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time


def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", **kw)
    if r.returncode != 0:
        sys.exit(f"命令失败：{' '.join(cmd)}\n{r.stderr[-2000:]}")
    return r


def probe_audio(path: str) -> list[dict]:
    """列出音频流：只要有 codec_type=audio 的流，就说明原片带声音。"""
    r = run(["ffprobe", "-v", "error", "-select_streams", "a",
             "-show_entries", "stream=index,codec_name,sample_rate,channels,duration",
             "-of", "json", path])
    return json.loads(r.stdout or "{}").get("streams") or []


def probe(src: str) -> dict:
    """读源片：总帧数、帧率、宽高、时长。"""
    r = run(["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height,r_frame_rate,avg_frame_rate,nb_frames",
             "-show_entries", "format=duration",
             "-of", "json", src])
    data = json.loads(r.stdout or "{}")
    st = (data.get("streams") or [{}])[0]
    fps_s = st.get("r_frame_rate") or "25/1"
    num, _, den = fps_s.partition("/")
    fps = float(num) / float(den or 1)
    nb = int(st.get("nb_frames") or 0)
    dur = float((data.get("format") or {}).get("duration") or 0.0)
    if not nb:
        nb = int(round(dur * fps))
    return {"fps": fps, "frames": nb, "width": int(st.get("width") or 0),
            "height": int(st.get("height") or 0), "duration": dur,
            "r_frame_rate": fps_s, "avg_frame_rate": st.get("avg_frame_rate")}


FRAME_RE = re.compile(r"frame:\s*(\d+)\s+pts:\s*(-?\d+)\s+pts_time:(-?[\d.]+)")
SCORE_RE = re.compile(r"lavfi\.scene_score=([\d.]+)")


def detect_cuts(src: str, fps: float, n_frames: int,
                threshold: float, min_gap: int) -> list[dict]:
    """用 ffmpeg 的 scene 分数找硬切。

    `select='gt(scene,阈值)'` 只把「跨过了阈值的当前帧」放行，`metadata=print` 打出它的
    pts_time；当前帧就是新镜头的第一帧，所以帧号 = round(pts_time × fps)。
    """
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", src,
         "-vf", f"select='gt(scene,{threshold})',metadata=print",
         "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        sys.exit(f"切点检测失败：\n{r.stderr[-2000:]}")

    cuts: list[dict] = []
    pending = None
    for line in r.stderr.splitlines():
        m = FRAME_RE.search(line)
        if m:
            pending = float(m.group(3))
            continue
        s = SCORE_RE.search(line)
        if s and pending is not None:
            idx = int(round(pending * fps))
            score = float(s.group(1))
            pending = None
            if 1 <= idx <= n_frames - 1:
                cuts.append({"frame": idx, "time": round(idx / fps, 4),
                             "score": round(score, 4)})
    cuts.sort(key=lambda c: c["frame"])

    # 同一次切换可能被连续几帧都判成「过阈值」，只留分数最高的那个
    kept: list[dict] = []
    for c in cuts:
        if kept and c["frame"] - kept[-1]["frame"] < min_gap:
            if c["score"] > kept[-1]["score"]:
                kept[-1] = c
            continue
        kept.append(c)
    return kept


def plan_segments(cuts: list[dict], n_frames: int, total_out: int,
                  min_segment: int) -> list[dict]:
    """按切点切段，并按「累计源帧号 × 倍率」四舍五入后相减分配每段目标帧数。"""
    bounds = [0]
    for c in cuts:
        if c["frame"] - bounds[-1] < min_segment:
            # 太短的镜头不单独成段：并入前一段，等于放弃这一处切点保护
            print(f"提示：切点 {c['frame']} 距上一段起点不足 {min_segment} 帧，并入前一段")
            continue
        bounds.append(c["frame"])
    if n_frames - bounds[-1] < min_segment and len(bounds) > 1:
        print(f"提示：末段只有 {n_frames - bounds[-1]} 帧，并入前一段")
        bounds.pop()
    bounds.append(n_frames)

    ratio = total_out / n_frames
    segs = []
    for i in range(len(bounds) - 1):
        start, end = bounds[i], bounds[i + 1] - 1
        out_start = int(round(start * ratio))
        out_end = int(round((end + 1) * ratio))
        segs.append({
            "index": i,
            "src_start": start,
            "src_end": end,
            "src_frames": end - start + 1,
            "out_start": out_start,
            "out_frames": out_end - out_start,
            "in_frames": out_end - out_start,
            "start_cut": None if i == 0 else start,
        })
    # 累计取整可能让某段落成 0 帧（极短镜头），并回前一段
    for i in range(len(segs) - 1, -1, -1):
        if segs[i]["out_frames"] <= 0 and len(segs) > 1:
            j = i - 1 if i > 0 else i + 1
            segs[j]["src_end"] += segs[i]["src_frames"] if i > j else 0
            segs[j]["src_start"] -= segs[i]["src_frames"] if i < j else 0
            segs[j]["src_frames"] = segs[j]["src_end"] - segs[j]["src_start"] + 1
            segs.pop(i)
    # 重新算一遍起止（并段后源范围变了）
    outs = 0
    for seg in segs:
        seg["out_start"] = int(round(seg["src_start"] * ratio))
        outs += seg["out_frames"]
    return segs


def extract_frames(src: str, start: int, end: int, dst_dir: str) -> int:
    os.makedirs(dst_dir, exist_ok=True)
    run(["ffmpeg", "-v", "error", "-y", "-i", src,
         "-vf", f"select='between(n\\,{start}\\,{end})'",
         "-vsync", "0", "-start_number", "0", os.path.join(dst_dir, "%06d.png")])
    return len(glob.glob(os.path.join(dst_dir, "*.png")))


def main() -> int:
    ap = argparse.ArgumentParser(
        description="切点感知的分段补帧：切点自动检测（ffmpeg scene 分数）→ 按镜头切成多段 → "
                    "每段单独 RIFE 补帧 → 按原时间轴拼接（支持 25→60 这类非整数倍率）",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--rife", required=True, help="rife-ncnn-vulkan 可执行文件")
    ap.add_argument("--model", default="rife-v4.6")
    ap.add_argument("--fps", type=float, default=0.0, help="源帧率；缺省从源片读")
    ap.add_argument("--out-fps", type=float, default=60.0,
                    help="目标帧率，可非整数倍（25→60 即 2.4 倍）")
    ap.add_argument("--target-frames", type=int, default=0,
                    help="目标总帧数；给了就以它为准（--out-fps 由它反算）")
    # 切点自动检测
    ap.add_argument("--scene-threshold", type=float, default=0.2,
                    help="硬切检测的 scene 分数阈值（默认 0.2，宁低勿高）")
    ap.add_argument("--min-cut-gap", type=int, default=6,
                    help="两个切点至少相隔的源帧数（默认 6）")
    ap.add_argument("--cuts", default="",
                    help="手写切点帧号（0 起，逗号分隔）；给了就跳过自动检测")
    # 分段补帧
    ap.add_argument("--min-segment", type=int, default=2,
                    help="短于这个帧数的镜头并入前一段（默认 2）")
    ap.add_argument("--tta", action="store_true", help="每段都开空间 TTA（-x）")
    ap.add_argument("--crf", type=int, default=14)
    ap.add_argument("--preset", default="medium")
    ap.add_argument("--audio", choices=("copy", "none"), default="copy",
                    help="原片音轨直通（默认 copy，不重编码）；none = 产出无声文件")
    ap.add_argument("--tmp", default=".tmp/cut-aware")
    ap.add_argument("--json", default="", help="把切点/分段/耗时写成 JSON")
    ap.add_argument("--keep-frames", action="store_true",
                    help="保留中间 PNG（默认收尾时删掉，省磁盘）")
    a = ap.parse_args()

    info = probe(a.src)
    src_fps = a.fps or info["fps"]
    n_src = info["frames"]
    if a.target_frames:
        total_out = a.target_frames
        out_fps = src_fps * total_out / n_src
    else:
        out_fps = a.out_fps
        total_out = int(round(n_src * out_fps / src_fps))
    print(f"源：{a.src}  {n_src} 帧 @ {src_fps:g} fps  {info['width']}x{info['height']}")
    print(f"目标：{total_out} 帧 @ {out_fps:g} fps（{total_out / n_src:.4f} 倍）")

    work = os.path.abspath(a.tmp)
    rife_exe = os.path.abspath(a.rife)
    if os.path.isdir(work):
        shutil.rmtree(work)
    os.makedirs(work, exist_ok=True)

    t_all = time.perf_counter()

    # 1) 切点
    if a.cuts.strip():
        cuts = [{"frame": int(x), "time": round(int(x) / src_fps, 4), "score": None}
                for x in a.cuts.split(",") if x.strip()]
        cuts = [c for c in cuts if 1 <= c["frame"] <= n_src - 1]
        print(f"切点（手写）：{[c['frame'] for c in cuts]}")
    else:
        cuts = detect_cuts(a.src, src_fps, n_src, a.scene_threshold, a.min_cut_gap)
        print("切点（自动检测）：" + (", ".join(
            f"帧{c['frame']}({c['time']:.2f}s, score {c['score']})" for c in cuts) or "无"))

    # 2) 分段
    segs = plan_segments(cuts, n_src, total_out, a.min_segment)
    print("分段：" + " | ".join(
        f"[{s['index']}] 源 {s['src_start']}-{s['src_end']}（{s['src_frames']}帧）"
        f" → 输出 {s['out_start']}-{s['out_start'] + s['out_frames'] - 1}"
        f"（{s['out_frames']}帧）" for s in segs))

    model_dir = os.path.join(os.path.dirname(rife_exe), a.model)
    combined = os.path.join(work, "stitch")
    os.makedirs(combined, exist_ok=True)
    next_idx = 1
    seg_metrics = []

    for seg in segs:
        t0 = time.perf_counter()
        src_dir = os.path.join(work, f"seg{seg['index']}", "src")
        out_dir = os.path.join(work, f"seg{seg['index']}", "out")
        os.makedirs(out_dir, exist_ok=True)
        n_got = extract_frames(a.src, seg["src_start"], seg["src_end"], src_dir)
        t_extract = time.perf_counter() - t0
        if n_got != seg["src_frames"]:
            sys.exit(f"第 {seg['index']} 段拆帧数不符：期望 {seg['src_frames']}，得到 {n_got}")

        t0 = time.perf_counter()
        if seg["src_frames"] == 1:
            # 单帧镜头没有可插的相邻对，直接复制 t 份
            for _ in range(seg["out_frames"]):
                shutil.copy(os.path.join(src_dir, "000000.png"),
                            os.path.join(out_dir, f"{next_idx:08d}.png"))
                next_idx += 1
            t_rife = 0.0
            print(f"  段 {seg['index']}：单帧镜头，复制 {seg['out_frames']} 份")
        else:
            cmd = [rife_exe, "-i", src_dir, "-o", out_dir,
                   "-n", str(seg["out_frames"]), "-m", model_dir]
            if a.tta:
                cmd.append("-x")
            run(cmd)
            t_rife = time.perf_counter() - t0
            got = sorted(glob.glob(os.path.join(out_dir, "*.png")))
            if len(got) != seg["out_frames"]:
                # RIFE 极短输入时可能少吃一两张；多则截断，少则用末帧补齐
                print(f"  提示：段 {seg['index']} RIFE 出了 {len(got)} 张，"
                      f"目标 {seg['out_frames']} 张，按末帧补齐")
                while len(got) < seg["out_frames"]:
                    shutil.copy(got[-1], os.path.join(out_dir, f"pad{len(got):06d}.png"))
                    got = sorted(glob.glob(os.path.join(out_dir, "*.png")))
            for f in got[:seg["out_frames"]]:
                shutil.copy(f, os.path.join(combined, f"{next_idx:08d}.png"))
                next_idx += 1
            print(f"  段 {seg['index']}：拆 {n_got} 帧 → RIFE {len(got)} 帧"
                  f"（{t_rife:.2f} s）")

        seg_metrics.append({
            "index": seg["index"],
            "src_start": seg["src_start"],
            "src_end": seg["src_end"],
            "src_frames": seg["src_frames"],
            "out_start": seg["out_start"],
            "out_frames": seg["out_frames"],
            "extract_s": round(t_extract, 3),
            "rife_s": round(t_rife, 3),
            "start_cut": seg["start_cut"],
        })

    n_stitch = len(glob.glob(os.path.join(combined, "*.png")))
    if n_stitch != total_out:
        sys.exit(f"拼接帧数不符：期望 {total_out}，实际 {n_stitch}")

    # 3) 按原时间轴拼接编码（默认把原片音轨直通带回来）
    t0 = time.perf_counter()
    os.makedirs(os.path.dirname(os.path.abspath(a.dst)) or ".", exist_ok=True)
    audio_in = probe_audio(a.src)
    use_audio = a.audio == "copy" and bool(audio_in)
    if a.audio == "copy" and not audio_in:
        print("提示：原片没有音轨，成品也不带声音（要让成品有声，先确认源片里真的有 a 流）")
    if a.audio == "none":
        print("提示：--audio none —— 成品故意不带声音，只用于自己看画面")

    enc = ["ffmpeg", "-v", "error", "-y", "-framerate", f"{out_fps:g}",
           "-i", os.path.join(combined, "%08d.png")]
    if use_audio:
        enc += ["-i", a.src, "-map", "0:v:0", "-map", "1:a:0"]
    else:
        enc += ["-map", "0:v:0"]
    enc += ["-vf", f"setpts=N/({out_fps:g}*TB)",
            "-r", f"{out_fps:g}", "-fps_mode", "cfr",
            "-c:v", "libx264", "-crf", str(a.crf), "-preset", a.preset,
            "-pix_fmt", "yuv420p"]
    if use_audio:
        enc += ["-c:a", "copy"]
    enc += [a.dst]
    run(enc)
    t_encode = time.perf_counter() - t0
    total_s = time.perf_counter() - t_all

    # 3.5) 音轨自检：在不在、是不是直通、视频/音频/原片三个时长对不对得上
    out_audio = probe_audio(a.dst)
    out_info = probe(a.dst)
    video_dur = out_info["frames"] / out_fps if out_info["frames"] else total_out / out_fps
    audio_dur = float((out_audio[0].get("duration") if out_audio else 0.0) or 0.0)
    tolerance_ms = round(1000.0 / out_fps, 2)
    src_dur = info["duration"] or n_src / src_fps
    video_diff_ms = round((video_dur - src_dur) * 1000.0, 3)
    audio_diff_ms = round((audio_dur - src_dur) * 1000.0, 3) if audio_dur else None
    audio_ok = (not use_audio) or (bool(out_audio) and audio_diff_ms is not None
                                   and abs(video_diff_ms - audio_diff_ms) <= tolerance_ms)
    if use_audio:
        print(f"音轨：直通 {out_audio[0].get('codec_name')} "
              f"{out_audio[0].get('sample_rate')}Hz {out_audio[0].get('channels')}ch，"
              f"音频 {audio_dur:.3f} s，与原片差 {audio_diff_ms:+.1f} ms")
    if out_audio and not use_audio:
        print("警告：要求不带声音，但成品里仍有音频流")

    # 4) 边界时间误差：每段起点实际放在第几帧，与理想时间码差多少
    ratio = total_out / n_src
    for seg in seg_metrics:
        ideal = seg["src_start"] * ratio
        seg["boundary_error_frames"] = round(seg["out_start"] - ideal, 3)
    max_err = max((abs(s["boundary_error_frames"]) for s in seg_metrics), default=0.0)

    print(f"写出 {a.dst}（{total_out} 帧 @ {out_fps:g} fps，"
          f"{total_out / out_fps:.3f} s，编码 {t_encode:.2f} s，总 {total_s:.2f} s）")
    print(f"时长校验：视频 {video_dur:.3f} s / 原片 {src_dur:.3f} s，差 {video_diff_ms:+.1f} ms"
          f"（容差一帧 @{out_fps:g}fps = {tolerance_ms} ms）"
          f"{' 通过' if abs(video_diff_ms) <= tolerance_ms else ' 超差，先查分段帧数'}")
    # 只说「这条链路做了什么」，不断言成品合格：检测漏掉的切点这里同样没有保护，
    # 「有没有跨切混合帧」要用 check_full_cuts.py / cut_compare.py 在成品上量，不是这里声称。
    n_cut = len(cuts)
    print(f"分段保护：按 {n_cut} 处切点分成 {len(segs)} 段，"
          f"RIFE 每次只看到同一镜头内的相邻帧（检测没命中的切点这里没有保护）")
    print(f"切点边界时间误差：最大 {max_err:.3f} 帧 @ {out_fps:g} fps"
          f"（= {max_err / out_fps * 1000:.1f} ms）")

    result = {
        "src": a.src.replace("\\", "/"),
        "dst": a.dst.replace("\\", "/"),
        "model": a.model,
        "tta": a.tta,
        "src_fps": src_fps,
        "src_frames": n_src,
        "out_fps": round(out_fps, 4),
        "out_frames": total_out,
        "out_duration": round(total_out / out_fps, 4),
        "multiplier": round(total_out / n_src, 4),
        "scene_threshold": a.scene_threshold,
        "min_cut_gap": a.min_cut_gap,
        "cuts": cuts,
        "segments": seg_metrics,
        "max_boundary_error_frames": round(max_err, 3),
        "extract_s": round(sum(s["extract_s"] for s in seg_metrics), 3),
        "rife_s": round(sum(s["rife_s"] for s in seg_metrics), 3),
        "encode_s": round(t_encode, 3),
        "total_s": round(total_s, 3),
        "audio": "copy" if use_audio else "none",
        "audio_requested": a.audio,
        "audio_codec": (out_audio[0].get("codec_name") if out_audio else None),
        "audio_sample_rate": (out_audio[0].get("sample_rate") if out_audio else None),
        "audio_channels": (out_audio[0].get("channels") if out_audio else None),
        "audio_duration": round(audio_dur, 6),
        "audio_diff_ms": audio_diff_ms,
        "audio_pass": bool(audio_ok),
        "duration_check": {
            "source_duration": round(src_dur, 6),
            "out_video_duration": round(video_dur, 6),
            "video_diff_ms": video_diff_ms,
            "tolerance_ms": tolerance_ms,
            "pass": abs(video_diff_ms) <= tolerance_ms,
            "note": f"视频时长 = 帧数 / 目标帧率；容差 = 1 帧@{out_fps:g}fps",
        },
    }
    if a.json:
        os.makedirs(os.path.dirname(os.path.abspath(a.json)) or ".", exist_ok=True)
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
        print("写出", a.json)
    print("RESULT " + json.dumps(
        {k: result[k] for k in ("out_fps", "out_frames", "out_duration", "multiplier",
                                "max_boundary_error_frames", "audio", "audio_pass",
                                "rife_s", "total_s")},
        ensure_ascii=False))

    if not a.keep_frames:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

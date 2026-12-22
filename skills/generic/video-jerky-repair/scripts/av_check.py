#!/usr/bin/env python3
"""成品音画自检：音轨在不在、是不是 `-c:a copy` 直通、总时长差多少。

为什么单独一个脚本
------------------
补帧链路只处理画面，装帧那一步默认不带音频——成品是哑的，而且这种错不会报错、不会崩，
只会「画面很顺、人声对不上」。另外两种常见的假通过也要防：

- **音轨被悄悄重编码**：采样率或声道数变了、或者多了一代有损压缩，`ffprobe` 上看还是 aac，
  但已经不是原片那条音轨了。判据不是「有音轨」，而是**音频包逐字节相同**：对原片与成品各跑
  `ffmpeg -map 0:a -c copy -f md5 -`，两个 MD5 相等才算直通。
- **总时长对得上但画面漂了**：这里只判「视频时长 = 帧数 ÷ 帧率」与原片、与音频三者的差是否
  在 1 帧内；逐切点的累计偏差要用 `check_full_cuts.py` + `rife_full.py` 的
  `timeline`（那个才是音画对不对得上的细粒度证据）。

这个脚本做三件事，一条命令：

1. **音轨是否存在**：成品有几条音频流、编码、采样率、声道数，与原片逐项对比；
2. **是否直通**：两边音频包的 MD5 相不相等（相等 = 没重编码）；
3. **总时长差**：视频时长（帧数 ÷ 帧率）与原片、与成品音频 duration 的差，容差 1 帧（1/帧率）。

用法
----
    python scripts/av_check.py --src 原片.mp4 --out 成品.mp4 --fps 60 \
        [--json 结果.json] [--state reports/metrics/full-run.json] [--quiet]

退出码 0 = 三项都过；非零 = 有不过的，输出里写明是哪一项、差多少。
`--state` 给了就把结论写回状态 JSON 的 `av_check` 字段（`rife_full.py` 的产物）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys


def run(cmd: list[str]) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        sys.exit(f"命令失败：{' '.join(cmd)}\n{r.stderr[-2000:]}")
    return r.stdout


def probe(path: str) -> dict:
    return json.loads(run(["ffprobe", "-v", "error",
                           "-show_entries", "stream=index,codec_type,codec_name,sample_rate,"
                                            "channels,width,height,r_frame_rate,nb_frames,duration",
                           "-show_entries", "format=duration,size",
                           "-of", "json", path]) or "{}")


def audio_md5(path: str, stream_index: int = 0) -> str | None:
    """音频包按 `-c copy` 重新组流的 MD5：相等就意味着逐包相同（没有重编码）。"""
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-map", f"0:a:{stream_index}",
                        "-c", "copy", "-f", "md5", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return None
    m = re.search(r"MD5=([0-9a-f]{32})", r.stdout + r.stderr)
    return m.group(1) if m else None


def first(streams: list[dict], kind: str) -> dict | None:
    return next((s for s in streams if s.get("codec_type") == kind), None)


def audio_meta(stream: dict | None) -> dict | None:
    if not stream:
        return None
    return {"codec": stream.get("codec_name"),
            "sample_rate": stream.get("sample_rate"),
            "channels": stream.get("channels"),
            "duration": stream.get("duration")}


def check(src: str, out: str, fps: float) -> dict:
    src_info, out_info = probe(src), probe(out)
    src_streams, out_streams = src_info.get("streams") or [], out_info.get("streams") or []
    src_a, out_a = first(src_streams, "audio"), first(out_streams, "audio")
    src_v, out_v = first(src_streams, "video"), first(out_streams, "video")

    frame_ms = 1000.0 / fps
    src_dur = float((src_info.get("format") or {}).get("duration") or 0.0)
    frames = int((out_v or {}).get("nb_frames") or 0)
    video_dur = frames / fps if frames else 0.0
    audio_dur = float((out_a or {}).get("duration") or 0.0)

    # 1) 音轨是否存在
    exists = out_a is not None and (src_a is not None or out_a is not None)
    # 2) 是否直通：编码/采样率/声道三项一致 + 音频包 MD5 相等
    md5_src = audio_md5(src, 0) if src_a else None
    md5_out = audio_md5(out, 0) if out_a else None
    meta_src, meta_out = audio_meta(src_a), audio_meta(out_a)
    same_meta = bool(meta_src and meta_out and meta_src["codec"] == meta_out["codec"]
                     and meta_src["sample_rate"] == meta_out["sample_rate"]
                     and meta_src["channels"] == meta_out["channels"])
    passthrough = bool(same_meta and md5_src and md5_out and md5_src == md5_out)
    # 3) 总时长差
    diff_ms = round((video_dur - src_dur) * 1000.0, 3)
    audio_diff_ms = round((audio_dur - src_dur) * 1000.0, 3)
    duration_ok = abs(diff_ms) <= frame_ms and abs(audio_diff_ms) <= frame_ms

    verdict = "pass" if (exists and passthrough and duration_ok) else "fail"
    return {
        "src": src.replace("\\", "/"),
        "out": out.replace("\\", "/"),
        "frame_ms": round(frame_ms, 3),
        "audio": {"exists": exists, "source": meta_src, "output": meta_out,
                  "same_codec_sample_rate_channels": same_meta,
                  "packet_md5_source": md5_src, "packet_md5_output": md5_out,
                  "passthrough_no_reencode": passthrough},
        "duration": {"source_s": round(src_dur, 6), "output_video_s": round(video_dur, 6),
                     "output_frames": frames, "output_audio_s": round(audio_dur, 6),
                     "video_minus_source_ms": diff_ms,
                     "audio_minus_source_ms": audio_diff_ms,
                     "tolerance_ms": round(frame_ms, 3), "within_one_frame": duration_ok},
        "checks": {
            "audio_exists": exists,
            "audio_is_copy_passthrough": passthrough,
            "duration_within_one_frame": duration_ok,
        },
        "verdict": verdict,
    }


def main() -> int:
    # Windows 控制台默认 GBK，结论里的 ✓/✗ 会直接抛 UnicodeEncodeError；
    # 日志与 JSON 都是 UTF-8，屏幕显示退化成替代字符也不能把检查弄崩。
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(
        description="核对成品音轨是否存在（是原片那条）、是否 `-c:a copy` 直通（音频包逐字节相同）、"
                    "以及总时长差是否在 1 帧以内",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("--src", required=True, help="原片（音轨的来源）")
    ap.add_argument("--out", required=True, help="成品")
    ap.add_argument("--fps", type=float, default=60.0,
                    help="成品的帧率，用来算「1 帧」的容差（默认 60）")
    ap.add_argument("--json", default="", help="把结论另存一份 JSON")
    ap.add_argument("--state", default="", help="写回状态 JSON 的 av_check 字段")
    ap.add_argument("--quiet", action="store_true", help="只打结论行")
    a = ap.parse_args()

    result = check(a.src, a.out, a.fps)
    au, du = result["audio"], result["duration"]
    if not a.quiet:
        print(f"原片：{result['src']}")
        print(f"成品：{result['out']}")
        print(f"音轨是否存在：{'是' if au['exists'] else '否'}"
              f"（原片 {au['source']} / 成品 {au['output']}）")
        print(f"是否直通（-c:a copy）：{'是' if au['passthrough_no_reencode'] else '否'}"
              f"（音频包 MD5 原片 {au['packet_md5_source']} / 成品 {au['packet_md5_output']}）")
        print(f"总时长差：视频 {du['output_video_s']:.6f}s - 原片 {du['source_s']:.6f}s = "
              f"{du['video_minus_source_ms']:+.1f} ms；音频 {du['output_audio_s']:.6f}s = "
              f"{du['audio_minus_source_ms']:+.1f} ms；容差 {du['tolerance_ms']} ms（1 帧）")
    print(f"结论：{result['verdict']}"
          f"（音轨存在 {'✓' if au['exists'] else '✗'} · 直通 {'✓' if au['passthrough_no_reencode'] else '✗'}"
          f" · 时长 {'✓' if du['within_one_frame'] else '✗'}）")
    if a.json:
        os.makedirs(os.path.dirname(os.path.abspath(a.json)) or ".", exist_ok=True)
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
        print("写出", a.json)
    if a.state and os.path.exists(a.state):
        with open(a.state, encoding="utf-8") as fh:
            state = json.load(fh)
        state["av_check"] = result
        with open(a.state, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2)
        print("写回", a.state)
    return 0 if result["verdict"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())

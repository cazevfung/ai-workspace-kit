#!/usr/bin/env python3
"""整条成品的逐切点混帧自检：对全片每一处硬切都判一次，不抽检。

判据（与同目录 `cut_compare.py` 同一套，只是从单段扩到全片）
--------------------------------------------------------------
某一处硬切把源帧记作 A = 源帧 k-1（旧镜头末帧）与 B = 源帧 k（新镜头首帧），
D = MAE(A, B) 是两张画面的差。对成品里该切点附近的每一帧算 dA = MAE(帧, A)、dB = MAE(帧, B)：

- 纯旧镜头帧：dA ≈ 0、dB ≈ D
- 纯新镜头帧：dB ≈ 0、dA ≈ D
- **两张叠在一起（跨切混合帧）**：dA ≈ wD、dB ≈ (1-w)D，两个比值同时落在 0.2–0.8

D 太小（< 8）时两张画面本来就几乎一样，判定不可靠，记 `undecidable`。

为什么整条成品要一次判完：切点少的地方「抽看开头几个」看不出问题，漏掉的那一处正好会是
剪辑里最先被看见的那一帧。这里对状态 JSON 里的每一个切点都跑，一处不跳。

用法
----
    python scripts/check_full_cuts.py --state reports/metrics/full-run.json \
        --out 成品.mp4 [--json 结果.json] [--frames-dir out/full/cuts] [--max-cuts 0]

也可以在 `rife_full.py` 收尾时自动调用（它把结论写进同一份状态 JSON 的 `mix_check`）。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

GW, GH = 240, 300          # 算分用的灰度尺寸
CELL_W, CELL_H = 120, 150  # 对照条单元尺寸（与源片 1200x1500 等比）
MIX_LO, MIX_HI = 0.2, 0.8  # 「同时落在中间区」= 两张画面叠在一起
D_MIN = 8.0                # 两张源帧差小于它就判不了
WINDOW = 5                 # 切点前后各看几帧（2.4 倍下段内映射有 <1 帧的漂移，留够余量）

FONT_PATHS = ["C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf",
              "C:/Windows/Fonts/arial.ttf"]


def font(size: int):
    for p in FONT_PATHS:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


def stream_gray(path: str, wanted: set[int] | None = None,
                total: int | None = None, w: int = GW, h: int = GH,
                decimate: int = 1) -> dict[int, np.ndarray]:
    """把整段解成 240x300 灰度，只留下 wanted 里的帧号（wanted=None 表示全留）。

    `decimate>1` 用于「N 倍帧率的帧复制源」：只留 idx % decimate == 0 的帧，
    并以 idx // decimate 作为帧号，这样 wanted 里的帧号与降帧后的一致。
    """
    proc = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-i", path,
         "-vf", f"scale={w}:{h}:flags=area,format=gray",
         "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    frame_bytes = w * h
    kept: dict[int, np.ndarray] = {}
    idx = 0
    assert proc.stdout is not None
    while True:
        buf = proc.stdout.read(frame_bytes)
        if len(buf) < frame_bytes:
            break
        if decimate <= 1 or idx % decimate == 0:
            jdx = idx // decimate
            if wanted is None or jdx in wanted:
                kept[jdx] = np.frombuffer(buf, dtype=np.uint8).reshape(h, w).astype(np.float32)
        idx += 1
    proc.stdout.close()
    proc.wait()
    if total is not None and len(kept) != total:
        print(f"提示：{path} 留下 {len(kept)} 帧，状态里记的是 {total} 帧")
    return kept


def mae(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.abs(a - b).mean())


def check(state: dict, out_path: str, frames_dir: str = "", max_cuts: int = 0) -> dict:
    src = state["source"]["path"]
    src_fps = state["source"]["fps"]
    ratio = state["target"]["fps"] / src_fps
    decimate = int(state["target"].get("src_decimate", 1) or 1)
    cuts = state["cuts"]
    n_out = state["target"]["frames"]
    if max_cuts:
        cuts = cuts[:max_cuts]
    if not cuts:
        return {"cut_count": 0, "mixed_total": 0, "undecidable": 0, "cuts": [],
                "note": "状态 JSON 里没有切点"}

    need_src: set[int] = set()
    windows: dict[int, list[int]] = {}
    for c in cuts:
        k = c["frame"]
        need_src.update({k - 1, k})
        oc = int(round(k * ratio))
        windows[k] = [j for j in range(oc - WINDOW, oc + WINDOW + 1) if 0 <= j < n_out]
    need_out = {j for w in windows.values() for j in w}

    print(f"读原片 {src} 的 {len(need_src)} 张源帧…")
    src_frames = stream_gray(src, need_src, decimate=decimate)
    print(f"读成品 {out_path} 的 {len(need_out)} 张帧（全片一遍）…")
    out_frames = stream_gray(out_path, need_out, total=n_out)

    results = []
    mixed_total = 0
    undecidable = 0
    if frames_dir:
        os.makedirs(frames_dir, exist_ok=True)
    for c in cuts:
        k = c["frame"]
        A, B = src_frames.get(k - 1), src_frames.get(k)
        row = {"cut_frame": k, "cut_time": round(k / src_fps, 3)}
        if A is None or B is None:
            row.update({"verdict": "unreadable"})
            undecidable += 1
            results.append(row)
            continue
        D = mae(A, B)
        row["diff_D"] = round(D, 3)
        if D < D_MIN:
            row.update({"verdict": "undecidable", "why": f"两张源帧本身差 {D:.1f} < {D_MIN}"})
            undecidable += 1
            results.append(row)
            continue
        frames = []
        mixed_here = []
        for j in windows[k]:
            F = out_frames.get(j)
            if F is None:
                continue
            dA, dB = mae(F, A) / D, mae(F, B) / D
            is_mixed = MIX_LO <= dA <= MIX_HI and MIX_LO <= dB <= MIX_HI
            frames.append({"frame": j, "da_ratio": round(dA, 3), "db_ratio": round(dB, 3),
                           "mixed": bool(is_mixed)})
            if is_mixed:
                mixed_here.append(j)
                mixed_total += 1
        if not frames:
            # 窗口里一帧也没读到（路径不对、文件被换掉、解码失败）：这不是「干净」，是「没查成」。
            # 静默当 clean 会把「没证据」说成「没问题」，正好是这道自检要防的那种误报。
            row.update({"verdict": "unreadable",
                        "why": f"成品里第 {windows[k][0]}–{windows[k][-1]} 帧一帧也没读到"})
            undecidable += 1
            results.append(row)
            print(f"  切点 源帧 {k}（{row['cut_time']}s）D={D:5.1f} → 读不到成品帧（不可判）")
            continue
        nearest_a = min(frames, key=lambda f: f["da_ratio"])
        nearest_b = min(frames, key=lambda f: f["db_ratio"])
        row.update({
            "verdict": "mixed" if mixed_here else "clean",
            "mixed_out_frames": mixed_here,
            "nearest_src_a_out": nearest_a["frame"],
            "nearest_src_b_out": nearest_b["frame"],
            "window": frames,
        })
        results.append(row)
        print(f"  切点 源帧 {k}（{row['cut_time']}s）D={D:5.1f} → "
              f"{'混合 ' + str(mixed_here) if mixed_here else '干净'}"
              f"  A≈#{row['nearest_src_a_out']} B≈#{row['nearest_src_b_out']}")

        if frames_dir:
            strip = Image.new("RGB", (CELL_W * (len(windows[k]) + 1), CELL_H + 22), (28, 28, 30))
            draw = ImageDraw.Draw(strip)
            draw.text((6, 4), f"src#{k - 1}", font=font(14), fill=(240, 240, 240))
            strip.paste(Image.fromarray(np.clip(A, 0, 255).astype(np.uint8)).convert("RGB")
                        .resize((CELL_W, CELL_H)), (0, 22))
            for n, j in enumerate(windows[k]):
                F = out_frames.get(j)
                if F is None:
                    continue
                x = CELL_W * (n + 1)
                mixed = j in mixed_here
                draw.text((x + 6, 4), f"out#{j}{' MIX' if mixed else ''}",
                          font=font(14), fill=(255, 120, 120) if mixed else (240, 240, 240))
                strip.paste(Image.fromarray(np.clip(F, 0, 255).astype(np.uint8)).convert("RGB")
                            .resize((CELL_W, CELL_H)), (x, 22))
                if mixed:
                    draw.rectangle([x, 22, x + CELL_W - 1, 22 + CELL_H - 1],
                                   outline=(255, 80, 80), width=3)
            strip.save(os.path.join(frames_dir, f"cut-{k:05d}.png"))

    high = [r for r in results if r.get("verdict") == "mixed"]
    return {
        "checked_at": __import__("time").strftime("%Y-%m-%dT%H:%M:%S"),
        "out_path": out_path.replace("\\", "/"),
        "method": "对每个切点取 A=源帧 k-1、B=源帧 k、D=MAE(A,B)；成品该切点附近每帧算 "
                  "dA/D 与 dB/D，两者同时落在 0.2–0.8 判为跨切混合帧",
        "window_out_frames": WINDOW,
        "cut_count": len(results),
        "mixed_total": mixed_total,
        "mixed_cuts": [r["cut_frame"] for r in high],
        "undecidable": undecidable,
        "verdict": "clean" if mixed_total == 0 and undecidable == 0 else (
            "mixed" if mixed_total else "has-undecidable"),
        "cuts": results,
    }


def main() -> int:
    ap = argparse.ArgumentParser(
        description="整条成品的逐切点混帧自检（对全片每一个切点都判，不抽检）",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("--state", default="reports/metrics/full-run.json")
    ap.add_argument("--out", default="", help="成品路径；缺省取状态文件里的")
    ap.add_argument("--json", default="", help="把结论另存一份 JSON")
    ap.add_argument("--frames-dir", default="", help="可选：把每处切点的对照条落成 PNG")
    ap.add_argument("--max-cuts", type=int, default=0, help="只查前 N 处（0 = 全部，默认）")
    ap.add_argument("--write-state", action="store_true", help="把结论写回状态文件 mix_check")
    a = ap.parse_args()

    with open(a.state, encoding="utf-8") as fh:
        state = json.load(fh)
    out_path = a.out or state["output"]["path"]
    result = check(state, out_path, a.frames_dir, a.max_cuts)
    if a.json:
        os.makedirs(os.path.dirname(os.path.abspath(a.json)) or ".", exist_ok=True)
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
        print("写出", a.json)
    if a.write_state:
        state["mix_check"] = result
        with open(a.state, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2)
        print("写回", a.state)
    print(f"结论：{result['cut_count']} 处切点逐个查过，跨切混合帧 {result['mixed_total']} 张，"
          f"不可判 {result['undecidable']} 处 → {result['verdict']}")
    return 0 if result["mixed_total"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

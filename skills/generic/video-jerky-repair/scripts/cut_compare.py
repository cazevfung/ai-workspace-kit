#!/usr/bin/env python3
"""切点处的逐帧对照图：左「旧做法（一次性补帧）」，右「切点分段」，外加跨切混合帧的量化判定。

这是交付前必须跑的那一道肉眼证据：指标（`dup_ratio`、帧数、时长、帧率）对「跨切混合帧」完全
不敏感，只有把每个硬切前后 ±3 帧摆在一起看，才能证明鬼影真的没了。

输入三样：原片（用来找切点、取 A/B 两张源帧）、旧的一次性补帧成品、分段版成品（两者帧数必须
相同）。输出：每处硬切一张左右对照图（图内标帧号与 dA/D、dB/D），另可选一份 JSON 量化结论。

判据（跨切混合帧）
------------------
同一处硬切前后两张源帧记作 A = 源帧 k-1（旧镜头末帧）与 B = 源帧 k（新镜头首帧），
D = MAE(A, B) 是两张画面的差。对输出第 j 帧算 dA = MAE(帧j, A)、dB = MAE(帧j, B)：

- 纯旧镜头帧：dA ≈ 0、dB ≈ D
- 纯新镜头帧：dB ≈ 0、dA ≈ D
- 两张叠在一起：dA ≈ wD、dB ≈ (1-w)D，两个比值同时落在中间区（默认 0.2–0.8）

所以「dA/D 与 dB/D 同时落在 0.2–0.8」就是跨切混合帧（记为严格混合帧）。这个判定不需要人眼看，
也不依赖某个版本 RIFE 的实现细节；D 太小时（D < 8）判定不可靠，记为 undecidable。

但 RIFE 生成的跨切帧不是 A、B 的线性混合，占比常常偏到一侧（实测见过 0.52D / 0.90D 这种）：
严格窗口判不出来，画面里却确实是两张叠在一起。所以同时报第二档「宽松」——`min(dA/D, dB/D) >= 0.2`
即「这一帧两边都至少占了两成」。**交付看的是宽松那一档：分段版必须 0 张**；严格那档用来说明
「混合得多严重」。

用法
----
    python scripts/cut_compare.py \
        --orig 原片.mp4 --onepass 旧的一次性补帧.mp4 --cutaware 分段版.mp4 \
        --out-dir out/cut-compare --json out/cut-compare/blend.json \
        [--span 3] [--label-a "一次性补帧"] [--label-b "分段版"] [--tag segE]

切点默认走同目录 `rife_cutaware.py` 里同一套自动检测（不写死帧号）；两个成品的帧数不同就当场
停下——按不同帧号对照没有意义。依赖：numpy、Pillow，以及 PATH 里的 ffmpeg/ffprobe。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from rife_cutaware import detect_cuts, probe  # noqa: E402

GW, GH = 240, 300          # 算分用的灰度尺寸
CELL_W, CELL_H = 300, 375  # 网格单元尺寸（与 1200x1500 源片等比）

FONT_PATHS = ["C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyh.ttc",
              "C:/Windows/Fonts/msyh.ttf", "C:/Windows/Fonts/simhei.ttf",
              "/System/Library/Fonts/PingFang.ttc",
              "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
              "C:/Windows/Fonts/arial.ttf"]


def font(size: int):
    for p in FONT_PATHS:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


def load_gray(path: str, w: int = GW, h: int = GH) -> np.ndarray:
    """把整段视频解成 (n, h, w) 的 8 位灰度数组。"""
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path,
         "-vf", f"scale={w}:{h}:flags=area,format=gray",
         "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True)
    if r.returncode != 0:
        sys.exit(f"读取失败：{path}\n{r.stderr[-1000:].decode('utf-8', 'replace')}")
    buf = np.frombuffer(r.stdout, dtype=np.uint8)
    n = buf.size // (w * h)
    return buf[:n * w * h].reshape(n, h, w).astype(np.float32)


def mae(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.abs(a - b).mean())


def extract_pngs(path: str, indices: list[int], dst_dir: str) -> list[str]:
    os.makedirs(dst_dir, exist_ok=True)
    expr = "+".join(f"eq(n\\,{i})" for i in sorted(indices))
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", path,
         "-vf", f"select='{expr}'", "-vsync", "0", "-start_number", "0",
         os.path.join(dst_dir, "f%04d.png")], check=True)
    return sorted(
        (os.path.join(dst_dir, f) for f in os.listdir(dst_dir) if f.endswith(".png")),
        key=lambda p: int(os.path.basename(p)[1:5]))


def cell(path: str, label: str, sub: str, blend: bool, zoom: bool = False) -> Image.Image:
    im = Image.open(path).convert("RGB")
    if zoom:
        w, h = im.size
        im = im.crop((w // 4, h // 4, w * 3 // 4, h * 3 // 4))
    im = im.resize((CELL_W, CELL_H), Image.LANCZOS)
    d = ImageDraw.Draw(im, "RGBA")
    d.rectangle([0, 0, CELL_W, 46], fill=(0, 0, 0, 185))
    f1 = font(19 if not blend else 21)
    f2 = font(13)
    d.text((8, 4), label, font=f1, fill=(255, 90, 90) if blend else (255, 255, 255))
    d.text((8, 27), sub, font=f2, fill=(210, 210, 210))
    if blend:
        d.rectangle([1, 1, CELL_W - 2, CELL_H - 2], outline=(255, 60, 60), width=4)
    return im


def wrap_text(text: str, fnt, maxw: int) -> list[str]:
    """按像素宽度折行（中英混排逐字量，不靠字符数估）。"""
    probe_img = Image.new("RGB", (8, 8))
    dd = ImageDraw.Draw(probe_img)
    lines, cur = [], ""
    for ch in text:
        if dd.textlength(cur + ch, font=fnt) <= maxw:
            cur += ch
        else:
            lines.append(cur)
            cur = ch
    if cur:
        lines.append(cur)
    return lines


def build_grid(cut: dict, rows: list[dict], pngs_a: list[str], pngs_b: list[str],
               zooms: list[str], out_path: str, label_a: str, label_b: str,
               span: int, title: str) -> None:
    pad, gap = 10, 6
    width = pad * 2 + CELL_W * 2 + gap
    f13, f14, f15 = font(13), font(14), font(15)
    lines = (wrap_text(
        "红框 +「混合」= 两张画面叠在一起（ΔA/D 与 ΔB/D 同时落在 0.2–0.8）；"
        "「半混」= 两边都至少占两成（交付看这一档，右列必须 0 张）", f14, width - pad * 2)
        + wrap_text(
            "ΔA = 该帧与旧镜头末帧的差，ΔB = 与该新镜头首帧的差，都按两张源帧之差 D 归一；"
            "纯旧镜头帧 ≈ 0.00D / 1.00D，纯新镜头帧 ≈ 1.00D / 0.00D，两张叠在一起时两个值都在中间",
            f13, width - pad * 2))
    head = 78 + len(lines) * 18 + 22
    zoom_h = CELL_H + 30
    height = head + len(rows) * (CELL_H + gap) + 16 + zoom_h + pad
    canvas = Image.new("RGB", (width, height), (22, 22, 24))
    d = ImageDraw.Draw(canvas)

    d.text((pad, 5), f"{title}硬切 #{cut['n']}：源帧 {cut['frame']}（{cut['time']:.2f} s）"
                     f"切点前后 ±{span} 帧", font=font(21), fill=(255, 255, 255))
    y = 34
    for ln in lines:
        d.text((pad, y), ln, font=f14 if ln is lines[0] else f13,
               fill=(190, 190, 190) if ln is lines[0] else (140, 140, 140))
        y += 18
    d.text((pad, head - 22), f"← {label_a}", font=f15, fill=(255, 170, 170))
    d.text((pad + CELL_W + gap, head - 22), f"{label_b} →", font=f15, fill=(170, 255, 190))

    y = head
    for i, row in enumerate(rows):
        a_cell = cell(pngs_a[i], row["label_a"], row["sub_a"], row["blend_a"])
        b_cell = cell(pngs_b[i], row["label_b"], row["sub_b"], row["blend_b"])
        canvas.paste(a_cell, (pad, y))
        canvas.paste(b_cell, (pad + CELL_W + gap, y))
        y += CELL_H + gap

    y += 8
    d.text((pad, y), "上图下方：混合度最高那一帧的中心 50% 放大（两侧同帧号）",
           font=font(16), fill=(220, 220, 220))
    y += 22
    for k, (p, tag) in enumerate(zip(zooms, (label_a, label_b))):
        z = cell(p, f"{tag} · 放大", "", False, zoom=True)
        canvas.paste(z, (pad + k * (CELL_W + gap), y))
    canvas.save(out_path)
    print("写出", out_path)


def main() -> int:
    ap = argparse.ArgumentParser(
        description="切点处逐帧对照图 + 跨切混合帧量化判定（交付前的肉眼证据）",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("--orig", required=True, help="原片（找切点、取 A/B 两张源帧）")
    ap.add_argument("--onepass", required=True, help="旧做法的成品：一次性整体补帧")
    ap.add_argument("--cutaware", required=True, help="分段版成品：切点感知的分段补帧")
    ap.add_argument("--out-dir", default="out/cut-compare")
    ap.add_argument("--json", default="", help="量化结论落盘（不给就只出图）")
    ap.add_argument("--scene-threshold", type=float, default=0.2)
    ap.add_argument("--min-cut-gap", type=int, default=6)
    ap.add_argument("--span", type=int, default=3, help="切点前后各取几帧（默认 3）")
    ap.add_argument("--lo", type=float, default=0.2)
    ap.add_argument("--hi", type=float, default=0.8)
    ap.add_argument("--label-a", default="一次性补帧", help="左列标题（旧做法叫什么）")
    ap.add_argument("--label-b", default="切点分段", help="右列标题（新做法叫什么）")
    ap.add_argument("--tag", default="", help="文件名前缀，例如 segE；缺省用 --orig 的文件名")
    a = ap.parse_args()

    tag = a.tag or os.path.splitext(os.path.basename(a.orig))[0]

    info = probe(a.orig)
    fps, n = info["fps"], info["frames"]
    cuts = detect_cuts(a.orig, fps, n, a.scene_threshold, a.min_cut_gap)
    print("自动检测切点：" + (", ".join(
        f"帧{c['frame']}（{c['time']:.2f}s, score {c['score']}）" for c in cuts) or "无"))
    if not cuts:
        sys.exit("没有检测到切点（这段素材可能只有一个镜头），无法出对照图")

    src = load_gray(a.orig)
    onepass = load_gray(a.onepass)
    aware = load_gray(a.cutaware)
    out_fps = onepass.shape[0] / (n / fps)
    print(f"原片 {src.shape[0]} 帧 @ {fps:g}／一次性 {onepass.shape[0]} 帧／"
          f"分段版 {aware.shape[0]} 帧（输出 {out_fps:g} fps）")
    if onepass.shape[0] != aware.shape[0]:
        sys.exit(f"两个成品帧数不同（{onepass.shape[0]} vs {aware.shape[0]}），"
                 f"无法按同一帧号对照")

    os.makedirs(a.out_dir, exist_ok=True)
    report = {"orig": a.orig.replace("\\", "/"),
              "onepass": a.onepass.replace("\\", "/"),
              "cutaware": a.cutaware.replace("\\", "/"),
              "out_fps": round(out_fps, 3),
              "out_frames": int(onepass.shape[0]),
              "span": a.span,
              "blend_rule": f"dA/D in [{a.lo},{a.hi}] and dB/D in [{a.lo},{a.hi}]",
              "min_D": 8.0,
              "cuts": []}

    for ci, cut in enumerate(cuts, 1):
        k = cut["frame"]
        A, B = src[k - 1], src[k]
        D = mae(A, B)
        center = int(round(k / fps * out_fps))
        lo_i, hi_i = max(0, center - a.span), min(onepass.shape[0] - 1, center + a.span)
        idxs = list(range(lo_i, hi_i + 1))

        def stats(frames):
            """两档判定：`blend` 严格（两个比值都落在中间区），`mixed` 宽松（两边都占 ≥lo）。

            为什么留宽松那一档：RIFE 生成的跨切帧不是 A、B 的线性混合，两段画面的占比常常
            偏到一侧（实测过 0.52D / 0.90D 这种），严格窗口判不出来，但画面里确实是两张叠在
            一起。严格判据用来「定性」，宽松判据用来「不漏报」；右边那列两档都应该是 0。
            """
            out = []
            for j in idxs:
                f = frames[j]
                da, db = mae(f, A), mae(f, B)
                ra, rb = da / D, db / D
                blend = D >= report["min_D"] and a.lo <= ra <= a.hi and a.lo <= rb <= a.hi
                mixed = D >= report["min_D"] and min(ra, rb) >= a.lo
                out.append({"frame": j, "dA": round(da, 2), "dB": round(db, 2),
                            "dA_over_D": round(ra, 3), "dB_over_D": round(rb, 3),
                            "mix": round(min(ra, rb), 3),
                            "blend": bool(blend), "mixed": bool(mixed)})
            return out

        st_onepass = stats(onepass)
        st_aware = stats(aware)
        n_b = sum(x["blend"] for x in st_onepass)
        n_a = sum(x["blend"] for x in st_aware)
        m_b = sum(x["mixed"] for x in st_onepass)
        m_a = sum(x["mixed"] for x in st_aware)
        print(f"切点 #{ci} 帧{k}：D={D:.1f}，±{a.span} 帧内 严格混合帧 "
              f"一次性 {n_b} 张 / 分段版 {n_a} 张；宽松（两边都占 ≥{a.lo:g}）"
              f"一次性 {m_b} 张 / 分段版 {m_a} 张")

        dir_a = os.path.join(a.out_dir, f".tmp-frames-{ci}-onepass")
        dir_b = os.path.join(a.out_dir, f".tmp-frames-{ci}-aware")
        pngs_a = extract_pngs(a.onepass, idxs, dir_a)
        pngs_b = extract_pngs(a.cutaware, idxs, dir_b)
        if len(pngs_a) != len(idxs) or len(pngs_b) != len(idxs):
            sys.exit(f"抽帧数不符：{len(pngs_a)}/{len(pngs_b)} vs {len(idxs)}")

        rows = []
        for i, j in enumerate(idxs):
            sa, sb = st_onepass[i], st_aware[i]
            def cell_tag(st):
                return "　混合" if st["blend"] else ("　半混" if st["mixed"] else "")

            rows.append({
                "label_a": f"帧 {j}" + cell_tag(sa),
                "label_b": f"帧 {j}" + cell_tag(sb),
                "sub_a": f"ΔA {sa['dA_over_D']:.2f}D · ΔB {sa['dB_over_D']:.2f}D",
                "sub_b": f"ΔA {sb['dA_over_D']:.2f}D · ΔB {sb['dB_over_D']:.2f}D",
                "blend_a": sa["blend"], "blend_b": sb["blend"],
            })
        # 混合度最高的一帧（取 dA/D 与 dB/D 更接近 0.5 的那个）
        worst = max(range(len(idxs)),
                    key=lambda i: min(st_onepass[i]["dA_over_D"], st_onepass[i]["dB_over_D"]))
        zooms = [pngs_a[worst], pngs_b[worst]]
        out_png = os.path.join(a.out_dir, f"{tag}-cut{ci}-f{k}-compare.png")
        build_grid({"n": ci, "frame": k, "time": cut["time"]}, rows, pngs_a, pngs_b,
                   zooms, out_png, a.label_a, a.label_b, a.span, f"{tag} · ")

        for d in (dir_a, dir_b):
            for f in os.listdir(d):
                os.remove(os.path.join(d, f))
            os.rmdir(d)

        report["cuts"].append({
            "n": ci, "frame": k, "time": cut["time"], "score": cut["score"],
            "D": round(D, 2),
            "center_out_frame": center,
            "window": [lo_i, hi_i],
            "onepass_blends": [x for x in st_onepass if x["blend"]],
            "aware_blends": [x for x in st_aware if x["blend"]],
            "onepass_mixed": [x for x in st_onepass if x["mixed"]],
            "aware_mixed": [x for x in st_aware if x["mixed"]],
            "onepass_window": st_onepass,
            "aware_window": st_aware,
            "image": out_png.replace("\\", "/"),
        })

    tot_b = sum(len(c["onepass_blends"]) for c in report["cuts"])
    tot_a = sum(len(c["aware_blends"]) for c in report["cuts"])
    tot_mb = sum(len(c["onepass_mixed"]) for c in report["cuts"])
    tot_ma = sum(len(c["aware_mixed"]) for c in report["cuts"])
    report["totals"] = {"onepass_blends": tot_b, "aware_blends": tot_a,
                        "onepass_mixed": tot_mb, "aware_mixed": tot_ma,
                        "cuts": len(report["cuts"])}

    # 切点窗口以外的差异：分段改变了每段内部的插值相位，这一段量化它有多大
    centers = [c["center_out_frame"] for c in report["cuts"]]
    n_out = onepass.shape[0]
    keep = [j for j in range(n_out) if all(abs(j - c) > 10 for c in centers)]
    if keep:
        diffs = np.array([mae(onepass[j], aware[j]) for j in keep], dtype=np.float32)
        report["outside_cut_windows"] = {
            "frames": len(keep),
            "mae_mean": round(float(diffs.mean()), 3),
            "mae_median": round(float(np.median(diffs)), 3),
            "mae_p95": round(float(np.percentile(diffs, 95)), 3),
            "mae_max": round(float(diffs.max()), 3),
            "note": "分段后每段的插值相位与一次性补帧不同：这不是错误，是代价；"
                    "数值量级跟 crf 重编码噪声相近就说明画面没被改坏",
        }
        print(f"切点窗口以外 {len(keep)} 帧：一次性 vs 分段 平均差 "
              f"{diffs.mean():.3f}（p95 {np.percentile(diffs, 95):.3f}，"
              f"最大 {diffs.max():.2f}，0-255 灰度）")
    if a.json:
        os.makedirs(os.path.dirname(os.path.abspath(a.json)) or ".", exist_ok=True)
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
        print("写出", a.json)
    print(f"合计：±{a.span} 帧窗口内 严格混合帧 一次性 {tot_b} 张 / 分段版 {tot_a} 张；"
          f"宽松 一次性 {tot_mb} 张 / 分段版 {tot_ma} 张"
          f"（{len(report['cuts'])} 处硬切逐处都给了对照图）")
    if tot_ma:
        print("结论：分段版还有帧同时带着两个镜头的内容，交付前逐张看图并说明原因")
    elif tot_mb:
        print("结论：分段版在每个硬切处都只含一个镜头的内容（一次性那侧的混合帧已消失）")
    else:
        print("结论：两侧在这几处硬切上都没有出现混合帧；看图确认取景里确实有硬切")
    return 0


if __name__ == "__main__":
    sys.exit(main())

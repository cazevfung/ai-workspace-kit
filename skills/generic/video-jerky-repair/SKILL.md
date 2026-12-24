---
name: video-jerky-repair
description: 录屏或动画成品「看着卡」又说不清是哪一环出问题时用：先判病因（VFR、重复帧、运动不连贯），再按病因选方案，给出能直接粘的命令。用户说「这段视频卡顿/掉帧/一顿一顿」「转完码反而更卡」「补帧补出鬼影」「帧率不匀」时使用；不用于采集侧录法、超分/去噪/音频。
---

# 视频卡顿/掉帧的后期修复

## 一句话原则

**先判病因，再动手。** 卡顿至少有三种互斥的成因，用错方案会越修越糟：在重复帧上做补帧会插出一串静止画面，在 VFR 上补帧会按错误的间隔插，在没有丢失帧的素材上补帧只会把整段糊掉。

## 铁律：补帧不删源帧，时间轴必须对得上

- **不许删源帧、不改源帧时间点。** 成品第 t 秒的内容必须与原片第 t 秒对应（音轨是 `-c:a copy` 直通的，字幕、旁白、剪辑时间轴都按原片时间走）。任何「先删掉重复帧，再把剩下的帧按原输出帧数均匀重排」的做法都禁止：慢摇、淡入淡出、定格这类低运动帧会被误判成重复帧删掉，镜头内的运动会整体错位，开场淡入淡出这种长镜头可能错开几秒。
- 重复帧只有两种合法处理：① **原地补位**（方案 B，`scripts/dedup_fill.py`）：只把重复帧那个时间位置换成两侧真帧之间的中间帧，帧率、帧数、每个真帧的时间位置都不变；② **整体补帧时保留全部源帧原样喂给 RIFE**：停顿还在，但时间轴准确。
- 任何「先删掉重复帧，再把剩下的帧按原输出帧数均匀重排」的开关都已从脚本里删除，不要再以任何形式或别名加回来。判断不准时宁可保留停顿，也不许删帧。
- 验收不能只看总时长和总帧数：必须抽样源帧，按时间换算到成品帧号，确认内容对得上（含切点前后的镜头内）。总帧数对得上也可能整段错位。

## 逐镜头策略决策表（先分诊，再选路径）

`diagnose.py --plan` 先给每个镜头打一个策略，`rife_full.py` 默认按计划逐镜头执行（`--auto-strategy` 默认开启；也可用 `--strategy-plan plan.json` 手工覆写）。

| 素材类别 | 判据（镜头指标） | `strategy` | 默认路径怎么处置 |
| --- | --- | --- | --- |
| 平滑运动 | 重复帧很少、运动连续（`motion` 正常、`motion_dup_slots=0`） | `rife` | 全部源帧原样喂给 RIFE，按原时间轴输出目标帧率 |
| 成对复制 | 60 fps 容器里每两张同一帧（`paired_ratio >= 0.85` 且 `dup_ratio >= 0.40`） | `decimate_then_rife` | 先按 `--src-decimate 2` 每对取一张真帧，再 RIFE 补到目标帧率；不把复制对当运动插值 |
| 运动中的重复帧 / 拍二 | 存在 `motion_dup_slots`（局部在运动但该帧几乎不动），且不是成对复制 | `inplace_fill` | 先用两侧真帧的 RIFE 中间帧原位替换重复帧槽位（`--fill-motion-duplicates` 等价能力，默认对 inplace 镜头自动开），再整体补帧；**不删源帧、不改时间点** |
| 静止 | 几乎全部重复帧、`motion < 1.0`（`dup_ratio >= 0.85`） | `static_repeat` | 不调 RIFE，按原时间轴把原始帧重复到目标帧率 |
| 随机噪声 | 噪声像素占比高、时间自相关低、空间高频高（`noise_frac >= 0.12` 且 `noise_ac <= 0.30`、`smooth_frac <= 0.20`） | `noise_repeat` | 不做 RIFE/像素回退，雪花镜头按原时间轴原帧重复，保住噪声纹理 |
| 高对比静态层（字幕/UI/LOGO） | 镜头内存在时间上不变、空间上高对比的区域（`has_high_contrast_static=true`） | 随所在镜头（`rife` 或 `inplace_fill`） | 走所在镜头的策略，同时用 `--smart-protect` 的静态层保护保留原像素；验收由 `static_edge` 闸门查锐度 ≥ 源片 90% 与无锯齿/格子 |

五种 `strategy` 只允许：`rife` / `decimate_then_rife` / `inplace_fill` / `static_repeat` / `noise_repeat`。

## 默认路径：先检测切点，再分段补帧

**只要做整体补帧（RIFE / `minterpolate` 这类按相邻两帧插值的方案），默认就走这一条**，别把整段一次性喂进去：

1. 用 ffmpeg 的 scene 分数**全片**检测硬切（阈值 0.2、最小间隔 6 帧，宁低勿高）；
2. 按切点把源片切成镜头段；
3. 逐镜头单独补帧，每段的目标帧数按「累计源帧数 × 倍率」四舍五入后相减（各段之和恒等于目标总帧数）；
4. 按原时间轴拼回一条。

**一次性补帧（拆帧 → 整段 RIFE → 装回）降级成「只在无硬切素材上用」**：整段就一个镜头、或只是自己看一眼观感、或素材短到没有第二个镜头。凡是「成品要进剪辑」的，一律走分段——理由在下面「硬切」那节，一句话是：非整数倍率（25 → 60 是 2.4 倍）算不出跨切帧的序号，按帧号丢帧会破坏均匀时间栅格，而跨切混合帧恰好是剪辑里最先被看见的那一帧。

一段和整条的差别只在「跑多久」，方法不变：

| 场景 | 用哪个 | 说明 |
| --- | --- | --- |
| 一段十几秒到一分钟 | 分段补帧 `scripts/rife_cutaware.py` | 一条命令跑完，切点自动检测 |
| 整条（几分钟、几千帧） | 分段补帧 + 分块串行 `scripts/rife_full.py` | 分块跑、可断点续跑、跑完自动收尾 |

整条的那条命令额外做四件事：按 20–30 秒分块**一次只跑一块**（每跑完一块把进度、每块耗时、磁盘峰值写进状态 JSON，断了再跑同一条命令就续上）；块只是记账单位，RIFE 仍按**镜头**逐个调用，跨镜头的相邻对喂不进去；全部分块完成后自动拼接编码与整条逐切点混帧自检；最后删掉中间帧。

**长片（十几分钟以上、1440p 以上）建议打开两个开关**：

- `--encode-per-chunk`：每跑完一个镜头就编码成段文件、删掉这批 PNG，最后用 concat `-c copy` 无损拼接。默认做法是把全部输出帧先落成 PNG 再统一编码——1440p 的 30 分钟补到 60 fps 是 11 万张 PNG、几百 GB；打开后磁盘峰值降到「单个镜头的帧数」，续跑粒度也从一块降到一镜。
- `--skip-static`（配合 `--static-dup 0.85`）：段内重复帧比例到阈值就不调 RIFE，直接按输出帧数均匀复制。静止图文页、定格标题卡补帧本来就不会产生新画面，跳过只省时间、不改画面。

静态判据用的是段内**重复帧比例**（与 `diagnose.py` 同一个 0.35 灰度差阈值），不是平均帧差：静止页里也可能有一个慢慢移动的小图标，平均差不等于 0，但绝大多数帧仍是同一张。

```bash
# 整条：切点检测 → 分段 → 分块串行补帧 → 拼接编码 → 逐切点自检 → 清中间帧
python scripts/rife_full.py in.mp4 out.mp4 --rife <rife-ncnn-vulkan> --out-fps 60 --chunk-seconds 25

# 一段：同一条链路的单块版本
python scripts/rife_cutaware.py in.mp4 out.mp4 --rife <rife-ncnn-vulkan> \
  --model rife-v4.6 --out-fps 60 --scene-threshold 0.2 --min-cut-gap 6
```

两个脚本的开关都从 `--help` 看得全：`--max-chunks`（这一轮跑几块，0 = 跑完）、`--plan-only`、`--encode-only`、`--verify-only`、`--keep-frames`、`--tta`（默认关，见后文）、`--crf`、`--preset`、`--audio`。

### 有字幕/UI/随机噪声时：用 `rife_smart.py --smart-protect`

纯 RIFE 是光流插值，假设每个像素都在平滑运动；两种内容会被它弄坏：**屏幕空间的静态图层**（字幕、UI 面板、LOGO）会被重采样出字形变形/发糊；**逐帧独立随机噪声**（电视雪花、闪烁、逐帧特效）没有可估计的运动，会被抹平/扭曲。检测到这类素材时用 `scripts/rife_smart.py`（在 `rife_full.py` 基础上加的，需要 `numpy` 与 `Pillow`）：

```bash
python scripts/rife_smart.py in.mp4 out.mp4 --rife <rife-ncnn-vulkan> --model rife-v4.6 \
  --out-fps 60 --crf 10 --preset medium --chunk-seconds 40 \
  --encode-per-chunk --skip-static --static-dup 0.85 \
  --smart-protect --audio copy --analysis-out analysis.json
```

它做三件事（不删源帧、不改时间轴，仍按镜头分段）：

1. **逐镜头体检**（`--plan-only` 时会先跑）：算每个镜头的噪声占比、平滑运动占比、空间高频能量等；随机噪声/闪烁主导的镜头判成 `strategy=repeat`，**不做 RIFE**，直接按 60fps 网格重复原始帧（雪花逐帧原样出现）。
2. **静态图层保护**：每个输出帧用源帧时间窗口算静态掩膜（窗口内 luma max-min < `--static-thresh`，默认 8），膨胀后这些像素（字幕/UI/LOGO/静态背景）直接从最近的原始帧拷贝，不用 RIFE 结果。
3. **噪声像素保护**：同一时间窗口里 `std > --noise-thresh-std` 且 lag-1 自相关 `< --noise-thresh-ac` 的像素（雪花/闪烁）做同样拷贝回退；只让可靠运动的像素走 RIFE。

`--protect-workers 0` 自动按 CPU 多进程做像素保护（16 核机器上 48k 帧约 30 分钟）；`--analysis-out` 输出逐镜头风险表。跑全片前建议先用 0–10 秒（淡入+字幕）和噪声段两小段小样对比源片/纯 RIFE/智能版，确认字幕字形与雪花都过关。验收除了帧数/时长/对位，还要看字幕区域锐度和噪声段的帧间模式。

**音轨跟着走，而且装完要自己量一遍。** 装帧那一步默认不碰音频，什么都不写的话成品就是哑的（这是补帧最常见的漏项，比卡顿本身更难察觉——画面对了，人和声音对不上了）。两个脚本的默认值都是 `--audio copy`：`-map 0:v:0 -map 1:a:0` + `-c:a copy`，音轨从原片原样搬过来、**不重编码**（重编码一次就多一代损失，而且没必要）。`--audio none` 才故意产出无声文件（只用自己看画面）；原片本来就没音轨时它会直接告诉你「成品也不带声音」，不会静默哑掉。装完自己算时长：视频时长按「帧数 ÷ 目标帧率」算，音频读它自己的 `duration`，两个都跟原片比，差超 1 帧（60 fps 下 16.7 ms）就当失败——分块分段拼接最容易在这里出问题，每段帧数取整会累积成越长越偏的漂移。

要证明「音画对得上」不能只看总时长：总长对得上，中间也可能逐段错开。可判定的口径是**逐切点时间偏差**——在每个切点处量出成品里「新镜头首帧」那一帧的帧号，乘 1/帧率 得它的时间戳，再与原片那一刀的时间相减；所有切点都在一帧以内才算对得上（分块拼接的有界误差是「每段边界 ≤ 半帧」，不是累加，所以切点越多也不该越偏）。

**这个 skill 是自包含的：脚本都在它自己的 `scripts/` 下，不在外面另存一份。** 以前的做法是「实现放在开发工程的工具目录、skill 正文指向它」，那样发出去的包必须连同那个工程目录才有用，装 skill 的人拿到的是一份指向不存在文件的文档。现在反过来：`scripts/` 是唯一实现，正文只引用它自己的脚本。

| 脚本 | 干什么 |
| --- | --- |
| `scripts/diagnose.py` | 判病因（`dup_ratio`、`vfr`、`recommendation`）与逐镜头策略计划 `--plan` |
| `scripts/verify_gates.py` | 四道强制验收闸门：`timeline`、`stutter`、`static_edge`、`contract` |
| `scripts/dedup_fill.py` | 方案 B：按重复帧位置原地补位，帧率不变 |
| `scripts/rife_cutaware.py` | 一段：切点检测 → 分段 → 逐段补帧 → 拼接（默认带音轨） |
| `scripts/rife_full.py` | 默认主入口：逐镜头策略（`--auto-strategy` / `--strategy-plan`）→ 原位补位/静止/噪声直出 → 分块串行 + 断点续跑 + 收尾自检 |
| `scripts/rife_smart.py` | 内容感知版：`--smart-protect` 做逐镜头体检（噪声段不插值按原帧重复）+ 输出帧静态图层/噪声像素从原帧拷贝（需 numpy/Pillow） |
| `scripts/check_full_cuts.py` | 逐切点混帧自检（整条成品用，`rife_full` 收尾会自动调它） |
| `scripts/cut_compare.py` | 交付前的切点对照图：每个硬切 ±3 帧「旧做法 \| 分段版」两列 |
| `scripts/av_check.py` | 音轨三项：在不在、是否直通、总时长差 |

依赖：Python 3.9+、`numpy` 与 `Pillow`、PATH 里的 `ffmpeg`/`ffprobe`，以及自己装的 `rife-ncnn-vulkan`（补帧模型二进制，几十 MB，不随包带）。缺 `numpy`/`Pillow` 时混帧自检会明确降级并说清少的是哪一项，不会只丢一个 `ImportError`。

## 第 0 步：先看三个数

```bash
# 帧率、总帧数、时长
ffprobe -v error -select_streams v:0 \
  -show_entries stream=r_frame_rate,avg_frame_rate,nb_frames,duration \
  -of default=nw=1 video.mp4
```

判据只有一条：`r_frame_rate`（容器认为的帧率）与 `avg_frame_rate`（实际平均帧率）**不等就按 VFR 处理**，相等才有资格谈丢帧。

要重复帧比例这类更细的数字，用本 skill 的诊断脚本（只读，输出 JSON）：

```bash
python scripts/diagnose.py video.mp4 --pretty
```

输出里的 `dup_ratio`、`vfr`、`recommendation` 就是第 2 步的分诊依据；`details` 里有 `motion`（相邻帧平均差，越小画面越静）、`dups_short_ratio`（重复帧里「夹在运动中」的比例）。

## 第 1 步：分诊表

| 病因 | 现象 | 判据 | 处置 |
| --- | --- | --- | --- |
| **VFR**（时间戳不匀） | 帧数不少、帧率却忽高忽低，慢镜头抖动 | `r_frame_rate != avg_frame_rate`，或相邻帧时间戳间隔不一致 | 先归一成 CFR，别补帧 |
| **重复帧**（掉帧/一拍二/编码器补帧） | 画面「顿」一下，逐帧看有几帧完全一样 | `dup_ratio >= 0.15`，且重复帧里 `dups_short_ratio` 不低（说明夹在运动里） | 按重复帧位置原地插帧补位 |
| **运动不连贯**（帧率低、真丢帧） | 每个帧都不同，但一步跨太大，像翻页 | `dup_ratio` 低、`motion` 高、帧率 <= 24 | 整体补帧到更高帧率 |
| 都不是 | 只是编码烂/码率低 | 上面三条都不成立 | 别修帧，去动编码参数 |

**重复帧要分清两种，这一步判错，后面全白做：**

- **夹在运动里的重复帧**（游程 1–4 帧，前后帧差很大）：这是真丢帧/一拍二，看起来卡，补位有效。
- **整段静止导致的重复帧**（游程几十上百帧）：这是定格镜头、标题卡或转场停顿，不是病。补位补不出运动，只会得到一串几乎相同的帧——**这类段落不要当主案例**，也别拿「重复帧比例降不下来」当失败。

## 第 2 步：按病因给命令

### A. VFR → 归一成恒定帧率

```bash
# 先探时间戳是否真不匀（同一秒内间隔不一致就是 VFR）
ffprobe -v error -select_streams v:0 -show_entries frame=pts_time \
  -of csv=p=0 video.mp4 | head -30

# 归一：按帧重新采样到目标帧率，时间戳转为恒定
ffmpeg -i in.mp4 -vf "fps=30:round=near" -fps_mode cfr \
  -c:v libx264 -crf 16 -preset medium -pix_fmt yuv420p out_cfr.mp4
```

`fps` 里 `round=near` 比默认更少丢帧；`-fps_mode cfr` 才是真正把时间戳写成恒定，只写 `-r` 在某些来源上仍会留下 VFR 的尾巴。

### B. 重复帧 → 原地插帧补位

```bash
# 只在这段里补，时间轴长度不变；--rife 指 rife-ncnn-vulkan 可执行文件
python scripts/dedup_fill.py seg.mp4 seg_fixed.mp4 \
  --rife /path/to/rife-ncnn-vulkan(.exe) --model rife-v4.6 --fps 25
```

它是怎么做的：按重复帧位置分组，每组只取前后两张「真帧」，交给 RIFE 在这两张之间生成「空位长度 + 2」张均匀中间帧，填回原位，其余帧原样保留。

**为什么不用 ffmpeg 的 `minterpolate` 一把梭**：`minterpolate` 按输入声明的帧率决定插几帧。用 `select` 摘掉重复帧之后，流声明的帧率还是原帧率，它判定「已经够了」而一帧都不补（实测：摘掉重复帧后跑 `minterpolate=fps=25`，重复帧数量几乎没变）。逐空位跑 RIFE 才能做到只补该补的位置。

### C. 运动不连贯 → 整体补帧

```bash
# 拆帧（PNG 无损，避免二次压缩糊掉细节）
ffmpeg -v error -i in.mp4 -vsync 0 frames/%06d.png

# 补到 2 倍帧率（-n 是「目标总帧数」，不是倍数：给 N*2）
rife-ncnn-vulkan -i frames -o interp -n <N*2> -m rife-v4.6

# 装回 2 倍帧率的视频
ffmpeg -framerate 50 -i interp/%08d.png -r 50 -fps_mode cfr \
  -c:v libx264 -crf 16 -preset medium -pix_fmt yuv420p out.mp4
```

纯 ffmpeg 也能做，慢、质量差一档、但不用装东西：

```bash
ffmpeg -i in.mp4 -vf "minterpolate=fps=50:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1" \
  -c:v libx264 -crf 16 -preset medium -pix_fmt yuv420p out.mp4
```

### 备选：帧混合 + 假运动模糊

```bash
# 复制成双倍帧率，再对相邻三帧做时间平均（权重自动归一，别自己写 scale）
ffmpeg -i in.mp4 -vf "fps=50,tmix=frames=3" -r 50 -fps_mode cfr \
  -c:v libx264 -crf 16 -preset medium -pix_fmt yuv420p out_blend.mp4
```

它让画面「顺」了，代价是每个运动物体都带一道残影。**只在没有细节可看的内容上可以接受**；画面里有文字、UI、人物轮廓时不要用。

### 硬切：成品要给剪辑用，就必须先切点分段再补帧

这是硬判据，不是优化项。**下面三条同时成立时，不许把整段一次性喂给补帧工具**：

1. 成品是**给剪辑软件 / 后期当素材**用的（不只是自己看一眼观感）；
2. 源素材里有**硬切**（两个镜头之间没有过渡帧）；
3. 你在做**整体补帧**（RIFE、`minterpolate` 这类按相邻两帧插值的方案）。

为什么不能事后补救：插值只看相邻两张源帧，硬切两侧被当成「相邻的一对」，插出来的是两张画面叠在一起。**非整数倍率时连「事后丢掉那一张」都做不到**——25 → 60 fps 是 2.4 倍，源帧不在固定输出序号上，按帧号丢会破坏 60 fps 的均匀时间栅格（丢一张就是 16.7 ms 的卡顿，等于拿鬼影换顿帧）。所以**不能靠帧号丢帧兜底，必须让补帧工具从头就看不到跨镜头的相邻对**。

做法（工具在 `scripts/rife_cutaware.py`，自动检测切点 → 按镜头切开 → 每段单独补帧 → 按原时间轴拼接）：

```bash
# 切点自己找（ffmpeg scene 分数），分段参数见 --help
python scripts/rife_cutaware.py in.mp4 out.mp4 \
  --rife <rife-ncnn-vulkan.exe> --model rife-v4.6 \
  --out-fps 60 --scene-threshold 0.2 --min-cut-gap 6
```

每段的目标帧数按「累计源帧号 × 倍率」四舍五入后相减，各段之和恒等于目标总帧数，所以整段时长与原片一致，误差只出现在段边界（≤ 半帧）。跑完它会打印切点、分段表与边界时间误差；这份输出要留着，交付时是「切在哪、每段多少帧」的唯一证据。

整数倍（2 倍、3 倍、4 倍）本可以先整段补再按序号丢；但只要成品进剪辑、素材有硬切，仍然推荐直接走分段——分段不需要知道「该丢第几帧」，切点检测换素材也不会失效。

## 判据：四个方案怎么选

| 情况 | 选 |
| --- | --- |
| VFR | CFR 归一（A）。不归一，别的都别做 |
| 重复帧多且夹在运动里 | 原地补位（B）。帧率不变、只动该动的位置，压缩友好 |
| 重复帧多但整段静止 | 不修。定格镜头本来就没有运动信息 |
| 重复帧多、整段静止，但人只要求「播放顺」 | 可以走 C（整体补帧），但这是取舍不是治病：多出来的帧一半是复制出来的静止画面，帧数翻倍，体积涨一成到两成，观感往往反而更好 |
| 每帧都不同、只是跨太大 | 整体补帧（C）。补到 2 倍帧率 |
| 有文字/UI/精细线条 | 不要用帧混合（伪影最明显），用 B 或 C |
| 要压体积、要兼容老设备 | 优先 B：输出帧率不变，体积只涨几个百分点 |

实测经验（同类竖版 1200×1500、25 fps 的手记素材）：B 能把「真正看得见的掉帧」从十几帧降到个位数，且同一帧对比里没有鬼影；C 也能降，但输出翻倍、体积涨 10% 以上；帧混合会把运动物体糊成双影。

**「修掉掉帧」与「播放变顺」是两个目标，一句话只能选一个。** 在近静止素材上（重复帧是长游程、画面本身几乎不动），C 的观感常常胜过 B：整条片子的节奏被拉齐到 2 倍帧率，而 B 只动那几个掉帧位置，播放节奏还是原帧率。代价要说清楚：多出来的帧里一大半与前一帧几乎相同（静止画面被复制两遍），帧数翻倍、解码量翻倍；体积会涨，但不是翻倍——十秒竖版素材实测 +5%~+20%，因为重复的帧编码器压得动。也就是说它没让画面多出信息，只是把播放拉齐了。反过来，要的是「这段素材掉了哪几帧、把它补回去」，仍然只有 B 是对的：帧率与帧数都不变，体积与源持平。

判断这一段该用哪个问法：**问「这段素材是不是掉了帧、掉在哪」→ B；问「这条片子播放起来顺不顺」→ C。** 两个问题都成立时，先按前者修（那是病），再按后者取舍（那是风格）。

## 参数怎么调（`-n` / `-x` / `-s` / 模型）

目录模式（`-i 帧目录 -o 输出目录`）里，真正改变结果的是 `-n`、`-x`、`-m`（模型）和输入帧本身；`-s` 只在两张图模式（`-0/-1`）有用。顺序是：先定目标帧率，再算 `-n`，最后才考虑 `-x` 和模型。

### 1. `-n`：目标**总帧数**，不是倍数

```bash
N=$(ls frames/*.png | wc -l)                 # 源帧数
# 25 → 50 fps（2 倍）
rife-ncnn-vulkan -i frames -o interp -n $((N*2)) -m rife-v4.6
# 25 → 60 fps（2.4 倍）
rife-ncnn-vulkan -i frames -o interp \
  -n $(python -c "print(round($N*60/25))") -m rife-v4.6
# 30 → 60 fps（2 倍）
rife-ncnn-vulkan -i frames -o interp -n $((N*2)) -m rife-v4.6
```

公式只有一条：**`-n = 源帧数 × 目标帧率 / 源帧率`**。不传 `-n` 时默认是 `N*2`。

**整数倍和非整数倍要分开看：**

- **整数倍**（2 倍、3 倍、4 倍）：源帧固定落在等间距的输出序号上，切换点前那一张跨切中间帧有确定序号，可以精确丢掉，时间栅格仍然均匀。
- **非整数倍**（25→60 是 2.4 倍、24→60 是 2.5 倍）：源帧落在 `round(倍数 × 源帧号)` 上，序号不等间距；按帧号丢一张会破坏目标帧率的均匀栅格，播放会顿一下。实际做法只有两条：按切换点把源切成小段、每段单独补帧再按时间拼回去；或者接受每个硬切前后 1–2 张跨切鬼影帧（约 17–33 ms）。

代价是近似线性的：在 1200×1500、`rife-v4.6`、RTX 2070 SUPER 上实测约 13–14.5 帧/秒，2 倍（500 帧输出）约 35–41 s 的 RIFE 时间，2.4 倍（600 帧）约 41–53 s，3 倍（750 帧）约 51 s，4 倍（1000 帧）约 76 s。**体积不是主要代价**：同一段素材从 2.4 倍加到 3 倍/4 倍，体积只涨 4%–7%，因为多出来的帧彼此几乎一样；真正涨的是帧数、解码量、GPU 时间和播放端兼容性。

### 2. `-x`：空间 TTA，默认关

`-x` 会把翻转/转置后的几次推理结果取平均。代价很实在：在 1200×1500 上 RIFE 阶段慢 **2.6–3.3 倍**（每秒处理帧数从约 14 掉到约 4.3）。效果却不稳定：普通帧上与不加 `-x` 的平均差只有 0.4–0.6（0–255 灰度尺度，和编码噪声同量级），锐度变化的中位数只有 +0.05%~+0.3%，而且有相当一部分帧反而更软；差异最大的帧集中在硬切/转场附近，那里变的是「两张画面叠在一起」的比例，不是真实细节。

所以：**默认不加 `-x`。** 只有单张 hero 帧或极短镜头、已确认没有跨切问题、且愿意付三倍时间时，才值得试一次并肉眼比。`-z`（时间 TTA）同理，本 skill 不给数字，开之前先量。

### 3. `-s`：只在两张图模式有意义

`-s` 是两张图模式（`-0 a.png -1 b.png -o mid.png`）下的插值时间点，0–1，默认 0.5。**目录模式里它不改变结果**：同一批帧、同一个 `-n`，带 `-s 0.25` 与不带的两组输出逐字节相同。想控制倍数只能用 `-n`，不要用 `-s`。

### 4. 模型：先 `rife-v4.6`，再按内容换

| 模型 | 适合 | 代价 / 说明 |
| --- | --- | --- |
| `rife-v4.6` | 通用：实拍、游戏录屏、三维渲染 | 默认首选；本 skill 的实测都用它 |
| `rife-anime` | 二维动画、赛璐璐、线条平涂 | 对动画线条更稳；真人/三维素材不一定更好 |
| `rife-HD` / `rife-UHD` | 高分辨率输入（HD/4K） | 更吃显存与时间；低分辨率素材上收益不明显 |
| `rife-v2`–`v4` | 旧版兼容 | 只在复现旧结果时用 |

模型选错不会报错，只会悄悄变糊或变慢；换模型后必须重新抽同一帧对比，不要只看参数说明。

### 5. 一条能直接粘的完整流程

```bash
# 1. 拆帧（PNG 无损；记下 N）
mkdir -p frames interp
ffmpeg -v error -i in.mp4 -vsync 0 frames/%06d.png
N=$(ls frames/*.png | wc -l)

# 2. 补帧：25 → 60 fps（2.4 倍；要 50 fps 就把 60 换成 50）
rife-ncnn-vulkan -i frames -o interp \
  -n $(python -c "print(round($N*60/25))") -m rife-v4.6

# 3. 装回 60 fps；crf 14 是高质量档，体积敏感就升到 18–20
ffmpeg -v error -y -framerate 60 -i interp/%08d.png \
  -vf "setpts=N/(60*TB)" -r 60 -fps_mode cfr \
  -c:v libx264 -crf 14 -preset medium -pix_fmt yuv420p out.mp4
```

切换点要处理时，**先看上面那条硬判据**：成品给剪辑用、素材有硬切、非整数倍率，这三条里中了两条就不要走下面的「补完再丢」，直接走分段补帧（`scripts/rife_cutaware.py`）。下面这套「按序号丢帧」只留给整数倍且老流程不改的场合：

```bash
# 找硬切（0.2 左右是常用阈值；宁可低一点，漏一处就是 1–2 帧鬼影）
ffmpeg -v error -i in.mp4 -vf "select='gt(scene,0.2)',metadata=print" -f null -

# 整数倍：丢掉每个切换点前生成的那一张（D 是 0 起输出序号，可多个相加）
ffmpeg -framerate 60 -i interp/%08d.png \
  -vf "select='not(eq(n\,D1)+eq(n\,D2))',setpts=N/(60*TB)" \
  -r 60 -fps_mode cfr -c:v libx264 -crf 14 -preset medium \
  -pix_fmt yuv420p out.mp4
```

非整数倍不要硬丢；要么切段补，要么接受鬼影。cut 列表要每次重跑检测，不要沿用旧列表——素材里多一处硬切，旧列表就会漏，漏掉的成本是一段 1–2 帧的双画面。检测完拿「已知的硬切位置」对一次；多报或少报都要先弄清楚再继续。

## 四道强制验收闸门（`verify_gates.py`）

成品必须跑 `scripts/verify_gates.py`，四道闸门全部 PASS 才交付：

```bash
python scripts/diagnose.py in.mp4 --plan --pretty > plan.json
python scripts/rife_full.py in.mp4 out.mp4 --rife <rife-ncnn-vulkan> \
  --out-fps 60 --strategy-plan plan.json --encode-per-chunk --max-chunks 0
python scripts/verify_gates.py --src in.mp4 --out out.mp4 --fps 60 \
  --rife <rife-ncnn-vulkan> --json gates.json
```

| 闸门 | 查什么 | 失败判据 |
| --- | --- | --- |
| `timeline` | 源片第 t 秒帧与成品同时间帧对齐 | 抽样切点 ±2 帧、开场淡入、片尾与随机点的最大偏移 > 1 输出帧或内容 MAE 超限 |
| `stutter` | 运动中卡住帧对比例（前后都在动、中间两帧几乎不变） | `out_ratio` 高于源片比例 × `--stutter-factor`；拍二片段应降到源片一半以下 |
| `static_edge` | 字幕/UI 等高对比静态区域与全局锐度、边缘锯齿/过锐 | 锐度 < 源片 × `--min-sharpness`（默认 0.9）或过度锐化/锯齿 |
| `contract` | 视频流时长对视频流时长、音频对音频时长、音频包 MD5、目标帧率、码率与体积 | 任一不通过；缺 numpy/Pillow/ffmpeg/ffprobe/RIFE 直接非零退出、写明缺什么，不静默跳过 |

四道闸门之外，交付验收还必须核查渲染机位与执行证据（见下一节「机位硬约束」），闸门全过但机位不明或在本机偷跑的成品一律不验收。

## 机位硬约束：整片补帧必须 A-AAA 执行，本机禁跑

**硬规则（不许商量）：整片补帧、长视频重编码、批量 RIFE 一律在 A-AAA（`A-AAA-202611-11`，每次以 `list_machines` 实时返回的 `deviceId` 为准）执行；本机禁止跑整片补帧。** 本机只做诊断、脚本/策略维护、短小样（几秒到十几秒的切片）验证、切点对照图与验收。

**判断分支**：

- 要交付的成片、整条视频、十几分钟以上或 1440p 以上的长片重编码 → 必须走 A-AAA（按 `aaa-visual-dispatch` 与本文件「分发给 A-AAA」派单，带上当前 `package_hash` 的分发包），本机不跑。
- 只做 `diagnose.py` 诊断、参数试验、几秒钟小样或已有测试切片 → 可以在本机跑，但不得把本机小样结果当整片成片交付。
- A-AAA 离线或不可派 → 停下告知用户并回报，不 `wake_machine`，不在本机偷偷跑整片补帧，不宣称已交付。
- 分发包 `package_hash` 与真源不一致或是旧包 → 先重打包并同步，不拿旧包上线，也不以本机代替。

**验收必须核查渲染机位/执行证据**：交付时必须能看到 A-AAA 侧的运行日志、状态 JSON（`state` 里记录的输入/输出路径与运行目录）、远端会话与设备标识，以及实际使用的分发包 `package_hash` 与本机管理面一致；只有本机产物、没有 A-AAA 执行痕迹的，按未在 A-AAA 执行处理，不验收。

**反例（都算违规）**：只写一句「A-AAA 是实际执行机」而没有本机禁令与验收核查；赶时间在本机跑整片补帧再把产物交上去；拿本机跑的小样冒充整片成片；沿用旧 `package_hash` 的包在 A-AAA 上跑；验收只看 `verify_gates.py` 全绿，不核对渲染机位、执行日志与 `package_hash`。

## 分发给 A-AAA：固定分发包与 `package_hash` 核对

A-AAA（A-AAA-202611-11）是整片补帧的唯一执行机，新方法必须随分发包送到那台电脑并按 hash 核对版本：

- **真源与打包**：分发包一律由 `python tools/build_skill_package.py` 从 `D:/heartopia-video/skills/video-jerky-repair/` 生成，产物是 `reports/metrics/video-jerky-repair-skill.zip` 与 `reports/metrics/skill-package-manifest.json`（内含 `files` 逐文件 sha256 与 `package_hash`；`package_hash = sha256(按相对路径排序的 "path\\0sha256\\n" 拼接)`）。包内不含 `__pycache__` 与 `*.pyc`。
- **固定落点**：A-AAA 解包目录固定为 `%USERPROFILE%/CindyRender/skills/video-jerky-repair/`；不要再散装或临时拼旧 `skill.zip`。
- **同步与核对步骤**：通过本机局域网 HTTP 服务（`172.26.234.212:8765`）把 zip、manifest 与一小段真实测试素材送到 A-AAA；A-AAA 下载后逐个文件核对 sha256 并重算 `package_hash`，与 manifest 的 `package_hash` 相等才解包到固定落点；随后在 A-AAA 上运行 `diagnose.py --help`（输出含 `--plan`）与 `verify_gates.py --help`，并用测试素材跑一次 `diagnose.py --plan`（或闸门小样）。同步记录写入 `reports/metrics/aaa-sync.json`，本地与远端 hash 相等且命令输出齐全才记 `status=verified`；A-AAA 离线或无法执行 PowerShell 时如实记 `status=unverified` 与原因，不得宣称已同步。
- **后续派单约定**：所有派给 A-AAA 的补帧任务一律传这个分发包与其中的 `package_hash`，并在派单消息里写明先核对 hash 再执行；不再传临时拼的 `skill.zip`。

## 参数总表（与各脚本 `--help` 双向同步）

每个脚本 `--help` 里的长选项都必须在本节出现，新增开关时同步改这里（`tests/test_skill_docs_sync.py` 自动核对）。

- `diagnose.py`：`--plan`、`--dup-thresh`、`--fps-hint`、`--pretty`、`--help`。
- `rife_full.py`：`--rife`、`--model`、`--out-fps`、`--chunk-seconds`、`--scene-threshold`、`--min-cut-gap`、`--min-segment`、`--cuts`、`--tta`、`--crf`、`--preset`、`--audio`、`--state`、`--encode-per-chunk`、`--skip-static`、`--static-dup`、`--src-decimate`、`--tmp`、`--max-chunks`、`--plan-only`、`--encode-only`、`--verify-only`、`--selftest`、`--force`、`--keep-frames`、`--crop-debug-dir`、`--auto-strategy`、`--no-auto-strategy`、`--strategy-plan`、`--fill-motion-duplicates`、`--fill-dup-thresh`、`--fill-dup-ratio`、`--fill-motion-min`、`--fill-max-run`、`--help`。
- `rife_smart.py`：在 `rife_full.py` 的选项之外还有 `--smart-protect`、`--static-thresh`、`--static-window`、`--noise-thresh-std`、`--noise-thresh-ac`、`--noise-window`、`--protect-dilate`、`--mask-scale`、`--protect-workers`、`--pixel-noise-protect`、`--fill-jump-factor`、`--fill-max-span`、`--repeat-noise-frac`、`--repeat-smooth-max`、`--repeat-lap-min`、`--analysis-out`、`--auto-strategy`、`--no-auto-strategy`、`--strategy-plan`、`--help`。
- `rife_cutaware.py`：`--rife`、`--model`、`--fps`、`--out-fps`、`--target-frames`、`--scene-threshold`、`--min-cut-gap`、`--cuts`、`--min-segment`、`--tta`、`--crf`、`--preset`、`--audio`、`--tmp`、`--json`、`--keep-frames`、`--help`。
- `dedup_fill.py`：`--rife`、`--model`、`--fps`、`--dup-thresh`、`--crf`、`--tmp`、`--help`。
- `verify_gates.py`：`--src`、`--out`、`--fps`、`--json`、`--rife`、`--max-offset`、`--mae-max`、`--stutter-factor`、`--min-sharpness`、`--max-alias-ratio`、`--max-size-ratio`、`--max-bitrate-ratio`、`--audio-tolerance`、`--help`。
- `check_full_cuts.py`：`--state`、`--out`、`--json`、`--frames-dir`、`--max-cuts`、`--write-state`、`--help`。
- `cut_compare.py`：`--orig`、`--onepass`、`--cutaware`、`--out-dir`、`--json`、`--scene-threshold`、`--min-cut-gap`、`--span`、`--lo`、`--hi`、`--label-a`、`--label-b`、`--tag`、`--help`。
- `av_check.py`：`--src`、`--out`、`--fps`、`--json`、`--state`、`--quiet`、`--help`。

## 常见踩坑

1. **跨镜头切换点补帧**：切换点前后是两张无关的画面，插值会插出「两张叠在一起」的鬼影。**成品要给剪辑用、素材又有硬切时，先按切换点切开再补，这是硬判据（见上面那节）；非整数倍率（如 25→60 的 2.4 倍）只能这么做，按帧号丢帧会抖。** 只看观感、又是整数倍时，才可以把切换点前生成的那一张中间帧丢掉。
2. **`minterpolate` 不补**：见上文 B 节。它的判断依据是流声明的帧率，不是实际的时间戳空洞。
3. **`tmix` 忘了归一**：`tmix` 的 `scale` 是**倍率**（默认 0 表示自动按权重和归一）。写 `scale=1` 等于关闭归一，输出直接过曝成一片色块。
4. **重复帧比例当唯一指标**：50 fps 成品每帧运动量只有原来一半，用同一个「相邻帧差 < 阈值算重复」的口径去量，会把正常插出来的帧也算成重复帧。要么折算到原帧率再量（`-vf fps=25` 后重量），要么看「前后有运动的重复帧」这一项。
5. **重复帧阈值一刀切**：静止镜头的压缩噪声也可能有 0.2 的平均差，阈值调太低会把静止画面判成运动。0.3–0.4 之间比较稳；判不准就把 `--dup-thresh` 调一点再跑一次诊断，看 `motion` 是否合理。
6. **在 NAS/网络盘上直接转码**：慢一个数量级还容易中断。先整条复制到本地再处理。
7. **补帧后丢音频**：过滤链默认不处理音频，`-c:a copy` 或显式重编码，否则成品是哑的。别只 remux 一遍补救——装帧时就把音轨一起 `-map` 进去（`scripts/rife_full.py` 默认这么做），并量一次视频/音频/原片三个时长的差。
8. **PNG 中间帧占空间**：一段 10 秒的 1200×1500 竖版能到几百 MB 到 1 GB，跑完记得清临时目录。

## 自检（交付前跑一遍）

```bash
# 1. 时长、帧数有没有变（补位方案应当时长不变）
ffprobe -v error -show_entries format=duration -show_entries stream=nb_frames -of default=nw=1 out.mp4

# 2. 重复帧比例
python scripts/diagnose.py out.mp4 --pretty

# 2.5 音轨在不在、音画对不对得上（补帧最容易丢的就是这个）
ffprobe -v error -show_entries stream=codec_type,codec_name,duration \
  -show_entries format=duration -of default=nw=1 out.mp4
# 视频时长 = 帧数 ÷ 帧率；它、音频 duration、原片 duration 三者相差不超过一帧（1/帧率）

# 一条命令核对：音轨存在 / 是否 -c:a copy 直通（音频包 MD5） / 总时长差
python scripts/av_check.py --src in.mp4 --out out.mp4 --fps 60

# 3. 同一时间码抠一张图，和原片并排看有没有鬼影/糊化
ffmpeg -v error -ss 3.2 -i out.mp4 -frames:v 1 -vf "crop=400:400:400:600,scale=800:-1:flags=neighbor" out.png
ffmpeg -v error -ss 3.2 -i in.mp4  -frames:v 1 -vf "crop=400:400:400:600,scale=800:-1:flags=neighbor" src.png
```

三条都过再交付：时长不变（或按方案预期变化）、`dup_ratio` 下降、放大图里文字/边缘没有双影。

### 做了分段补帧的：交付前跑切点对照图

分段补帧的成品**必须**跑这一步，它就是「跨切鬼影真的没了」的唯一证据：

```bash
python scripts/cut_compare.py \
  --orig in.mp4 --onepass out-onepass.mp4 --cutaware out-cutaware.mp4 \
  --out-dir out/cut-compare --json out/cut-compare/blend.json \
  --span 3 --label-a 一次性补帧 --label-b 分段版
```

三个输入：原片（拿来自动找硬切、取切点前后两张源帧）、旧的一次性补帧成品、分段版成品。两个成品的帧数必须相同，不同就当场停下——按不同帧号对照没有意义。

它给每处硬切出一张图：左列旧做法、右列分段版，每行是同一帧号前后各 3 帧，图内标帧号与 `ΔA`、`ΔB`（分别是「与旧镜头末帧的差」「与新镜头首帧的差」，都按两张源帧之差 D 归一，写成 `ΔA 0.02D · ΔB 1.00D` 这种形式）。

判定分两档，两个数字都要看：

- **严格混合**：`ΔA/D` 与 `ΔB/D` 同时落在 0.2–0.8，格子上标「混合」并加红框。说明这一帧被两张画面各占一半。
- **宽松（交付看这一档）**：`min(ΔA/D, ΔB/D) ≥ 0.2`，标「半混」。RIFE 生成的跨切帧常常偏向一侧（实测见过 0.52D / 0.90D），严格窗口漏得掉，这一档漏不掉。

**看什么：宽松那一档「分段版」必须 0 张。** 输出最后一行会直接给这个结论；右列出现「混合」或「半混」就是跨切保护没生效，别交付。左列（旧做法）有才是正常的——那是这个工具存在的理由。

逐张看完再交付；指标（`dup_ratio`、帧数、时长）对跨切帧完全不敏感，不看图就无法证明这件事。

## 附：诊断脚本输出的含义

```json
{"dup_ratio": 0.18, "vfr": false, "recommendation": "dedup-fill",
 "why": "...", "details": {"motion": 3.9, "dups_short_ratio": 0.54, ...}}
```

- `dup_ratio`：与前一帧几乎相同的帧占全部帧的比例
- `vfr`：时间戳是否不均匀
- `recommendation`：`cfr-normalize` / `dedup-fill` / `interpolate` / `none`，对应上面的 A/B/C/不修
- `dups_short_ratio`：重复帧里游程 <= 4 帧的比例，越高越像「真丢帧」，越低越像「定格」

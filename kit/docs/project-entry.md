# 业务项目入口模板（project-entry）

> 用法：把下面内容复制到业务项目仓库根的 `AGENTS.md`（或 `CLAUDE.md`），替换 `<项目名>` 等尖括号内容。由该项目自己的工单落地（候选 E4），不要在 `AI工作区` 仓库里直接改业务项目。

## `<项目名>` 会话开工先看

- 工作区规则（只读参照）：`{{WORKSPACE}}/AGENTS.md`
- 工作方法 PRD：`{{WORKSPACE}}/PRD/PRD-001-Cindy会话工作体系.md` §16–§19（主理会话与方案简报、拆解规则与验收分档、需求变更与对账、上下文落盘与规划准入防碎片化）
- 规划闸门 skill：`{{WORKSPACE}}/.agents/skills/plan-gate/SKILL.md`（写计划前读完，计划落本项目 `tasks/` 并过 `doc_gate`）
- 派单与验收 skill：`{{WORKSPACE}}/.agents/skills/ticket-dispatch/SKILL.md`
- 简报模板与用法：`{{WORKSPACE}}/docs/brief-template.md`、`{{WORKSPACE}}/docs/briefs.md`

## 开工先查知识库

- 全局入口 skill：`kb-context`（先读入口页，再按多维标签取卡）。
- 本域入口页：`<知识库根>/技能/<类>.md`（按域选类，如 `技能/平面.md`、`技能/文案脚本.md`、`技能/视频.md`、`技能/数据分析.md`）；总索引 `<知识库根>/知识索引.md`。
- 取卡命令（在知识库根执行）：`python 工具/find.py --标签 动作=<动作>`（先看入口页的落点与标签再组合）；Windows 控制台中文乱码时先设 `PYTHONIOENCODING=utf-8`。

## 常用 skill

- 本项目按需列真实存在的 skill 名（从 `%USERPROFILE%/.agents/skills/` 或项目 `.agents/skills/` 核对后写），只列最相关的一行清单，完整清单见已装 skill 目录。

## 历史来源

- 旧 project_id 列表（若本项目合并或冻结过旧项目）；查旧工单用 `python -m task_center --db {{WORKSPACE}}/.data/task-center.sqlite3 list_tickets --input -`（按 project_id 过滤，不写死会变的数字）。
- 权威新旧映射与文档落点：`{{WORKSPACE}}/tasks/项目文档索引.md`。

## 简报与开单

- 非平凡目标先写方案简报：`{{WORKSPACE}}/.data/untracked/briefs/<slug>/brief.md`（跨项目用绝对路径，避免落到业务项目根），并跑 `python {{WORKSPACE}}/tools/brief_gate.py <brief.md>` 退出 0 后才开单。
- 简报 §5 固定分两段：「本轮承诺包」与「候选（不建单）」。承诺包默认最多 2 个，每条写包名 / 对应结果与成功判据 / 写域 / 依赖 / 为什么不并入现有包或为什么现在做；候选只登记，不建 planned、不开单。
- 用户说「别漏了 / 记一下 / 以后做」= 记候选或并入现有包 checklist，不等于开单；只有现在 / 下一轮要做或当前目标前置才升为本轮承诺包。
- `planned` 是近期要执行的承诺包不是 backlog；开单前过四问（对应哪条成功判据与承诺包、为何不能并入同写域包、写域是否与 planned/在途重叠及串行说明、用户是否现在做），答不出不许建。
- 不确定时先读简报 / 本项目 PRD / 代码；仍不能定，用 `send_to_session` 给 owner 母会话发消息回问（写清工单号、问题、2–4 个选项与后果、已查事实/文件行、建议默认与影响），然后结束本轮；不要猜、不用同步提问卡。
- 验收与巡检除逐条 criteria 外看组合层：与现有包重复、同写域无理由并行、按截图/控件碎拆可打回或点名。

## 与本项目自身规范的关系

- 本文件、项目自己的 PRD、计划与构建说明冲突时先向母会话或用户回问，不自行裁量；构建与验收命令以本项目文档为准。
- 不改工作区规则文件，不跨项目改文件；跨项目派单的消息应带 brief 路径与 §1/§4/§5 原文、项目根与本项目 PRD/AGENTS、owner 母会话 id。

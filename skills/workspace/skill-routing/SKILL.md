---
name: skill-routing
description: 本工作区任何会话开工时、以及做到任何一个需要判断的节点时先读它（不只在写计划之前）：用 31 个节点（N01–N31）查这一步归口到哪个 skill 或哪条确定性动作；协调、执行、验收三类会话各有最小入口表；新增 skill、改路由、怀疑「装了没接」时也用它。用户说「该用哪个 skill」「这一步该谁做」「下一步怎么做」「要不要开工单」「有没有 skill 没接上」「这条消息该插进去还是排队」时使用。
---

# 节点级 skill 路由

改代码之前、派发之前、验收之前、卡住的时候——**先认出你站在哪个节点**，再看它归口到哪个 skill。没有归口表的时候，skill 读不读得到取决于运气。

## 三步

1. **认出节点。** 你现在要判断的是「这属于哪个项目」「这一步该谁做」「测试红了怎么办」——在 `nodes.md` 的 31 行里找到对应那一行。找不到说明你在做的事不属于本工作区流程，直接做，不用往下走。
2. **看归口。** `skill:名字` 就去打开那个 `SKILL.md`（`~/.agents/skills/<名>/SKILL.md` 或 `.agents/skills/<名>/SKILL.md`），**真的读完**，并在计划或回复里写一句「它改变了什么」——写不出来就是没读。`action:命令` 就把那条命令跑掉，贴输出。
3. **兜底。** 归口 skill 读不到、或读完仍给不出结论，用该行的「兜底动作」，不要自己发明方法，也不要换个名字假装用过。

## 按角色进

| 你是 | 先读 | 第一条动作 |
| --- | --- | --- |
| 协调会话 | `roles.md` §一 | `python tools/work_gate.py --list`，再决定开不开单 |
| 执行会话 | `roles.md` §二 | 取自己的 `session_id` → `bind_session` → 状态 `running` 后才动文件 |
| 验收会话 | `roles.md` §三 | 确认自己没参与过这张单，再逐条对条件跑命令 |

## 装了什么、没接什么

`installed-skills.md` 是本机全部已装 skill 的处置表：要么接到某个节点，要么写明「明确不接」并指出它属于哪个项目面。
新增一个 skill 后必须在那张表加一行并重跑校验，否则脚本会以「已装未处置」失败。
**改这张表的登记行属于 `{{WORKSPACE}}` 仓库改动，必须走 ai-workspace 工单与 `work_gate`**：在 `.worktrees/<工单号>` 的工单分支里用 `python tools/register_installed_skill.py` 校验/追加或 `--update` 更新（支持 `--dry-run` 与原子写），不要在主检出直接改或留未提交登记行。用户任务或其他会话需要登记新装 skill 时，把 skill 名与归属说明交给技能巡检 / 机制巡检开单代办；helper 不自动提交、不自动开单、不替代 `work_gate`，不改 `~/.agents/skills` 安装位。

`gaps.md` 是没有 skill 可归口的 8 个节点：兜底动作 + 这轮不新建 skill 的理由。**不要为了表好看编一个 skill 名顶上。**

## 校验

```bash
python .agents/skills/skill-routing/scripts/check_routing.py
python .agents/skills/skill-routing/scripts/test_check_routing.py
```

第一条查四件事：节点是否齐 N01–N31、归口里的 skill 名是否真在磁盘上、已装 skill 是否都有处置、角色表引用的编号是否存在。非零退出就是有问题，输出里带 `文件:行号`。
第二条是脚本自己的反例用例，四类错误各造一次，必须都失败。

## 边界

本目录只保证「每个节点有归口、归口真实存在、已装的都处置过」。它**不保证**某个会话照图索骥就把事做对了——那要靠 `verification-before-completion` 和独立验收。
本目录不放方法，方法在各 skill 里。要补方法，按 N25 走 `writing-skills`，不要往这里加长文。

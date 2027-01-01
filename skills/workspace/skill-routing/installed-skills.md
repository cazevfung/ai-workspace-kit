# 已装 skill 处置表

**处置只有两种，缺一种都算错**：`接入` 某个节点，或 `明确不接` 并写明它属于哪个项目面。
本表是反向覆盖的依据——一次「装了但没接、也没说不接」的漏项，就是一次静默失效。

## 已装清单的来源

本表不写死已装个数：这个数随本机装什么变，写死了就多一份会过期的账。要当前值就跑一次
`python .agents/skills/skill-routing/scripts/check_routing.py`，末行「N 个节点 / M 个已装 skill」里的 M 就是它。

| 来源 | 路径 |
| --- | --- |
| 本仓库 | `.agents/skills/` 下每一个带 `SKILL.md` 的目录 |
| 本机通用 | `~/.agents/skills/` 下每一个带 `SKILL.md` 的目录 |
| Cindy 托管 | 会话提示里列出的 `cindy-managed-skills`（路径随会话变化，名字固化为清单） |

处置表里另有一行是入口自身（`skill-routing`），因为脚本把入口也当成已装 skill，不处置会报 `undispositioned-skill`。托管清单的名字写在 `scripts/installed-manifest.txt`，脚本会把它们和磁盘上扫到的名字合并，所以运行目录消失后校验仍然有效。

## 处置表

| 已装 skill | 来源 | 处置 | 节点 / 项目面 | 说明 |
| --- | --- | --- | --- | --- |
| prd-authoring | 本仓库 | 接入 | N04 N05 N07 | 需求条目、验收条件、变更影响面的唯一写法出处 |
| plan-gate | 本仓库 | 接入 | N08 N10 | 规划闸门：该读的先读、该调的 skill 真调、计划过 `doc_gate` |
| pdsa-workflow | 本仓库 | 接入 | N21 | 偏差归类与暂停/返工的判断依据 |
| ticket-dispatch | 本仓库 | 接入 | N11 N13 N17 N18 | 领取、绑定、提交、验收的调用顺序与报错码 |
| shared-resource-identity | 本仓库 | 接入 | N30 | 共用可变资源的身份与占用：四类资源的身份读法、采集前后各一次、变了的作废判定、占用登记与归还清单 |
| bootstrap-workspace | 本仓库 | 明确不接 | 宿主接入面：装完把工作区加成宿主项目、开协调会话、发出第一条指令与派单调用计划 | 宿主开机与派单调用引导，不是工作区 31 个判断节点之一 |
| project-routing | 本机通用 | 接入 | N01 | 项目归属与「该不该问人」 |
| handoff-to-workspace | 本机通用 | 接入 | N01 | 用户点名「找 AI 工作区」「交给工作区」时的直接入口：只管「要不要交给工作区」，`project-routing` 管「这次属于哪个项目」 |
| planning-and-task-breakdown | 本机通用 | 接入 | N08 | 任务依赖与顺序 |
| writing-plans | 本机通用 | 接入 | N08 | 每步的完成证据、计划结构 |
| brainstorming | 本机通用 | 接入 | N09 | 目标不清、多方案难选时先问再落笔 |
| test-driven-development | 本机通用 | 接入 | N14 | 先红后绿的实现顺序 |
| executing-plans | 本机通用 | 接入 | N14 | 按计划实施时的执行步序 |
| ui-design | 本机通用 | 接入 | N14 | UI 的视觉、动效、图标与交付前自检的唯一出处 |
| systematic-debugging | 本机通用 | 接入 | N15 | 红的、行为不对时的排查顺序（原先装了没接） |
| verification-before-completion | 本机通用 | 接入 | N16 | 说「做完了」之前的取证要求 |
| code-review-and-quality | 本机通用 | 接入 | N19 | 多轴审查的维度划分 |
| requesting-code-review | 本机通用 | 接入 | N19 | 发起审查时要提供的材料 |
| receiving-code-review | 本机通用 | 接入 | N20 | 收到意见先验证再答复 |
| merge-latest-branches | 本机通用 | 接入 | N22 | 验收通过后合并的顺序与前置检查（原先装了没接） |
| writing-skills | 本机通用 | 接入 | N25 | 新建或修改 skill 的写法与验证 |
| shuo-ren-hua | 本机通用 | 接入 | N26 | 文档与回复的语言质量（原先装了没接） |
| dispatching-parallel-agents | 本机通用 | 接入 | N27 | 多个独立任务并行时的分派判据（原先装了没接） |
| subagent-driven-development | 本机通用 | 接入 | N27 | 子代理执行计划时的上下文与回收（原先装了没接） |
| resumable-implementation-contracts | 本机通用 | 接入 | N27 | 长任务断点续接的稳定任务 ID 与续跑点（原先装了没接） |
| using-git-worktrees | 本机通用 | 接入 | N28 | 开工前的隔离工作区 |
| doubt-driven-development | 本机通用 | 接入 | N19 | 高风险改动的对抗性复核，挂在审查节点下 |
| cindy-skill-creator | Cindy 托管 | 接入 | N25 | 发布到 Cindy SkillHub 时才用 |
| learn | Cindy 托管 | 接入 | N25 | 从一次任务蒸馏出可复用 skill 的流程 |
| context-engineering | 本机通用 | 明确不接 | 工具环境面：本机 agent 的上下文与规则文件配置，不属于本工作区任何一个判断节点 | 与工单流程无关，接了会误导 |
| first-principles-explain | 本机通用 | 明确不接 | 通用问答面：概念解释，且已设 `disable-model-invocation` | 不参与工程判断 |
| community_crawl | 本机通用 | 明确不接 | 社区运营项目面：多平台数据抓取（TapTap、B 站、Reddit 等） | 属于内容与运营项目的执行手段 |
| content-heat-tracker | 本机通用 | 明确不接 | 内容生产项目面：心动小镇各平台官号热度追踪表 | 业务表操作，不是本工作区判断节点 |
| kb-context | 本机通用 | 明确不接 | 内容生产项目面：心动小镇内容与个人履历的既有判断 | 动手前查旧判断用，不参与工单流程 |
| feedback-coding | 本机通用 | 明确不接 | 内容研究项目面：访谈/试玩等口述材料的编码分析 | 产出是问题点报告，不做工程交付 |
| notice-cards | 本机通用 | 明确不接 | 内容生产项目面：3:4 通知卡与图文出图 | 出图产出，不是判断节点 |
| preview-script-review | 本机通用 | 明确不接 | 内容生产项目面：版本前瞻台词脚本评审 | 专项文案评审 |
| square4 | 本机通用 | 明确不接 | 内容生产项目面：四字方图排版出图 | 出图产出 |
| video-app-links | 本机通用 | 明确不接 | 内容生产项目面：视频外链的 App/网页分流跳转 | 页面实现细节 |
| feishu-doc-publish | 本机通用 | 明确不接 | 文档发布面：往飞书放文档（新建文档、定好知识库位置、表格列宽） | 它是产出物的落地手段，只决定交出去的东西放哪，不参与工单归属、派发与验收的判断 |
| reverse-everything | 本机通用 | 明确不接 | 第三方工程面：无源码软件/游戏的逆向与解包 | 与本工作区工单流程无关 |
| reverse-engineer-anything | 本机通用 | 明确不接 | 第三方工程面：无源码软件/游戏的逆向与解包（与 `reverse-everything` 同一个面） | 与本工作区工单流程无关 |
| impeccable | 本机通用 | 接入 | N14 | 做界面前选它：层级、排版、配色、动效、可访问性；但界面上的数值仍以 `ui-design` 为准 |
| cangjie-skill | 本机通用 | 接入 | N25 | 把书、长视频、课程、培训材料蒸成可复用的 skill；它管原料与蒸馏，skill 的写法仍以 `writing-skills` 为准 |
| taptap-suite | 本机通用 | 明确不接 | TapTap 业务平台面：开发者后台资料、包体、审核、社区管理 | 平台业务，不是本工作区节点 |
| xdoa-skill | 本机通用 | 明确不接 | 公司事务面：OA、VPN、账号、会议室、审批流 | 公司行政事务 |
| cindy-plugin-creator | Cindy 托管 | 明确不接 | 工具环境面：Cindy 插件（ghost）的开发与发布 | 插件不是 skill，本工作区 30 节点无对应 |
| cindy-theme-creator | Cindy 托管 | 明确不接 | 工具环境面：Cindy 主题包与外观 | 纯外观配置 |
| cindy-task-links | 本机通用 | 明确不接 | 任务链接面：Cindy 任务 deeplink 与共享任务链接的读取和生成 | 会话链接工具，不是本工作区判断节点 |
| heartopia-community-graphics | 本机通用 | 明确不接 | 心动小镇社区图形面：社区长图、活动封面、获奖名单与活动日历 | 社区图形生产，不是本工作区判断节点 |
| pr | Cindy 托管 | 明确不接 | 代码托管面：GitHub PR 从分支到合并的流程 | 本工作区不做 push 与 PR，合并走 N22 |
| video-jerky-repair | 本机通用 | 明确不接 | 视频后期修复项目面（`D:/heartopia-video`）：卡顿/掉帧/帧率低的病因分诊与按病因选方案 | 31 个判断节点里没有视频后期修复的归口；它只在召回到「卡顿/掉帧/帧率低」这类请求时用 |
| skill-routing | 本仓库 | 接入 | N01 N02 N03 N04 N05 N06 N07 N08 N09 N10 N11 N12 N13 N14 N15 N16 N17 N18 N19 N20 N21 N22 N23 N24 N25 N26 N27 N28 N29 N30 N31 | 入口本身：所有节点的归口都要先经它查出来；它不替代任何节点的 skill |
| aaa-visual-dispatch | 本机通用 | 明确不接 | 视觉生产远程执行面：把图像/视频重活派给另一台 Windows 电脑 A-AAA | 跨机视觉任务调度，不参与工单流程 |
| ai-workspace-kit-release | 本机通用 | 明确不接 | 套件发布面（`D:/ai-workspace-kit`）：同步工作区、脱敏、升版、自检与发 GitHub Release | 发布流程，不是本工作区判断节点 |
| creator-monthly-settle | 本机通用 | 明确不接 | 内容运营业务面：心动小镇创作者月度费用决算表填写 | 业务表操作，不是本工作区判断节点 |
| feishu-document-review-comments | 本机通用 | 明确不接 | 文档协作面：飞书文档正文选区与画板文本框的局部批注写入与回读 | 文档批注手段，不参与工单流程 |
| harmony-device-verify | 本机通用 | 明确不接 | 鸿蒙客户端项目面（`D:/cindy-harmony-app`）：构建、验戳、装真机与上机验收 | 项目设备验证，不是本工作区判断节点 |
| heartopia-account-copy | 本机通用 | 明确不接 | 心动小镇运营业务面：正式服/内网测试服玩家存档复制与导号 | 业务账号操作，不是本工作区判断节点 |
| heartopia-activity-banner | 本机通用 | 明确不接 | 心动小镇运营业务面：游戏内活动 banner 与活动跳转配置 | GM 后台业务配置，不是本工作区判断节点 |
| heartopia-android-resource-extractor | 本机通用 | 明确不接 | 心动小镇包体分析面：Android APKS/AAB/APK 配置资源提取与校验 | 包体资源分析工具，不是本工作区判断节点 |
| heartopia-announcement-localization | 本机通用 | 明确不接 | 心动小镇公告业务面：公告、功能与 H5 多语言本地化协作表 | 本地化协作流程，不是本工作区判断节点 |
| heartopia-announcement-merge | 本机通用 | 明确不接 | 心动小镇公告业务面：12 语言近期版本活动公告合并与对照表 | 公告合并操作，不是本工作区判断节点 |
| heartopia-announcement-prompt | 本机通用 | 明确不接 | 心动小镇公告业务面：公告 Excel 审校与 GM 后台配置 Prompt | 公告配置准备，不是本工作区判断节点 |
| heartopia-announcement-review | 本机通用 | 明确不接 | 心动小镇公告业务面：公告草稿事实、范围与措辞审校 | 专项文案审校，不是本工作区判断节点 |
| heartopia-announcement-writing | 本机通用 | 明确不接 | 心动小镇公告业务面：维护、活动、庆典、联动、卡池公告与补偿邮件文案 | 专项文案撰写，不是本工作区判断节点 |
| heartopia-art-assets | 本机通用 | 明确不接 | 心动小镇美术素材面：从 PC 正式服/海外服/stage 包查找并导出图标、贴图等素材 | 美术素材提取，不是本工作区判断节点 |
| heartopia-bgm-scoring | 本机通用 | 明确不接 | 内容生产项目面：心动小镇前瞻视频 BGM 配乐点与 Suno prompt | 专项内容生产，不是本工作区判断节点 |
| heartopia-bot-output | 本机通用 | 明确不接 | 运营 Bot 输出面：飞书排版与本轮授权下的披露检查 | Bot 输出规范，不是本工作区判断节点 |
| heartopia-compensation-expert | 本机通用 | 明确不接 | 心动小镇客服补偿业务面：事故影响核查与补偿方案制定 | 业务补偿方案，不是本工作区判断节点 |
| heartopia-customer-service | 本机通用 | 明确不接 | 心动小镇客服业务面：客服原单、玩家往返、附件与反馈名单查询 | 客服数据查询，不是本工作区判断节点 |
| heartopia-festival-push | 本机通用 | 明确不接 | 心动小镇运营推送面：海外庆典与潮流季 XDS 精准触达推送 | 运营推送配置，不是本工作区判断节点 |
| heartopia-gacha-audit | 本机通用 | 明确不接 | 心动小镇数值核查面：玩家抽卡日志与导出配置表核对 | 业务数据审计，不是本工作区判断节点 |
| heartopia-gacha-disclosure-html | 本机通用 | 明确不接 | 心动小镇官网内容面：卡池概率公示 HTML 生成、核对与配置 | 官网概率公示，不是本工作区判断节点 |
| heartopia-gacha-probability-export | 本机通用 | 明确不接 | 心动小镇运营导出面：多语言抽卡概率工作簿生成与刷新 | 概率表导出，不是本工作区判断节点 |
| heartopia-gm-announcement-config | 本机通用 | 明确不接 | 心动小镇 GM 后台业务面：公告、列表排序、维护与闪断跑马灯配置 | GM 后台写入，不是本工作区判断节点 |
| heartopia-gm-backend | 本机通用 | 明确不接 | 心动小镇 GM 后台业务面：后台入口、区服映射、表单参数与接口检索 | GM 后台目录，不是本工作区判断节点 |
| heartopia-gm-mail-config | 本机通用 | 明确不接 | 心动小镇 GM 后台业务面：站内信与补偿邮件创建、核查、导出与误删 | GM 后台邮件操作，不是本工作区判断节点 |
| heartopia-gm-player-operations | 本机通用 | 明确不接 | 心动小镇 GM 后台业务面：玩家快照、昵称处罚、资源扣除与服务器命令 | GM 后台玩家操作，不是本工作区判断节点 |
| heartopia-item-loss-audit | 本机通用 | 明确不接 | 心动小镇玩家物品核查面：回档/崩溃物品损失与流水 Excel 导出 | 业务数据审计，不是本工作区判断节点 |
| heartopia-jira-announcement | 本机通用 | 明确不接 | 心动小镇公告业务面：Jira 版本工单筛选与闪断更新公告生成 | 公告生产流程，不是本工作区判断节点 |
| heartopia-online-issue-triage | 本机通用 | 明确不接 | 心动小镇线上问题运营面：已知问题、优化与功能看板维护 | 运营看板维护，不是本工作区判断节点 |
| heartopia-p4-assets | 本机通用 | 明确不接 | 心动小镇美术资源面：Perforce 美术库只读定位与下载 | 美术资源获取，不是本工作区判断节点 |
| heartopia-pioneer-operations | 本机通用 | 明确不接 | 心动小镇先行服运营面：先行服/新商务服导号、名单增删与资格核对 | 先行服业务操作，不是本工作区判断节点 |
| heartopia-query | 本机通用 | 明确不接 | 心动小镇查询证据面：来源选择、标识时间版本核验与补证收敛 | 业务查询证据标准，不是本工作区判断节点 |
| heartopia-recharge-miscredit-audit | 本机通用 | 明确不接 | 心动小镇充值核查面：充错角色核对、到账与消耗检查、转移判断 | 业务订单审计，不是本工作区判断节点 |
| heartopia-redemption-code-config | 本机通用 | 明确不接 | 心动小镇兑换码业务面：TapTap 建码、GM 站内信映射与码表留档 | 业务配置流程，不是本工作区判断节点 |
| heartopia-resource-extractor | 本机通用 | 明确不接 | 心动小镇包体分析面：PC 客户端资源、配置表与本地化提取 | 包体资源提取，不是本工作区判断节点 |
| heartopia-security-cheat-review | 本机通用 | 明确不接 | 心动小镇安全业务面：外挂/脚本数据特征与行为证据核查 | 安全证据复核，不是本工作区判断节点 |
| heartopia-security-mail | 本机通用 | 明确不接 | 心动小镇安全业务面：安全警告邮件文案选取与导出 | 安全邮件文案，不是本工作区判断节点 |
| heartopia-security-operations | 本机通用 | 明确不接 | 心动小镇安全业务面：违规举报分流、处置方案与台账 | 安全运营总入口，不是本工作区判断节点 |
| heartopia-security-photo-review | 本机通用 | 明确不接 | 心动小镇安全业务面：名片、头像等展示照片逐图逐局部复核 | 照片违规复核，不是本工作区判断节点 |
| heartopia-season-pack-submission | 本机通用 | 明确不接 | 心动小镇内购业务面：潮流季/庆典赛季礼包商品配置与提审 | 商业化配置，不是本工作区判断节点 |
| heartopia-script-writing | 本机通用 | 明确不接 | 内容生产项目面：心动小镇社区视频与直播台词脚本撰写 | 专项文案写作，不是本工作区判断节点 |
| heartopia-skill-agent-design | 本机通用 | 明确不接 | 心动小镇 Skill/Bot 维护面：工作指引分层、渐进加载、证据收敛与发布验收 | 业务技能维护，不是本工作区判断节点 |
| heartopia-staff-benefits | 本机通用 | 明确不接 | 心动小镇司内福利业务面：月度福利名单核对去重与 GM 邮件 | 内部福利汇总，不是本工作区判断节点 |
| heartopia-stage-gm | 本机通用 | 明确不接 | 心动小镇 stage 客户端面：编辑器内 Unity MCP GM 命令与运行时工具 | 调试环境操作，不是本工作区判断节点 |
| heartopia-store-pitch-deck | 本机通用 | 明确不接 | 心动小镇商店推荐内容面：苹果 App Store 推荐 PPT 制作与核验 | 商业材料制作，不是本工作区判断节点 |
| heartopia-theme-pose-key-visual | 本机通用 | 明确不接 | 心动小镇主视觉生成面：主题 Pose 主视觉图生成 | 图像生成产出，不是本工作区判断节点 |
| heartopia-tpose-outfit-views | 本机通用 | 明确不接 | 心动小镇角色展示面：服装穿戴效果三视图生成 | 图像生成产出，不是本工作区判断节点 |
| heartopia-ugc-operations | 本机通用 | 明确不接 | 心动小镇 UGC 运营面：玩家 UGC 删除、恢复与展示重置 | GM 后台内容操作，不是本工作区判断节点 |
| heartopia-version-announcement | 本机通用 | 明确不接 | 心动小镇公告业务面：庆典/版本公告撰写与审校 | 专项文案撰写，不是本工作区判断节点 |
| heartopia-version-content-sync | 本机通用 | 明确不接 | 心动小镇版本同步面：EP 版本重点内容同步稿与 HTML 排期 | 版本内容同步文档，不是本工作区判断节点 |
| heartopia-version-schedule | 本机通用 | 明确不接 | 心动小镇排期业务面：版本活动与卡池起止确认、发行日历与台账 | 版本排期确认，不是本工作区判断节点 |
| heartopia-weather-planning | 本机通用 | 明确不接 | 心动小镇天气规划面：围绕版本排期、活动与节日的特殊天气提案与飞书表 | 版本天气规划，不是本工作区判断节点 |
| heartopia-wechat-article | 本机通用 | 明确不接 | 心动小镇公众号业务面：公众号推文图文版卡面表 | 专项文案排版，不是本工作区判断节点 |
| heartopia-weekly-report | 本机通用 | 明确不接 | 心动小镇运营报告面：国服/海外运营周报生成 | 周报写作，不是本工作区判断节点 |
| psd-longimage-surgery | 本机通用 | 明确不接 | 内容生产项目面：现成 PSD/PSB 换色、去元素、长图切图与文字包装 | 图像后期产出，不是本工作区判断节点 |
| tapdb-data-analysis | 本机通用 | 明确不接 | TapDB 数据平台面：游戏指标、事件、分群与报表查询 | 数据平台查询，不是本工作区判断节点 |
| team-collaboration-feishu-meeting | 本机通用 | 明确不接 | 团队协作会议面：飞书会议日程、邀请、会议室预订与权限核对 | 会议协作，不是本工作区判断节点 |
| video-post-ops | 本机通用 | 明确不接 | 视频后期项目面：拼接合成、换音轨、局部模糊、压缩与快剪 | 视频后期处理，不是本工作区判断节点 |
| video-subtitle-srt | 本机通用 | 明确不接 | 视频后期项目面：字幕转写、断句、时间轴重对与压字幕 | 字幕处理，不是本工作区判断节点 |
| lan-file-drop | 本机通用 | 明确不接 | 工具环境面：本机局域网临时传文件与固定收件目录（LocalSend CLI 与 `{{WORKSPACE}}\.data\inbox`） | 文件收发工具，不参与本工作区 31 个判断节点与工单流程 |
| heartopia-video-data | 本机通用 | 明确不接 | 心动小镇运营数据查询面：抖音/快手/小红书视频与作品（PGC/UGC）数据来源、导出窗口与「最新」口径 | 业务数据查询，不是本工作区判断节点 |
| heartopia-yanyun-community-weekly | 本机通用 | 明确不接 | 心动小镇社区周报面：研运周会-社区周报更新、重点官号内容与效果 | 业务周报维护，不是本工作区判断节点 |
| video-caption-edit-jianying | 本机通用 | 明确不接 | 视频创作项目面：剪映草稿、口播精剪、开场片/PV 创作向剪辑 | 31 个判断节点里没有剪映草稿与创作向剪辑的归口；与 video-post-ops（非创作后期）、video-subtitle-srt（字幕）、video-jerky-repair（卡顿修复）相邻分工，不参与工作区 31 个判断节点 |
| music-led-opening-video | 本机通用 | 明确不接 | 内容生产/视频创作项目面：年会/晚会开场片、年度回顾短片与音乐先行的宣传成片制作 | 31 个判断节点里没有音乐先行开场片/年度短片创作的归口；不参与本工作区判断节点 |
| psd-corpus-classification | 本机通用 | 明确不接 | 内容生产/PSD 图像整理项目面：整库 PSD/PSB 只读整理归类与台账 | 31 个判断节点里没有整库 PSD/PSB 语料整理的归口；不参与本工作区判断节点 |
| heartopia-login-assist | 本机通用 | 明确不接 | 心动小镇登录业务面：平台扫码登录截图、飞书群加急与登录成功轮询 | 业务登录求助流程，不是本工作区 31 个判断节点 |
| heartopia-publish-doc | 本机通用 | 明确不接 | 心动小镇发布文案业务面：发布内容排期定位与标准《发布文案》飞书文档创建补全（项目真身 D:/quark-publisher/skills/heartopia-publish-doc） | 业务文档创建，不是本工作区 31 个判断节点 |

## 维护规则

新增一个已装 skill 后，**本表加一行**，否则 `scripts/check_routing.py` 会以「已装未处置」非零退出。
把某个 `明确不接` 改成 `接入` 时，同时更新 `nodes.md` 的归口——两处不一致时以 `nodes.md` 为准，本表只负责「有没有被处置」。

本表属于 `{{WORKSPACE}}` 仓库，**新增或修改登记行必须走 ai-workspace 工单与 `work_gate`**：在 `.worktrees/<工单号>` 的工单分支里用 `python tools/register_installed_skill.py` 校验并写入（可先 `--dry-run`，修改已有行用 `--update`），不要在主检出直接改或留未提交登记行。用户任务或其他会话需要登记新装 skill 时，把 skill 名与归属说明交给技能巡检 / 机制巡检开单代办；登记 helper 不自动提交、不自动开单、不替代 `work_gate`，也不改 `~/.agents/skills` 安装位。

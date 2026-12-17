# 本轮：同步工作区 R-032 增量并发布 0.7.1

轮次：R-027
状态：已收尾
项目：ai-workspace-kit

> 这份是**套件自己的**轮次，放在套件仓库根的 `tasks/`，不随安装包走；装出去的 `<工作区>/tasks/round.md` 是起步模板。

## 本轮目标

1. **同步**：把 `D:/AI工作区` 当前 master（R-032 已收尾，`956d7db`）相对 R-031 的增量方法（`brief_gate.py`、`docs/brief-template.md`、`docs/briefs.md`、`question_payload.py`、更新后的 `AGENTS.md` / `PRD-001` / 技能 / `dispatch_payload.py` / `start_ticket.py` 等）同步进 `kit/`、`skills/` 与 `design/`；核对 `KEEP_AS_IS` 套件独有适配没有丢。
2. **装完能核验**：套件根 `python tools/run_tests.py` 全绿、`python verify/verify_install.py` 全部通过、脱敏检查退出 0。
3. **发版准备**：把 0.7.1 打进 `dist/`、更新 `VERSION`/`ghost.json`/`CHANGELOG.md`/`README.md`/`README.en.md`，并把源码包解压到非 git 目录验证全绿；merge、push、tag 与 GitHub Release 由协调会话在验收通过后做。

## 结束条件

- `python maintainer/sync_from_origin.py --origin D:/AI工作区` 退出码 0，九项文件数都打印出来。
- `python maintainer/redact_for_public.py --check` 退出码 0。
- `python tools/run_tests.py` 末行 `结果：全部通过`，合计不少于 1247 项。
- `python verify/verify_install.py` 每一项都通过，没有非零退出。
- `python tools/pack_plugin.py` 退出码 0，`ls dist` 只有 0.7.1 的两个资产。
- `gh release view v0.7.1 --json assets --jq '.assets[].name'` 输出两行，与 `ls dist` 逐字一致。

## 不做什么

- 不改 `D:/AI工作区` 与 `D:/cindy-dashboard` 任何一个字节。
- 不改 `task_center` 的 schema 版本，不改闸门的判定逻辑。
- 不动 `v0.5.0` / `v0.5.1` / `v0.5.2` / `v0.6.0` / `v0.7.0` 已发 tag 与 Release。
- 不做陌生人真机演练与插件导入（要人点一下）。

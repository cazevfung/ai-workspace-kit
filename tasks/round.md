# 本轮：把最新工作区的方法同步进套件并发布 0.7.0

轮次：R-026
状态：已收尾
项目：ai-workspace-kit

> 这份是**套件自己的**轮次，放在套件仓库根的 `tasks/`，不随安装包走；装出去的 `<工作区>/tasks/round.md` 是起步模板。

## 本轮目标

1. **同步**：把 `D:/AI工作区` 当前 master（R-031，schema 17）的框架（`task_center` / `tools` / `tests` / `examples` / `docs` / `.githooks`）、22 个通用技能、6 个工作区技能与 17 份 PRD 同步进 `kit/`、`skills/` 与 `design/PRD/`；把 `KEEP_AS_IS` 的套件独有文件与最新工作区语义对齐。
2. **装完能核验**：装出来的工作区跑 `python tools/run_tests.py` 全绿，`python verify/verify_install.py` 全部通过。
3. **发版**：把 0.7.0 打进 `dist/`、准备 tag、推 master 与 tag、建 GitHub Release 附 `.cindy` 与源码包（源码包解压到非 git 目录也全绿），并在 `CHANGELOG.md`、`README.md`、`README.en.md` 写清这版同步了什么。

## 结束条件

- `python maintainer/sync_from_origin.py --origin D:/AI工作区` 退出码 0，九项文件数都打印出来。
- `python maintainer/redact_for_public.py --check` 退出码 0。
- `python tools/run_tests.py` 末行 `结果：全部通过`，合计不少于 1100 项。
- `python verify/verify_install.py` 每一项都通过，没有非零退出。
- `python tools/pack_plugin.py` 退出码 0，`ls dist` 只有 0.7.0 的两个资产。
- `gh release view v0.7.0 --json assets --jq '.assets[].name'` 输出两行，与 `ls dist` 逐字一致。

## 不做什么

- 不改 `D:/AI工作区` 与 `D:/cindy-dashboard` 任何一个字节。
- 不改 `task_center` 的 schema 版本，不改闸门的判定逻辑。
- 不动 `v0.5.0` / `v0.5.1` / `v0.5.2` / `v0.6.0` 已发 tag 与 Release。
- 不做陌生人真机演练与插件导入（要人点一下）。

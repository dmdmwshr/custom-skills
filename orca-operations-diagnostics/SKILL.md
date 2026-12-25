---
name: orca-operations-diagnostics
description: Orca 官方优先的使用、设置与诊断：能力在哪、命令行控制、升级变化、账号额度切换，及 Bot 聊天、事项、定时、派工回执故障。普通业务按项目技能。
metadata:
  x-custom-skill: true
  x-source-repo: dmdmwshr/custom-skills
  x-version: 2026-12-25.1
---

# Orca 官方优先：使用、设置与诊断

Orca 统一受理正式交付、协作与自动化。先查对应 Bot 原事项和未结问题，正式需求按 agent-collaboration 接入。旧自建脚本只做原契约收尾、历史核对和恢复资料。

## 先过“官方优先三问”（任何关于 Orca 的判断或设计之前；答案写出处和版本）

1. **官方有吗？** 读[官方来源](references/official-sources.md)：文档总索引 `https://orca.dev/docs/llms.txt`（每页原文：`https://orca.dev/docs/<路径>.md`，首页 `/docs/index.md`）、设置参考、命令行参考、[发布说明](https://github.com/stablyai/orca/releases)。官方页没写不等于没有：再对照软件界面说明和档案数据库的只读回读（嵌套工作进程深度只在界面里，官方设置页没写）。
2. **核版本和变化。** 对照 CLI、运行端、随版帮助和 [版本变更流程](references/version-change.md)。最近一次版本复核是 1.4.322，结论见 03-05 `docs/orca-capability-baseline.md` 第十四节，对象关系见 `docs/orca-objects.md`。在该项目运行 `python -B -X utf8 scripts/orca_version_watch.py status`，另查 `docs status` 和 `settings status`。历史阅读程度、当前抓取覆盖和完成复核分列。同版本也查文档变化。
3. **怎么控制？** 查[设置控制矩阵](references/settings-control.md)：命令行、环境变量、托管策略、文件、仅界面、未知。仅界面的由我们操作界面并回读（[做法](references/gui-and-readback.md)），扫码、验证码、授权点击才找主人。

结论写成“官方有 / 无 / 未知”之后，才决定是否自建；设计文档加一行“原生能力核对”（官方页链接 + 版本 + 结论）。

## 按问题找入口

| 问题 | 读 |
| --- | --- |
| 能力找不到、升级后变化、要不要自建 | [官方来源](references/official-sources.md) → [版本变更](references/version-change.md) → [按版本验证](references/sources.md)，只读探针 [probe.py](scripts/probe.py) |
| 设置在哪、能不能命令行改、原值怎么回读回滚 | [设置控制矩阵](references/settings-control.md)、[界面操作与回读](references/gui-and-readback.md) |
| 掌握得全不全：官方文档读了几页、设置键评估了几项、升级后有没有新页新键 | [官方来源](references/official-sources.md)“覆盖度与变化检测”、[版本变更](references/version-change.md) |
| 等官方处理的事项（议题/PR）怎么盯、有动静怎么办 | [官方来源](references/official-sources.md)“官方修复观察” |
| 多账号、自动切换、活动账号、额度读数、积分与重置券；额度怎么显示（剩余 + 下次刷新）、Claude 额度能否在 Orca 左下角显示 | [账号与额度](references/accounts-and-quota.md) |
| 项目直开、工作树地址、Bot、事项归并、会话身份与跨端接续 | [对象与身份](references/objects.md) |
| 换主、旧网关流量、遗留待办 | [主聊天](references/home-chat.md) |
| 未收到结果、额度不足、暂停或回报迟到 | [执行](references/execution.md) |
| 到点未跑、重复认领、收件异常；定时放在哪、执行端怎么写死、预检与补跑、连续失败谁来发现 | [定时](references/automations.md) |
| 历史过多、标签和归档状态不同步 | [会话治理](references/sessions.md) |
| 修复验收或版本复验 | [回归](references/regression.md) |

## 在本机 WSL 里用命令行和探针

本机 Orca 在 Windows 侧，WSL 里的 `orca` 是通向它的桥（`which orca` 指向 `/mnt/c/…/.local/bin/orca`），PATH 上没有 Linux 原生入口 `orca-ide`；要作用于 WSL 主机本身的命令（如技能薄壳检查 `skills update --all --dry-run`，桥会拒绝代查）用 `~/.orca/cli/bin/orca-ide`。
- 探针要显式指定入口，否则在 Linux 上会去找 `orca-ide` 并报“找不到 Orca”：`ORCA_CLI_COMMAND=orca python3 -B scripts/probe.py --online`（2026-12-25 实测：命令行与运行端同为 1.4.322、455 条命令、文档 75 页、最新发布 v1.4.322）。
- `orca agent models` 在 WSL 里会报 `capability_unsupported`，改用 Windows 侧 `D:\Program_Files\Orca\resources\bin\orca.exe`（经 powershell 调用）。
- **选账号等改动 Windows 主机的命令要用 Windows 侧程序**：`powershell.exe -NoProfile -Command "& 'D:\Program_Files\Orca\resources\bin\orca.exe' account select …"`；WSL 里的 `orca account select` 只改 WSL 运行时（12-16 实测），读（`account list`）两边都行。
- Windows 03-05 根为 `D:/ws/03-env/03-05-codex-env-win`，已运行 WSL 从 `/mnt/d/ws/03-env/03-05-codex-env-win` 读。原生记录、回执和状态目录均以对应主机为准。

## 边界

限定用户指定主机、版本、使用者、原事项和动作。先核最新指令、原项目唯一交接及实际成果。查询只读，诊断报告不产生改绑、发送、归档、恢复，也不产生选择账号、动用积分或重置券的授权。Orca 不可用时仍可从项目原入口继续已授权、已核无冲突的单端工作，保留断点待回填。不要把 Linux 同名系统程序当作 Orca；不直接写 Orca 数据库；不读、不抄凭据和邮箱。

## Windows 工作站的 `orca_ops`

在已部署 Windows 环境维护项目的工作站，从该项目唯一目录调用 `python -B -X utf8 scripts/orca_ops`。WSL 里的 Claude 可经现有 Windows 命令入口调用同一脚本或读本次脱敏回执。其他工作站仅在已确认本地工具后使用。从 Orca 托管账号的会话里调用前先清掉继承的 `CODEX_HOME`（`Remove-Item Env:CODEX_HOME`），否则会因读错 Codex 目录而扫描不完整。

| 子命令 | 能回答的问题 |
|---|---|
| `context 项目编号 --flow 子目录 --topic 关键词` | 哪个现行项目、规则和交接章节。子目录与关键词可省略，旧号只循已登记的合并关系。 |
| `scan --snapshot 新文件.json` | Windows 本机真实关联、缺项、受保护线程和候选。回执留本机，省略文件参数只输出概要。 |
| `compare 后.json --before 前.json` | 哪些精确地址退回默认、哪些需要核对原意。无基线不推荐迁移。 |
| `archive-review` | 哪些已结束工作线程可进一步逐条复核。不更改两端。 |

命令细节读当前版本的 `orca skills get orca-cli`、`orchestration`。授权与接力沿 agent-collaboration 和原项目规范。报告写当前可用结果、证据日期和范围、缺口与退路，并区分：已核实（本机回读）、官方文档所述、推断、未验证。不要输出整段对话、账号或未脱敏回执。

## 适用与边界（原说明）

> Orca 官方优先的使用、设置与诊断。判断 Orca 能做什么、某项设置在哪、能不能用命令行控制、升级后有什么变化、账号与额度怎么切（Codex 多账号、自动切换账号），或诊断 Bot 主聊天与专题、事项、工作区与原生线程、标签与归档、定时未认领、派工回执、暂停后续跑时使用。先读官方文档索引、设置页、命令行参考和发布说明，再核本机版本与实际状态；自建机制前先问“官方有没有”。普通业务按项目技能办理，常规派工用官方编排指南。

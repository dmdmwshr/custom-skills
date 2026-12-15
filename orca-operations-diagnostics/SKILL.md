---
name: orca-operations-diagnostics
description: 核对 Orca 实际版本、Bot 主聊天和专题、工作区与原生线程、标签及同步归档、定时未认领、派工回执和暂停后续跑。用于诊断、跨平台接续定位与换代核验。普通业务按项目技能办理，常规派工使用官方编排指南。
metadata:
  x-custom-skill: true
  x-source-repo: dmdmwshr/custom-skills
---

# Orca 使用与诊断

Orca 统一受理正式交付、协作与自动化。先查对应 Bot 原事项和未结问题，正式需求按 agent-collaboration 接入。旧自建脚本只做原契约收尾、历史核对和恢复资料。

限定用户指定主机、版本、使用者、原事项和动作。先核最新指令、原项目唯一交接及实际成果。查询只读，诊断报告不产生改绑、发送、归档或恢复授权。Orca 不可用时仍可从项目原入口继续已授权、已核无冲突的单端工作，保留断点待回填。

- 能力找不到或升级后变化，查[版本与探索](references/sources.md)及只读 [probe.py](scripts/probe.py)。
- 同名对象、跨端接续或路由不清，查[对象与身份](references/objects.md)。
- 换主、旧网关流量、遗留待办，查[主聊天](references/home-chat.md)。
- 未收到结果、额度不足、暂停或回报迟到，查[执行](references/execution.md)。
- 到点未跑、重复认领、收件异常，查[定时](references/automations.md)。
- 历史过多、标签和归档状态不同步，查[会话治理](references/sessions.md)。
- 修复验收或版本复验，查[回归](references/regression.md)。

在已部署 Windows 环境维护项目的工作站，从该项目唯一目录调用 `python -B -X utf8 scripts/orca_ops`。WSL 里的 Claude 可经现有 Windows 命令入口调用同一脚本或读本次脱敏回执。其他工作站仅在已确认本地工具后使用。不要将 Linux 同名系统程序当作 Orca。

| 子命令 | 能回答的问题 |
|---|---|
| `context 项目编号 --flow 子目录 --topic 关键词` | 哪个现行项目、规则和交接章节。子目录与关键词可省略，旧号只循已登记的合并关系。 |
| `scan --snapshot 新文件.json` | Windows 本机真实关联、缺项、受保护线程和候选。回执留本机，省略文件参数只输出概要。 |
| `compare 后.json --before 前.json` | 哪些精确地址退回默认、哪些需要核对原意。无基线不推荐迁移。 |
| `archive-review` | 哪些已结束工作线程可进一步逐条复核。不更改两端。 |

命令细节读当前版本的 orca-cli、orchestration。授权与接力沿 agent-collaboration 和原项目规范。报告当前可用结果、证据日期和范围、缺口与退路。不要输出整段对话、账号或未脱敏回执。

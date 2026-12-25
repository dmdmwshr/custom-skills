# 设置控制矩阵（精简版）

完整表（现值、出处、说明）在 03-05 项目 `docs/orca-capability-baseline.md`，随版本更新；这里只给路由。Orca 1.4.322 未见通用的 `settings` 命令（`orca agent-context --json` 的 455 条命令里没有），所以“命令行能不能改”要逐项查。

## 一、命令行能控制

| 对象 | 命令 |
| --- | --- |
| 活动账号 | `orca account list/select/rm`（`add` 要在浏览器里登录，必须主人本人）。**选账号要用 Windows 侧程序** `D:\Program_Files\Orca\resources\bin\orca.exe account select --agent codex --account system`；WSL 里的 `orca` 只改 WSL 运行时，不改 Windows 主机（12-16 实测）。`select` 的输出会列出邮箱，别贴进记录 |
| bot 智能体、模型、强度 | `orca bot set --bot <名> --agent <代理> --model <id> --effort <档>` |
| 巡视 | `orca bot look-around set …` |
| bot 记忆、新聊天 | `orca bot memory forget --fact '<整行原文>'`、`orca bot new-chat`（界面按钮 1.4.310 起去掉，改主聊天里 `/clear`） |
| bot 工具（MCP） | `orca bot tools add/rm/connect`（宿主 MCP 还要每个 bot 单独开） |
| 事项、自动化、编排 | `orca bot item …`、`orca automations …`、`orca orchestration …` |
| 插件、状态钩子 | `orca plugin …`（总开关 `plugin system on/off`）、`orca agent hooks on/off/status` |
| 项目、仓库、工作树、主机 | `orca project setup-*`、`orca repo …`、`orca worktree …`、`orca environment …`、`orca host …`、`orca pair`、`orca serve …` |
| 浏览器资料 | `orca browser identity get/set`、`orca browser tab profile …`（1.4.322 起浏览器命令归到 `orca browser` 下，旧写法仍可用） |
| 技能 | `orca skills get/list/install/update/share` |
| 档案备份 | `orca profile state exports`（列出每小时备份）；`rollback` 要先退出 Orca，整库回滚，只当灾难恢复 |

## 二、环境变量、托管策略、文件

| 项 | 途径 |
| --- | --- |
| 遥测 | 环境变量 `DO_NOT_TRACK=1` / `ORCA_TELEMETRY_DISABLED=1`（每次启动）；托管策略 `disableTelemetry`（Windows 注册表 `HKLM\SOFTWARE\Policies\StablyAI\Orca`，需管理员，写坏会锁死 Orca，不用） |
| 每个 Codex 终端独立服务 | 环境变量 `ORCA_CODEX_ISOLATE=0` |
| bot 自带技能 | 文件即配置：`<bot 家>/skills/<名>/SKILL.md`，Orca 链到 `.claude/skills`、`.agents/skills` |
| bot 的 SOUL、MEMORY | 文件；Orca 会覆盖自己写的 AGENTS.md、CLAUDE.md、bot.json |

## 三、仅界面（没有命令行等价）

自动切换账户（设置→AI 提供商账户，数据库键 `automaticAccountSwitching`，12-16 已按主人决定关）、用量上限后自动续跑、共享 Codex 历史、Claude 用量轮询、状态栏用量显示（设置→外观：“用量百分比”已用/剩余，“用量格式”文本框，数据库 `ui.usagePercentageDisplay`、`ui.statusBarUsageFormat`，12-16 已改为剩余加格式模板）、bot 关联项目与项目指令文件、嵌套工作进程深度、协调者代批权限、worker 自动释放、公开链接发布、更新行为与延迟、代理 CLI 自动更新、智能体默认参数与权限、文件夹信任、保持电脑唤醒、重置积分（Use reset）。

2026-12-16 补课新评估的仅界面设置（全量 303 键的分类在基线 `settings_review`，`settings status` 报新键）：智能体休眠（实验，关；会跳过未结算的编排派发，不开）、活动中心（开，只读）、WSL 主机与“在 WSL 里运行 Windows 盘项目的代理”（开，已登记 `wsl:ubuntu-24.04`）、工作区自动清理（设置→工作区清理，开，空转）、删工作区时连带删聊天（设置→智能体，数据库 `deleteOrcaChatsWithWorkspace`，12-16 已按主人决定关，原值开）、bot 追加消息方式 `botFollowUps=steer`、聊天空闲停止 30 分钟、重启后续做、技能共享（关）、手机配对（1 台）、搜索与 AI Vault（开）、记忆维护（总调度每天夜里重写 MEMORY.md，可撤销）。详见 03-05 `docs/orca-capability-baseline.md` 第七、十节。

做法见[界面操作与回读](gui-and-readback.md)：用 `orca computer` 操作界面并回读数据库；原值与回滚记进落地记录；扫码、验证码、授权点击才找主人。

## 四、规则

- 找不到命令不等于没有：先查官方设置页（可能慢一步）、界面、数据库回读，再下“仅界面”的结论，并写明查过哪几处。
- 升级后（版本变更流程）重核本表；“仅界面”可能变成有命令。
- 不直接写数据库；运行中的 Orca 会覆盖，也绕开确认框和联动。
- 账号、外发（公开链接、遥测、连接器）、计费（积分、重置券、强度）类设置，改动前先问主人；本技能给出的是控制途径，不是改动授权。

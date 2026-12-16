# 界面操作与回读（仅界面设置怎么改、怎么证明改了）

适用：设置只在 Orca 界面里、没有命令行等价时（见[设置控制矩阵](settings-control.md)）。2026-12-16 在 Orca 1.4.311 上实测。授权先于做法：账号、外发、计费类设置没有主人明确授权不改；扫码、验证码、登录授权点击只有主人本人能做。

## 做法（Windows，`orca computer`）

1. **先读后动**：`orca computer get-app-state --app Orca --no-screenshot --query <关键词>` 只读窗口树。每次动作前取新索引；**取状态和动作放在同一条 shell 里**，否则报 stale element frame。
2. **下拉、菜单、选项卡**：下拉和选项卡用 `perform-secondary-action --action Expand`（展开）和 `--action Select`（选择）；开关用 Toggle；数值框用 `set-value`；弹出层用 `press-key --key Escape`（合成按键，后台可用）。**菜单项和设置页左侧导航按钮用 `click --element-index`**（后台可用；菜单项不支持 `Select`，会报“不支持的模式”）。`hotkey ctrl+,` 不能打开设置页。
3. **确认框读清再点**：例如换 bot 的智能体，确认框写明“保留灵魂、记忆、自动化、连接器；不保留当前对话”，再点“切换到 Claude Code”。模型和强度另用 `orca bot set`。
4. **每个设置只动一次**，动完立刻回读；不要靠截图判断成败。
5. **用户正在操作界面时避让**，先留断点，不抢焦点；前台只短暂用在自建窗口上。

## 打开设置页并关开关（12-16 实测路径）

工具栏“账户”按钮（`Expand`）→ 菜单项“设置”（`click`）→ 左侧导航按钮（如“AI 提供商账户”，`click`）→ 开关（`Toggle`，回执写 `verified value` 才算界面已变）→ “返回应用”（`click`）把窗口还原。每一步的元素编号都要在同一条 shell 里先 `get-app-state --query <关键词>` 取新的；聊天里贴过的命令文字也会进窗口树，查询词要具体，别被聊天内容干扰。

## 改状态栏用量显示（12-16 实测，设置→外观）

路径：账户菜单 → 设置 → 左侧“外观” → “用量百分比”（单选按钮组，`Select`；已用/剩余）和“用量格式”（`编辑` 文本框，用 `set-value`，回执写 `verified value`）→ “返回应用”。占位符：`{provider} {plan} {5h} {7d} {fable} {30d} {5h.reset} {5h.resetAt} {buckets}`，`[ … ]` 里的占位符为空时整段省略（Codex 没有 5 小时窗口，所以它的整段不显示）。官方设置页没写这个格式，以界面说明为准。

注意：
- “返回应用”要按 `按钮 返回应用` 匹配；只用关键词取第一行会取到页面根区域（元素 1），点它会报 `background_unavailable`。
- 文本框下方的预览行（如“Claude · 5小时剩余 86%…”）是**示例数据**，不是实际读数；实际状态栏文本用 `get-app-state --query 后重置` 读。
- 回读：数据库 `ui` 文档的 `usagePercentageDisplay`、`statusBarUsageFormat.template`（落库约几秒内）；状态栏只显示活动 Codex 账号，Claude 在轮询关闭时没有读数（见[账号与额度](accounts-and-quota.md)）。
- 现值（12-16）：`{provider} {plan}[ · 5小时剩余 {5h}（{5h.reset}后 {5h.resetAt} 重置）][ · 周剩余 {7d}（{7d.reset}后重置）][ · Fable周剩余 {fable}（{fable.reset}后重置）]`；原值为空（默认）、百分比为“已用”。回滚：“用量百分比”选“已用”，“用量格式”点“重置”或清空。

## 不知道设置在哪一页时（12-16 实测）

别猜页面名：逐个点左侧导航（`按钮 <页名>` 精确匹配），每页用 `get-app-state --query <关键词>` 筛，同一条 shell 里连续做。例：找“删工作区连带删聊天”，“工作区清理”页只有自动清理规则，真正的开关在**设置 → 智能体**页：`切换 删除工作区时一并删除 Orca 聊天`（用 `perform-secondary-action --action Toggle`，回执写 `verified value`；同页另有“一并删除 Claude Code 和 Codex 历史记录”，原本就关）。回读数据库键 `deleteOrcaChatsWithWorkspace`；回滚：同一开关打开。

## 回读（三层证据对照）

| 层 | 读什么 | 注意 |
| --- | --- | --- |
| 命令行 | `orca bot item/…`、`orca account list --json`、`bot.json` 的 `agent`、`orca agent-context --json` | 最稳定，优先 |
| 数据库 | `C:\Users\12070\AppData\Roaming\orca\profiles\local-default\profile-state.db`：**把 `-wal`、`-shm` 一起复制到临时目录**再读（只拷 `.db` 会漏最近的写入），表 `profile_state_documents`，`domain` 为 `settings` / `bots` / `ui` 等；时间戳是毫秒，按 UTC+8 换算 | 只读；不要直接写；读完删临时目录；不要打印整份 bots 文档（含大量取消记录），只取字段 |
| 界面 | 设置页的当前状态 | 官方文档可能慢一步，三层不一致时都保留 |

**历史**：Orca 每小时在同目录保留一份 SQLite 备份（`profile-state.db.backup.<毫秒>-<id>.db`，保留 5 份）；`orca profile state exports` 列出它们。用它们能确认某项设置在哪个整点之间变过（例：活动 Codex 账号在 12-16 16:01 与 17:01 的备份之间由系统默认改为托管号）。`orca profile state rollback` 必须先退出 Orca、整库回滚，只当灾难恢复，不用来回滚单项设置。

## 记录

每项设置改动都写：原值、现值、回读方式、回滚方法。统一记在对应事项的“落地记录”文件（本次：`D:\ws\05-temp\20261216_事项67_Orca设置盘点\落地记录_原值与回滚.md`）。不另留本地备份副本；原值写进回报，源码走 git。

## 已知的坑

- 主人说“已手动切换”时先回读再信：12-16 他的切换并没有落库（设置页、`bot.json`、数据库都还是 Codex）。
- `orca bot memory forget` 要整行原文（不含行首“- ”）。
- `orca bot item set` 在评论后会报“Item changed since you looked”，重读 Version 再写。
- 在 WSL 里运行 `orca agent models` 会报 capability_unsupported，改用 Windows 侧 `orca.exe`。

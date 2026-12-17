# 账号与额度（Codex 多账号、自动切换、活动账号）

来源：官方 `/agents/codex-hot-swap`、`/agents/codex`、`/agents/usage-tracking`、`/agents/claude-code`（`https://orca.dev/docs/raw/…`）；本机回读与实操（2026-12-16，Orca 1.4.311）。读之前先做[官方优先三问](../SKILL.md)。

## 语义（官方）

- Codex 有“系统默认”（你本机 `~/.codex` 的登录）和“托管账号”（Orca 隔离家目录里的账号，添加不影响系统默认）。Claude 同理，Antigravity 例外（共享一个 `agy` 登录）。
- **活动账号**：此后新启动的会话、定时、聊天使用的账号。手动切换：新会话立即用；打开的聊天在下一条消息前移过去（正在跑的回复先跑完）；**运行中的终端留在原账号**直到重启。
- **自动切换账号**（界面里叫“自动切换账户”，测试版）：确认触限后，Orca 在当前回合结束时把可重启的 Codex 终端、工作代理和聊天移到“下一个已存账号”，聊天里显示“正在自动切换账号”。只向前换，**主账号额度恢复后不会自己切回**；已暂停的账户仍可手动切换。
- **不汇集额度**：每个账号用自己的套餐；状态栏只显示活动账号的用量。
- 账号属于运行智能体的主机（Windows、WSL、远程各自一套）；本机托管账号都在 Windows 主机（`managedHomeRuntime=host`），WSL 里没有。活动账号按运行时分别记（`activeCodexManagedAccountIdsByRuntime`：`host` 和 `wsl`）。
- 共享 Codex 历史默认开：切回系统默认时托管账号的会话历史也出现在 `~/.codex`。
- `CODEX_HOME` 包装脚本会让切换失效：Orca 在每次启动实际使用的家目录里装状态钩子，若 `codex` 包装脚本总是指向别的家，状态钩子不触发、账号切换无效。
- 重置积分（Use reset）和额外积分都是**花钱或消耗性动作**，按主人的决定用（见下）。

## 主人的决定（2026-12-16 18:15，事项 70）

1. **免费托管号**只用于紧急接手的短暂调度（额度少，只做紧急的模型切换和类似调度），另可做临时测试；不承接常规业务和定时任务（原因是额度少、模型目录不同；资料类型不构成限制，主人 2026-12-18：资料读取不设限）。
2. **活动账号用系统默认，自动切换账户已关**；“用量上限后自动续跑”没动。
3. **主账号额度恢复后自动选回，不再问**（主线换不换回 GPT 另问一次）。
4. **积分和重置券**紧急时可以用，**用之前先问主人**；不自动用。

## 本机怎么读（只读、不起模型）

| 要知道 | 做法 |
| --- | --- |
| 所有账号与各自额度 | `orca account list --json`（约 6 秒）：`codex.activeAccountId`（空=系统默认）、`rateLimits.codex`（活动账号读数）、`rateLimits.inactiveCodexAccounts[]`（其余账号，系统默认的 `accountId` 固定为 `codex-system-default`）。判读用 03-05 的 `scripts/collab_gpt_accounts.py`（纯函数，输出稳定代码和主账号积分余额，不含邮箱和编号）。**注意**：`orca account select` 的输出会列出邮箱，别把它贴进记录 |
| 主账号积分余额 | 读数里的 `extraUsage.balance`（单位 credits）；Orca 状态栏的用量按钮也显示同值。预检比对前后变化，见下 |
| 活动账号何时变的 | 档案每小时备份 `profile-state.db.backup.<毫秒>-….db`（目录 `…\Roaming\orca\profiles\local-default\`）：复制到临时目录后读 `profile_state_documents` 里 domain=`settings` 的 `activeCodexManagedAccountId`。设置里没有“自动切换历史”，所以**无法判断某次换号是自动还是手动**，只能写“某两个整点备份之间变过” |
| 自动切换是否开 | 数据库 `settings.automaticAccountSwitching`；`automaticAccountSwitchFloors.<提供商>` 按安装包代码解读为“开启或重新授权的时刻”（推断，非官方文档），开关一动各提供商都会被写成当时时间，属正常副作用 |
| 模型目录 | Windows 侧 `D:\Program_Files\Orca\resources\bin\orca.exe agent models --agent codex`（origin=probe，随活动账号变；WSL 里会报 capability_unsupported） |
| 现有 Codex 定时会落在哪 | `orca automations list --json`：`enabled`、`agentId`、`nextRunAt`；活动账号变了，这些定时就在新账号上启动 |

## 本机怎么改（有授权才做；每次先写原值）

| 动作 | 做法 | 回读 |
| --- | --- | --- |
| 选回系统默认 / 选某个托管号 | **用 Windows 侧程序**：`powershell.exe -NoProfile -Command "& 'D:\Program_Files\Orca\resources\bin\orca.exe' account select --agent codex --account system --json"`。WSL 里的 `orca account select` 只改 WSL 运行时（`wsl` 项），不改 Windows 主机（12-16 实测：从 WSL 执行后 `activeAccountId` 仍是托管号，改用 Windows 侧后才变为空） | `collab_gpt_accounts.py` 显示 `active: system` 且没有 `GPT_ACTIVE_NOT_MAIN`；数据库 `activeCodexManagedAccountId` 为空、`activeCodexManagedAccountIdsByRuntime.host` 为空 |
| 关或开自动切换账户 | 仅界面：工具栏“账户”按钮（Expand）→ 菜单项“设置”（用 `click`，`Select` 不支持）→ 左侧“AI 提供商账户”（`click`）→“自动切换账户”开关（`perform-secondary-action --action Toggle`）→“返回应用”。取状态和动作放在同一条 shell 里 | 界面 Value 读回 + 数据库 `automaticAccountSwitching`（落库约几秒内） |

## 额度怎么显示（主人 12-14：写明剩余多少、显示下次刷新时间、实时刷新）

- **汇报**一律写“哪个账号、剩余多少、下次刷新时间”，不写“已用”。
- **Codex**：Orca 状态栏原生显示，12-16 已把“用量百分比”改成“剩余”并加格式模板，现为“Codex Prolite · 周剩余 0%（5天 11小时后重置）”；只显示活动账号，其余账号读 `account list --json`。刷新周期由 Orca 决定（未核）。做法见[界面操作与回读](gui-and-readback.md)。
- **Claude**：主人 12-13 要求在 Orca 左下角原生显示——**目前未满足**，主人 12-16 选“**等官方处理后再开**”（事项 72）。现场：`claudeOAuthUsageEnabled=false`，结构化聊天没有 `ORCA_*` 状态行供数，所以 `rateLimits.claude.status=unavailable`。关轮询的原因是官方议题 #61117：Orca 读 Claude 用量时令牌可能不走 Claude Code 自己的代理路线（代理失败改走直连；WSL 账号总走应用级路线），12-16 核对仍开放、0 条评论。**#57343 不是它的修复**，是“所有主机”用量页的功能 PR（WSL 读数单独成节），只因影响 WSL 里的 Claude 额度能否原生显示才一并观察。现用 WSL 里 Claude Code 的原生读数（5 小时 / 周 / Fable 周，有效期 300 秒，过期记未知）。**怎么等**：基线 `upstream_watch` 列了这两项，每日 09:00 的自动化先跑预检（`orca_prechecks/orca_upstream_watch_precheck.py`），阶段变了或评论变多才起会话；命令 `orca_version_watch.py upstream status`。**开启条件**：(a) #61117 已关闭且原因是已修复，或维护者明确说明只走 Claude Code 的路线、失败不改走直连；(b) 装机版本含修复；(c) 修复不是“WSL 账号直接跳过读取”。满足才开（先只读核实出口，再在界面开轮询、数据库回读、与 WSL 读数对照）；条件含糊不开，交主人。不要引用日志里的“已完成”，以现场回读为准。

## 判读代码（心跳预检已接入）

| 代码 | 含义 | 处理 |
| --- | --- | --- |
| `GPT_ACTIVE_NOT_MAIN` | 活动账号是托管号：GPT 会话和定时正落在它上面。自动切换已关，所以只会是有人选的（紧急接手、临时测试） | 查事项 70 有没有开始记录：有就放行，等它用完选回；没有就问主人是不是有意的 |
| `GPT_MAIN_RECOVERED_NOT_SELECTED` | 主账号读数有效且未用尽，而活动账号仍是托管号 | **主人已授权自动选回，不再问**：Windows 侧命令选回并回读，在事项 70 记一条；另问一次主线要不要换回 GPT |
| `GPT_CREDITS_DROPPED` | 主账号额外积分比参考值少 1 积分以上（报出后保留约 2 小时；缓慢小额消耗累积到阈值才报） | 积分“用之前先问”：查事项 70 有无主人当次授权；没有就设 Needs you，建议暂停落在主账号上的非紧急 Codex 定时（暂停须主人授权） |
| `GPT_ALL_EXHAUSTED` | 主账号和所有托管号都确认用尽 | 业务实施走 Claude（读数有效时）；Claude 也不可用才记断点交额度值守；确需紧急接手调度时可临时用免费托管号做短暂调度，开始和结束都记事项 70，结束立即选回 |
| （无码）读数过期、缺项、报错 | 未知，既不是用尽也不是可用 | 刷新，退避 2→15 分钟；不当可派，也不据此弃用 |

## 额度切换要考虑的场景（摘要；完整见 03-05 `docs/collab-scenarios.md` 的 S15–S20）

1. **读数口径**：额度桥只认系统默认主账号；活动账号不是它时 `account_mismatch`，不把托管号额度并入主池；报告写“哪个账号、剩余多少、下次刷新时间”。
2. **切换即重启**：有副作用的未完成步骤先回读再续；任务键、唯一领取、授权标记不变，换账号不等于新授权。自动切换已关，“自动续跑”只在原账号恢复后续同一会话，不再有双后继风险。
3. **用途边界**：免费托管号只作紧急接手的短暂调度和临时测试，不做常规业务和定时任务（不是因为资料敏感，资料读取不设限）；模型目录与 bot 配置的不同（12-16 实测只有 luna 系），不是同能力备份，额度也不相加。
4. **花钱类**：积分、重置券紧急时可用、用前先问；周额度满按“不可派”处理，不因“积分已开”判可用；预检盯余额。平台是否在周额度用尽后自动扣积分未验证——用 `GPT_CREDITS_DROPPED` 兜底。
5. **交还**：主账号恢复后自动选回；临时占用用 Windows 侧命令选账号、用完立即选回。
6. **全断**：主账号和托管号都用尽时 GPT 系 bot 停摆，业务走 Claude，不换账号绕限额。
7. **钩子位置**：Orca 在各账号家目录分别装状态钩子，守卫的 Codex 钩子要覆盖每个托管家目录；平台层插件与账号无关，更稳。
8. **Claude 对称**：Claude 托管账号数为 0，Claude 用量轮询关；Claude 额度只认 WSL 里 Claude Code 的原生读数。将来添加 Claude 托管账号，同样要走 1–7。
9. **合规与授权**：多个账号的来源与使用是否合规由主人确认；我们不判断、不读凭据、不替他登录。

## 边界

只读判读不需要授权。动作按主人 12-16 的决定：自动选回主账号已授权；选免费号只限紧急接手和临时测试，且每次在事项 70 记开始和结束；积分和重置券用前先问；开关、新增或删除账号、其他账号类改动仍须主人明确授权。不把邮箱、账号编号、凭据写进报告或文件。

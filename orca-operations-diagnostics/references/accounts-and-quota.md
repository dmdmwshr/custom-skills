# 账号与额度（Codex 多账号、自动切换、活动账号）

来源：官方 `/agents/codex-hot-swap`、`/agents/codex`、`/agents/usage-tracking`、`/agents/claude-code`（`https://orca.dev/docs/raw/…`）；本机回读（2026-12-16，Orca 1.4.311）。读之前先做[官方优先三问](../SKILL.md)。

## 语义（官方）

- Codex 有“系统默认”（你本机 `~/.codex` 的登录）和“托管账号”（Orca 隔离家目录里的账号，添加不影响系统默认）。Claude 同理，Antigravity 例外（共享一个 `agy` 登录）。
- **活动账号**：此后新启动的会话、定时、聊天使用的账号。手动切换：新会话立即用；打开的聊天在下一条消息前移过去（正在跑的回复先跑完）；**运行中的终端留在原账号**直到重启。
- **自动切换账号**（设置里的开关，仅界面）：确认触限后，Orca 在当前回合结束时把可重启的 Codex 终端、工作代理和聊天移到“下一个已存账号”，聊天里显示“正在自动切换账号”。只向前换，**主账号额度恢复后不会自己切回**。
- **不汇集额度**：每个账号用自己的套餐；状态栏只显示活动账号的用量。
- 账号属于运行智能体的主机（Windows、WSL、远程各自一套）；本机托管账号都在 Windows 主机（`managedHomeRuntime=host`），WSL 里没有。
- 共享 Codex 历史默认开：切回系统默认时托管账号的会话历史也出现在 `~/.codex`。
- `CODEX_HOME` 包装脚本会让切换失效：Orca 在每次启动实际使用的家目录里装状态钩子，若 `codex` 包装脚本总是指向别的家，状态钩子不触发、账号切换无效。
- 重置积分（Use reset）和额外积分都是**花钱或消耗性动作**，只在主人当次授权才用。

## 本机怎么读（只读、不起模型）

| 要知道 | 做法 |
| --- | --- |
| 所有账号与各自额度 | `orca account list --json`（约 6 秒）：`codex.activeAccountId`（空=系统默认）、`rateLimits.codex`（活动账号读数）、`rateLimits.inactiveCodexAccounts[]`（其余账号，系统默认的 `accountId` 固定为 `codex-system-default`）。判读用 03-05 的 `scripts/collab_gpt_accounts.py`（纯函数，输出稳定代码，不含邮箱和编号） |
| 活动账号何时变的 | 档案每小时备份 `profile-state.db.backup.<毫秒>-….db`（目录 `…\Roaming\orca\profiles\local-default\`）：复制到临时目录后读 `profile_state_documents` 里 domain=`settings` 的 `activeCodexManagedAccountId`。设置里没有“自动切换历史”，所以**无法判断某次换号是自动还是手动**，只能写“某两个整点备份之间变过” |
| 自动切换是否开 | 数据库 `settings.automaticAccountSwitching`；`automaticAccountSwitchFloors.codex` 按安装包代码解读为“开启或重新授权的时刻”，早于它的触限记录不触发切换（推断，非官方文档） |
| 模型目录 | Windows 侧 `D:\Program_Files\Orca\resources\bin\orca.exe agent models --agent codex`（origin=probe，随活动账号变；WSL 里会报 capability_unsupported） |
| 现有 Codex 定时会落在哪 | `orca automations list --json`：`enabled`、`agentId`、`nextRunAt`；活动账号变了，这些定时就在新账号上启动 |

## 判读代码（心跳预检已接入）

| 代码 | 含义 | 处理 |
| --- | --- | --- |
| `GPT_ACTIVE_NOT_MAIN` | 活动账号是托管号：GPT 会话和定时正落在它上面 | 免费号的数据边界与模型目录见场景 S17；问主人口径（事项 70），不替他选账号 |
| `GPT_MAIN_RECOVERED_NOT_SELECTED` | 主账号读数有效且未用尽，而活动账号仍是托管号 | 主人授权后 `orca account select --agent codex --account system`，用 `account list --json` 回读；同时问“主线换不换回 GPT” |
| `GPT_ALL_EXHAUSTED` | 主账号和所有托管号都确认用尽 | 业务实施走 Claude（读数有效时）；Claude 也不可用才记断点交额度值守 |
| （无码）读数过期、缺项、报错 | 未知，既不是用尽也不是可用 | 刷新，退避 2→15 分钟；不当可派，也不据此弃用 |

## 额度切换要考虑的场景（摘要；完整见 03-05 `docs/collab-scenarios.md` 的 S15–S20）

1. **读数口径**：额度桥只认系统默认主账号；活动账号不是它时 `account_mismatch`，不把托管号额度并入主池；报告写“哪个账号、剩余多少、下次刷新时间”。
2. **切换即重启**：有副作用的未完成步骤先回读再续；任务键、唯一领取、授权标记不变，换账号不等于新授权；“自动续跑”与“自动切换”同开时，核同一执行只有一个后继。
3. **数据边界**：免费托管号按“免费入口”处理，只做非敏感任务；它的模型目录与 bot 配置的不同（12-16 实测只有 luna 系），不是同能力备份，额度也不相加；涉敏 bot 和涉敏定时不应落到免费号。
4. **花钱类**：积分、重置券不自动动用；周额度满按“不可派”处理，不因“积分已开”判可用。
5. **交还**：主账号恢复后要有人选回（预检提醒），否则新会话仍在托管号上。
6. **全断**：主账号和托管号都用尽时 GPT 系 bot 停摆，业务走 Claude，不换账号绕限额。
7. **钩子位置**：Orca 在各账号家目录分别装状态钩子，守卫的 Codex 钩子要覆盖每个托管家目录；平台层插件与账号无关，更稳。
8. **Claude 对称**：Claude 托管账号数为 0，Claude 用量轮询关；Claude 额度只认 WSL 里 Claude Code 的原生读数。将来添加 Claude 托管账号，同样要走 1–7。
9. **合规与授权**：多个账号的来源与使用是否合规由主人确认；我们不判断、不读凭据、不替他登录。

## 边界

只读判读；选择账号、关闭自动切换、动用积分都要主人明确授权（自动切换开关只能在界面里改）。不把邮箱、账号编号、凭据写进报告或文件。

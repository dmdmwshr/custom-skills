---
name: quota-handoff
description: 总调度新派发、换模型、续办前核对 Claude 与 GPT 额度（含 GPT 多账号：系统默认主账号、托管免费号、活动账号、自动切换），以及收到额度拒绝后对账并接力时使用。只读额度入口、判定口径、接力步骤、主线所在那一家额度尽时的处理、主账号恢复后的交还。额度细则以唯一协作规则为准。
metadata:
  x-custom-skill: true
  x-source-repo: dmdmwshr/custom-skills
  x-bot-skill: dispatch
  x-version: 2026-12-16.2
---

# 额度核对与接力

完整条款只在 `/srv/work/claude-codex/协作能力与通道.md` 的“持续执行、监督与额度续办”和其中“Claude 额度采集”维护；本技能只给操作入口和提醒，冲突时以该文件为准。Orca 账号与额度的机制先读官方页和技能 `orca-operations-diagnostics` 的 `references/accounts-and-quota.md`，不凭记忆。

## 读额度（只读）
- Claude：确认 WSL 已在运行且为同一 Max 账户后，只用  
  `echo '{}' | /usr/bin/python3 -B /mnt/d/ws/03-env/03-05-codex-env-win/scripts/claude_gateway/wsl_worker.py quota`  
  读脱敏的套餐、`extraEnabled`、`observedAt` 与 `five_hour`/`seven_day`/`fable_week`。Windows 合并视图用 `orca_quota_watch.py quota-sources`；18787 网关与 WSL 直读是同一额度的两个入口，只对账不相加。
- 有效期 300 秒；过期、缺项、账户不符一律记“未知”，既不算可派，也不能直接弃用 Claude。需要时刷新并退避（不早于 2 分钟，翻倍到 15 分钟封顶）。
- 禁止：推理探针、热切、绕费用限制。WSL 没在运行就是来源不可用，不去唤醒它。
- GPT：守卫状态里的 `q_g`（心跳同步）**只代表系统默认主账号**。要看全部账号：`python3 -B /mnt/d/ws/03-env/03-05-codex-env-win/scripts/collab_gpt_accounts.py`（只读，约 6 秒，输出稳定代码和计数，不含邮箱和编号）。
- 汇报额度一律写：哪个账号、**剩余**多少、**下次刷新时间**（不是“已用”）。

## 派发前
新派发、模型切换、续办前先读上面的额度；新增已授权业务实施优先委派 Claude，沿项目现有合法入口执行。**GPT 任务还要看活动账号**：`GPT_ACTIVE_NOT_MAIN` 表示 GPT 会话和定时现在落在托管账号上，涉敏任务（案卷、微信记录、凭据、业务原件、个人信息）不派 GPT，改走 Claude 或等主人定口径（03-05 `docs/collab-scenarios.md` S17，事项 70）。

## GPT 多账号（S15–S20）
- **账号与口径**：系统默认 = 付费主账号；托管账号 = Orca 隔离家目录里的个人账号（本机 3 个，全是免费计划）。活动账号决定此后新会话、定时、聊天用哪个；运行中的终端留在原账号。额度不汇集，各算各的。
- **免费托管号**按“免费入口”处理：只做非敏感任务；模型目录与 bot 配置的不同（12-16 实测只有 luna 系，没有 gpt-6.2-sol、gpt-6.3-astra），不是同能力备份，不并入主池额度。
- **自动切换**（界面开关，现为开）只“向前”换到下一个已存账号，且设置里没有切换历史；**主账号额度恢复后不会自己切回**。恢复后要主人确认，再用 `orca account select --agent codex --account system` 选回并用 `orca account list --json` 回读；同时问“主线换不换回 GPT”。
- **切换即重启**：有副作用的未完成步骤先回读再续；任务键、唯一领取、授权标记不变，换账号不等于新授权；“自动续跑”与“自动切换”同开时，先核同一执行只有一个后继。
- **花钱类**：积分、重置券只在主人当次授权才用；GPT 周额度满按“不可派”，不因“积分已开”判可用。
- **全断**（`GPT_ALL_EXHAUSTED`）：GPT 系 bot 停摆，业务走 Claude（读数有效时），Claude 也不可用才记断点交额度值守。读数缺项、过期、报错一律是未知，不当用尽也不当可用。
- **不做**：选择账号、关自动切换、动用积分、读凭据——都要主人明确授权（自动切换开关只能在界面里改）。

## 收到可核验的额度拒绝后
1. 先核清原执行已终止、无并发，别让两个执行同时写同一份文件。
2. 对账产物、已发动作和未知结果；结果未知的写入先回读，不重放。
3. 需求仍有效时，由主责从原断点接力（Claude 尽→GPT；GPT 尽→Claude，先核 Claude 适用账户、套餐和当前授权；GPT 一侧还要核活动账号与数据边界）。
4. 切换前核对原会话的 Orca 自动续跑预约，获授权后取消同一执行的预约并回读。
5. 所有适用入口都不可核实时，登记断点交原额度值守复查，不硬派。
6. 额度恢复且授权允许后，新任务恢复优先 Claude。

## 主线所在那一家额度尽（S6）
心跳预检读 `bot.json` 的 `agent`：主线是 codex 就看 GPT，是 claude 就看 Claude；那一家不可用才记 `MAIN_LINE_DOWN`，由主人决定是否让架构聊天代班。主线是 Claude 时，GPT 用尽只记 `GPT_NOT_OK`，表示 GPT 系 bot 停摆，不触发接管；GPT 恢复后要问主人是否把主线换回，并核活动账号是否已选回主账号（`GPT_MAIN_RECOVERED_NOT_SELECTED`）。

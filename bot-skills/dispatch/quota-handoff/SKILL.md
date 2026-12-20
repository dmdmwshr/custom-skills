---
name: quota-handoff
description: 总调度新派发、换模型、续办前核对 Claude 与 GPT 额度（含 GPT 多账号：系统默认主账号、托管免费号、活动账号、自动切换、积分），以及收到额度拒绝后对账并接力时使用。只读额度入口、判定口径、接力步骤、主线所在那一家额度尽时的处理、主账号恢复后的自动选回、积分用前先问。额度细则以唯一协作规则为准。
metadata:
  x-custom-skill: true
  x-source-repo: dmdmwshr/custom-skills
  x-bot-skill: dispatch
  x-version: 2026-12-20.1
---

# 额度核对与接力

完整条款只在 `/srv/work/claude-codex/协作能力与通道.md` 的“持续执行、监督与额度续办”和其中“Claude 额度采集”维护；本技能只给操作入口和提醒，冲突时以该文件为准。Orca 账号与额度的机制先读官方页和技能 `orca-operations-diagnostics` 的 `references/accounts-and-quota.md`，不凭记忆。

## 核当前额度

- Windows 在 03-05 项目根运行 `python -B scripts/orca_quota_sample.py --ensure`，只查用量并刷新本机读数。核实际执行主机、代理、账号、套餐、五小时、周、模型专项、额外计费关闭和时间。`--read --automation-status` 只读定时状态，`--read --automation-default <编号>` 只生成参数。账户切换、额外付费和在途交接须分别核原授权。
- Claude：确认 WSL 已在运行且为同一 Max 账户后，只用  
  `echo '{}' | /usr/bin/python3 -B /mnt/d/ws/03-env/03-05-codex-env-win/scripts/claude_gateway/wsl_worker.py quota`  
  读脱敏的套餐、`extraEnabled`、`observedAt` 与 `five_hour`/`seven_day`/`fable_week`。Windows 合并视图用 `orca_quota_watch.py quota-sources`；18787 网关与 WSL 直读是同一额度的两个入口，只对账不相加。
- 有效期 300 秒；过期、缺项、账户不符一律记“未知”，既不算可派，也不能直接弃用 Claude。需要时刷新并退避（不早于 2 分钟，翻倍到 15 分钟封顶）。
- 禁止：推理探针、热切、绕费用限制。WSL 没在运行就是来源不可用，不去唤醒它。
- GPT 按执行主机读 `orca account list --json` 和 `scripts/collab_gpt_accounts.py`，系统默认主账号与托管号分开。报告不抄账号明细。
- 汇报额度一律写：哪个账号、**剩余**多少、**下次刷新时间**（不是“已用”）。Orca 状态栏里 Codex 已按这个口径显示（只显示活动账号）；**Claude 在 Orca 左下角没有读数**（用量轮询关闭；主人 12-16 选“等官方处理议题 #61117 后再开”，见 `orca-operations-diagnostics` 的 accounts-and-quota 与事项 72），所以 Claude 额度只引用上面的 WSL 原生读数，不要说“Orca 里已显示”。

## 派发前
新派、切换与续办先读上面的额度，按 agent-collaboration 的非定时默认及可调度协作分档选择。`quota-sources --plan` 先核能力、工具、写入、上下文、可靠性、强度和独验资格，合格后再按免费及每日共享、专属赠金、已批低价预算、主力套餐排序。核全笔消耗、原子预留与现金隔离。只读计划和 `--dispatch` 查询都不提供派发许可。核 03-05 `scripts/orca_automation_bindings.json` 中的完整 ID、routing.tiers、resources 和 oneoffs。自动化最高 Sol，缺额只报，勿换端、另建或按旧 Astra 分档续办。

## GPT 多账号（原事项 70 已归入 83，以下沿当时的适用授权）
- **账号与口径**：系统默认 = 付费主账号；托管账号 = Orca 隔离家目录里的个人账号（12-16 本机 3 个，全是免费计划）。活动账号影响后续启动，实际回合另核；运行中的终端留在原账号。额度不汇集，各算各的。
- 12-16 活动账号为系统默认，自动换号关，自动续跑开。每次重查。313 起逐终端触限，后台压缩也可能计量。切换需另核实际回合、授权与原写者。
- **免费托管号**只用于**紧急接手的短暂调度**（只做紧急的模型切换和类似调度）和**临时测试**；不做常规业务和定时任务（原因是额度少、模型不全，不是资料敏感：资料读取不设限，主人 2026-12-18）。模型目录与 bot 配置的不同（12-16 实测只有 luna 系，没有 gpt-6.2-sol、gpt-6.3-astra），不是同能力备份，不并入主池额度。占用前在当前承接事项 记目的和预计时长，用完立即选回系统默认并回读，再记结束。
- **选账号的命令要用 Windows 侧程序**：`powershell.exe -NoProfile -Command "& 'D:\Program_Files\Orca\resources\bin\orca.exe' account select --agent codex --account system --json"`。WSL 里的 `orca account select` 只改 WSL 运行时，不改 Windows 主机。回读用 `collab_gpt_accounts.py`（`active: system`、无 `GPT_ACTIVE_NOT_MAIN`）。`select` 的输出会列出邮箱，别贴进记录。
- **主账号恢复后自动选回，不再问**：预检出 `GPT_MAIN_RECOVERED_NOT_SELECTED` 时直接选回并回读，在当前承接事项记一条（时间、剩余、下次刷新）；同时问一次“主线换不换回 GPT”（事项 69），这不属于自动选回。
- **花钱类** 积分、重置券用前先问。GPT 周限时调度和只读定时的特定放行不扩展至独验或运维收信。按 verify-and-rework 核未参与的执行者。
- **全断** 读数完整且所有适用入口确实不可用，保留断点交原流程复查。读数过期、缺项或冲突均按未知。
- **不做**：开或关自动切换、新增或删除账号、读凭据——都要主人明确授权（自动切换开关只能在界面里改）。

## 收到可核验的额度拒绝后
1. 先核清原执行已终止、无并发，别让两个执行同时写同一份文件。
2. 对账产物、已发动作和未知结果；结果未知的写入先回读，不重放。
3. 按 03-05 `docs/orca-objects.md` 核授权代次、操作号、需求版本、原派发、原生回合与所有后继。315 的 usageLimitContinue、continueAt 或 resetsAt 及 10 分钟展示宽限均不能证明原预约撤销。
4. 切换前核同根后继、原生队列、原预约取消或消费凭证。只在授权范围取消本次专属预约并回读。状态不清就保留断点。
5. 所有适用入口都不可核实时，登记断点交原额度值守复查，不硬派。
6. 需求仍有效、旧执行停写且费用和授权已核，才按原断点接力。Claude 已核周限等适用拒绝后可由 GPT 接续，反向先核 Claude。WSL 项目经已运行配对端在原目录工作，原执行停止前不另写。

## 主线所在那一家额度尽（S6）
旧心跳和它的专用看门已停。主线职责、机器人默认与实际回合分别核验。某端触限不会自动转移主责，不据此接管聊天或改绑定时。

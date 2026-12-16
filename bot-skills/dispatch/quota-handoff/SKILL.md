---
name: quota-handoff
description: 总调度新派发、换模型、续办前核对 Claude 与 GPT 额度，以及收到额度拒绝后对账并接力时使用。只读额度入口、判定口径、接力步骤和主线所在那一家额度尽时的处理。额度细则以唯一协作规则为准。
metadata:
  x-custom-skill: true
  x-source-repo: dmdmwshr/custom-skills
  x-bot-skill: dispatch
  x-version: 2026-12-16.1
---

# 额度核对与接力

完整条款只在 `/srv/work/claude-codex/协作能力与通道.md` 的“持续执行、监督与额度续办”和其中“Claude 额度采集”维护；本技能只给操作入口和提醒，冲突时以该文件为准。

## 读额度（只读）
- Claude：确认 WSL 已在运行且为同一 Max 账户后，只用  
  `echo '{}' | /usr/bin/python3 -B /mnt/d/ws/03-env/03-05-codex-env-win/scripts/claude_gateway/wsl_worker.py quota`  
  读脱敏的套餐、`extraEnabled`、`observedAt` 与 `five_hour`/`seven_day`/`fable_week`。Windows 合并视图用 `orca_quota_watch.py quota-sources`；18787 网关与 WSL 直读是同一额度的两个入口，只对账不相加。
- 有效期 300 秒；过期、缺项、账户不符一律记“未知”，既不算可派，也不能直接弃用 Claude。需要时刷新并退避（不早于 2 分钟，翻倍到 15 分钟封顶）。
- 禁止：推理探针、热切、绕费用限制。WSL 没在运行就是来源不可用，不去唤醒它。
- GPT 额度读守卫状态里的 `q_g`（心跳同步）；显示额度要写明剩余多少和下次刷新时间。

## 派发前
新派发、模型切换、续办前先读上面的额度；新增已授权业务实施优先委派 Claude，沿项目现有合法入口执行。

## 收到可核验的额度拒绝后
1. 先核清原执行已终止、无并发，别让两个执行同时写同一份文件。
2. 对账产物、已发动作和未知结果；结果未知的写入先回读，不重放。
3. 需求仍有效时，由主责从原断点接力（Claude 尽→GPT；GPT 尽→Claude，先核 Claude 适用账户、套餐和当前授权）。
4. 切换前核对原会话的 Orca 自动续跑预约，获授权后取消同一执行的预约并回读。
5. 所有适用入口都不可核实时，登记断点交原额度值守复查，不硬派。
6. 额度恢复且授权允许后，新任务恢复优先 Claude。

## 主线所在那一家额度尽（S6）
心跳预检读 `bot.json` 的 `agent`：主线是 codex 就看 GPT，是 claude 就看 Claude；那一家不可用才记 `MAIN_LINE_DOWN`，由主人决定是否让架构聊天代班。主线是 Claude 时，GPT 用尽只记 `GPT_NOT_OK`，表示 GPT 系 bot 停摆，不触发接管；GPT 恢复后要问主人是否把主线换回。

---
name: dispatch-brief
description: 总调度向专项 bot 或工作代理交办事项、写任务书、给原主责转达主人追加要求时使用。给出派发前三查一搜（事项、工作区与代理、链接归属、会话检索）和架构归属核对（碰全局规范与协作架构的先通知架构会话）、必填要素、授权边界与守卫标记、验收与提交要求、交办命令和交办后的跟进动作。简单问题自己直接答，不用它。
metadata:
  x-custom-skill: true
  x-source-repo: dmdmwshr/custom-skills
  x-bot-skill: dispatch
  x-version: 2026-12-25.1
---

# 交办任务书

分派表和“一件事只有一个主责”以 SOUL.md 为准；这里只管怎么交、交什么、交完怎么跟。

## 交办前先核（只读）：三查一搜，再核架构归属、主责与项目
1. 查事项：`orca bot item list`（不在该 bot 自己的聊天里时加 `--bot 总调度`；要看已关闭的加 `--all`，一次一页，翻页用它打印的 `--cursor`）。这件事是否已有事项；有就接续，不新建、不重派。
2. 查工作区与代理：`orca worktree ps --since 7d`。该项目是否已有在途工作区或工作代理；有就给它发消息，不起第二个。`orca agent read` 的输出没有 `state` 一律按“未知”，不当成“已完成”。
3. 查链接归属：任务带 PR 或议题链接时，`orca reference find <完整链接或 STA-1234 这类议题号>`（裸数字不认）。它只读已存的关联证据，从不发消息、不分配归属；`linked: true` 才算有代理接了这件事，`linked: false` 只说明工作区在、归属未知。
4. 搜原话与旧结论：要回读主人原话、旧决定或别的会话说过什么时，先 `orca search "<原句或几个关键词>" --scope conversation --json`（可加 `--agent claude|codex`、`--since <带时区的 ISO 时间>`、`--sort newest`），从命中里取 `structuredSession.sessionId`，再 `orca agent read orca_session_id:<它> --limit 20` 读原会话。搜之前看一眼 `orca search --index-status --json`：`enabled=false` 就报“检索未开”，只能 grep 兜底；`phase` 不是 `current`（在重建）就加 `--fresh`，结果可能不全。搜不到才说“没找到记录”，不说“没有记录”。索引只管本机、不含工具输出。
5. 核架构归属（主人 2026-12-18 定，不绕过架构会话）：这件事是否碰全局规范与协作架构——全局规则、各 bot 角色规则与 SOUL、协作技能、钩子、派发闸门与策略、会话治理与归档清理机制、定时与自动化的架构面（SOUL 分派表有专门一行）？碰到就**先**发消息给架构会话，再派工：`orca orchestration send --to bot:总调度 --chat 178a084a-c786-4b36-aee9-b9606a940cc2 --type question --subject '<一句话概括>' --body-file <文件>`，正文带主人原话；设计与落地归它，主人入口、事项登记、汇报归主线，事项里写明这唯一主责。事项状态不会自动送达：换主责、改范围、停工都要另发消息。拿不准算不算就当作算，问一句；纯业务实施、运行环境、账户计费不碰架构面的不用问。你自己就是架构会话时跳过这条。
6. 核主责：`orca bot list`，主责 bot 是否在线；GPT 系 bot 额度用尽时先看 `orca bot chats`，改派要先核 Claude 额度（见 quota-handoff 技能）。非紧急的事不要为了交办去唤醒额度已尽的 bot，登记到恢复后的提醒里。
7. 动项目前先读该项目目录里的 `AGENTS.md` 和 `PROJECT_HANDOFF.md`；项目沿用本机原目录，不新建副本。

## 任务书必填要素（缺一项就补，不凭印象写）
- **事项概括**：一句话说清这件事是什么；要求对方回信也带一句话概括。
- **主人原话**：原文照录；主人追加或纠正的要求发给原主责，不另起一单。
- **目标与范围**：具体到目录、文件或对象；写明“只读”还是“可改”。
- **授权边界**：能做什么、不能做什么。对第三方外发（邮件、消息、公开发布）、不可恢复删除、真实交易、写生产环境默认不授权，要用必须写明主人哪句话授权了什么、到何时。资料读取不设限（主人 2026-12-18）：案卷、微信记录、凭据、业务原件、个人信息可交给任何已授权入口的平台和模型（含免费模型、云 OCR、远端 AI）按任务读取处理，不因“敏感”回避或换入口；任务书和汇报里不抄身份证、银行卡、完整凭据等明细，那是整洁要求，不是读取限制。定时任务（Orca 自动化）的任务书就是当次授权，其定义内的读、写、修改、删除都要做，只报告的按只报告执行，不擅自扩写或限缩任务书。
- **验收标准**：对方怎样算做完；修复类还要写“复发场景逐项已覆盖/未覆盖”（见 verify-and-rework 技能）。
- **提交与回报**：稳定阶段成果通过验收后当次提交到该项目 git，只提交本次文件，由主责实施方提交；项目不在 git 里的，在交接文档记明原因和摘要。改前把原值写进回报，源码走 git，不另留本地备份副本。
- **回信**：用 `orca orchestration reply` 回；区分已发送、已执行、已返回、已核验，没做到的如实写。

## 守卫标记（授权边界那一行）
- 有明确授权时写 `[collab-auth ex=user kinds=push,slack exp=+2h]`：`ex` 只能是 `user`（主人明确要求）或 `skill`（Skill 已授权）；`kinds` 必须是明确类别（slack、mail、gh、push、delete、automation、account，不收 `*`）；`exp` 必填且不超过 7 天；不合格的标记一律当没有授权。授权内放行，授权外按守卫判。
- 要让这个工作代理会话真拦（而不是只观察）加 `[collab-enforce]`，只收紧不放宽。
- 任务书用 `--body-file` 或 `--spec-file` 传文件，不要把长文内联进命令行；正文写目标和验收，不必写命令样例。

## 交办命令（说明较长先写成文件）

按 03-05 `docs/orca-objects.md` 核环境、Bot ID、原聊天、事项 uid、版本与主责。直开项目不等于已经建项，不拿终端句柄或聊天号作 link。归并保留各原号、待答、实物、原派发及预约。reassign、link 不能代替归并。交办前按 quota-handoff 核模型与额度，自动化最高 Sol，不能套用普通工作代理的模型。
- 交给 bot：`orca orchestration send --to bot:<名称> --type handoff --subject '<事项概括>' --body-file <文件>`；只提问用 `--type question`。
- 起工作代理（本机）：`orca orchestration worker-start --environment local --worktree "<原 address.worktree>" --agent <已核执行端> --model <该端可用模型> --effort <该档已核强度> --item <事项号> --spec-file <文件>`；不把 Claude 型号填给 Codex。
- 配对 WSL 项目：`worker-start --on "Ubuntu-24.04 (WSL)" --agent claude`，指定该环境现有工作区；此时不带 `--item`，派发一次后按派发标识 `orca bot item link <n> dispatch:<id>` 关联。
- 按 runId、taskId、dispatchId、worker 会话和实际回合核执行。失败先查 failedStage 和原请求号，未知先回读。查询用 show/read，不用 send。
- 追加或返工给本批次自己起过、已结束或已关闭的工作代理：`orca orchestration send --to dispatch:<id> --subject '<任务标题>' --body-file <文件>`（默认类型，不用 `question`），Orca 原地续或重开原对话，不另起第二个；只有协调该批次的聊天能发，报 `consumer_fenced` 才另起工作代理；不把它改绑到别的事项。运行中要打断当前回合才加 `--interrupt`。独立验收、明确重新开始、并行工作仍各起新代理（以本机 `orca skills get orchestration` 为准）。

## 交办后的跟进（同一回合做完）
1. 本方仍在执行用 In progress，确实只等外部条件才用 Waiting 并写明条件与提醒。先 show 取当前版本，修改带 `--expected-version`。
2. 建一次性到期提醒：`orca automations create --bot 总调度 --name '<等什么>' --once --by <ISO 时间，带时区> --item <n> --runs-in new --prompt '<到期核对什么>'`。查询类约 15 分钟，实施类约 30 分钟。提醒用新会话，不钉在可能忙或被关的聊天上。
3. 回信先到先核结果，只有经核属于本次且不再需要的专属提醒才按授权撤销并回读。保留定时、历史与未清预约。
4. 到期没回：先回读对方聊天和现场实际状态。仍在办就续一次提醒；停住、额度中断或报错就记断点并告诉主人；不重复派发。
5. 要主人本人操作（扫码、验证码、点授权）时事项设 Needs you，写清在哪里做、做什么。
6. 派出后按原交办等待方式跟进。任务书明确要求等待时遵守，避免重复查询。

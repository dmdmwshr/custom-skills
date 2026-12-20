# 身份对账

按稳定标识关联，名称只帮助定位。限定主机与使用者，检查分页、截断和不可达范围。

| 问题 | 读取与核对 |
|---|---|
| 在哪办 | 项目总表的编号、别名、主机、唯一目录、项目规则及交接。Orca 的 project list 用 sourceRepoIds 对 worktree ps 的 repoId，再对物理路径和主机。工作区可共享目录，文件夹工作区不能仅看 worktree list。 |
| 谁负责 | bot list 取 ID 和暂停态。按 ID 查 bot chats --all，按使用者分主聊天、专题、关闭历史。机器人工作区可能只指向角色目录，不能推定负责项目。 |
| 实际由谁执行 | agent show / read 对照同一 Orca 会话和原生运行记录。保存配置、原生线程链、本轮提供方、模型、账号范围和计费池分开。链上多条绑定未核当前值时保留全部候选。 |
| 哪项交付 | 事项按 Bot 和编号或唯一标识定位，保留版本、待决问题、原聊天、未结回执。批次、任务、依赖、派发尝试、工作代理、原生回合、实物逐项关联。 |
| 能否继续 | 先取用户最新指令、原始断点、成果摘要、未知动作、停写和预约证据。未读消息、派发成功或聊天空闲都不能补全这些证据。 |

从官方 [Bot 文档](https://github.com/stablyai/orca/blob/main/docs/site/content/docs/bots/index.mdx) 起查，命令参数以所选版本帮助为准。输出仅保留诊断所需字段。

## 1.4.315 定位与归属

本机实读、随版帮助和标签源码分别见 Windows 03-05 `docs/orca-objects.md`。以下为查找顺序，涉及修改的命令只说明对象范围。

1. `host list --include-wsl` 查环境 ID。`local` 相对调用端，另对 `identity.executionHostId` 和 `runtimeId`。项目用 projectId、sourceRepoIds、repoId，`project setups` 看每台主机的 setup ID 与目录。关联跨机文件夹不复制文件。`repo hide/unhide` 改可见性，移除主机设置和清理磁盘另核。
2. 直开项目用 `worktree current/show`，原样保留 `address.environment` 和 `address.worktree`。同路径不同实例用 `identity:<identity.key>`，文件夹用 `folder:<folderId>`。`--no-parent` 只断父子。文件夹 rm 保留目录，Git 工作树 rm 可停会话并部分失败。清理前先 `workspace cleanup preview/report`。普通项目聊天不会自动成为 Bot 事项，按规则登记原话、交原 Bot 查重。
3. `terminal list --include-visual-layouts` 中的 term_… 句柄只在对应运行实例有效，以 tabId、leafId 对 paneKey，重连后查 `terminal show/read/wait`。终端关闭会停进程，聊天没有终端句柄。按[会话治理](sessions.md)另核标签、原生历史和归档。
4. `bot list` 与 `bot chats --all` 核机器人 ID、使用者、主聊天和专题。315 文件夹的 id、keys、folded 只管本机分组，删除分组保留成员和聊天。删除 Bot 可能牵连聊天、群组和工作区。换代理可保留主聊天，需复核实际线程、回合及旧绑定。
5. 事项 uid 为主键，number 按电脑，另核 owner_bot_id、chat_id、version。`bot item list --all` 翻页，`show <n> --after <eventId>` 读增量，修改用最新 `--expected-version`。`link` 支持 dispatch:ctx_…、自动化、拉取请求、网址和文件。聊天或终端不能直接当链接，不为补链重派。进行中、外部等待、需用户决定、完成和取消分列，重开前核新指令和活动。
6. 本机帮助未列 item merge。归并按最新需求与完成条件核唯一主项，保留原号、证据、未结问答、派发、预约和回报去向，回读主项后再按授权处理原项。reassign 只换负责人，link 只关联。例如原 70 已并入 83，不重开旧项。
7. [执行](execution.md)按 runId → taskId → dispatchId → worker 会话 → 原生 turn。另按 [自动化](automations.md) 的 automationId → 单次运行 UUID → 预检及回复。两类运行号不可互代。代理 ID、模型、强度按执行主机的 `agent models`、派发 configured/runtime 与真实回合核对，账号与额度见[续办](accounts-and-quota.md)。技能按来源、版本、适用端、安装路径、摘要和新进程逐层验收。

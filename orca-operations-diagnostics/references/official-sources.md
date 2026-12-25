# 官方来源（先读这里，再下结论）

以官方为准，本机回读为证。引用时写“页面 + 版本 + 日期”。取官方页只发通用客户端名，不带账号、令牌、项目名或本机路径。

## 文档站

| 要查什么 | 页面（`https://orca.dev/docs` + 路径；原文版 `https://orca.dev/docs/<路径>.md`，首页 `/docs/index.md`） |
| --- | --- |
| **总索引（机器可读，75 页）** | `/llms.txt`（先看它，别凭记忆猜页面） |
| 设置参考 | `/settings`（官方页比软件界面慢一步，嵌套工作进程深度等项只在界面里） |
| 命令行 | `/cli/reference`、`/cli/overview`、`/cli/skills`；本机以 `orca agent-context --json`、`orca <命令> --help`、`orca skills get orca-cli` 为准 |
| 多账号与额度 | `/agents/codex-hot-swap`、`/agents/codex`、`/agents/usage-tracking`、`/agents/claude-code` |
| 机器人 | `/bots`、`/bots/connectors`、`/bots/security`、`/bots/import`、`/bots/use-cases` |
| 自动化与编排 | `/cli/automations`、`/cli/orchestration` |
| 插件与钩子 | `/plugins/overview`、`/plugins/publish`、`/plugins/catalogs`、`/agents/hooks-memory` |
| 托管策略与遥测 | `/managed-configuration`（键只有 5 个）、`/telemetry` |
| 安装与更新 | `/install`（更新行为 Off / Check / Install，更新延迟） |
| WSL、远程、手机 | `/wsl-hosts`、`/remote-servers`、`/ssh`、`/mobile` |
| 排障 | `/troubleshooting`、`/github-errors` |

取法：`curl -sS https://orca.dev/docs/llms.txt`；`curl -sS https://orca.dev/docs/settings.md`。检索时先 grep 关键词再读相关段，不整页塞进上下文。官方文档站的源文件也在仓库 `docs/site/content/docs/**.mdx`（主分支，可能比已装版新；已装版以 `skills get` 为准）。

## 覆盖度与变化检测（让“掌握”可检查）

2026-12-16 补课前核对：官方 75 页里本会话只取过约四分之一，没有页面变化检测。现在基线文件（03-05 `docs/orca-baseline.json`）记每页“阅读状态 + 内容指纹”和每个设置键的分类：

| 命令（`python3 -B /mnt/d/ws/03-env/03-05-codex-env-win/scripts/orca_version_watch.py …`） | 作用 |
| --- | --- |
| `docs status` | 抓 `llms.txt` 和各原文页，对照基线，报 `coverage`（full / part / skim / unread）、`changed`、`new`、`absent_from_index`、`unreviewed`、`unreachable`；联网只读，只带通用客户端名 |
| `docs mark KEY full --reviewed SNAPSHOT --note 依据` | 仅审阅授权内按实际阅读程度登记，新增页先逐页标记 |
| `docs accept-changed --reviewed SNAPSHOT --note 依据` | 全部审完才确认索引和已有页。缺页、抓取不全、快照变化均保留，不能据此删页 |
| `settings status` | 从档案数据库复制副本只读，报设置键总数、分类（m 已在矩阵 / n 本轮评估 / i 无关）和 `new`、`removed`；值不落文件 |
| `settings accept <m\|n\|i> <键>[,<键>]`（或 `--map 文件`） | 评估新键后登记分类 |

读法：状态是会话自评，不是独立验收；指纹只证明“页面没变”，不证明“读懂了”。2026-12-16 夜现状：75 页**全部 full**（晚间第一版是 26 / 17 / 32 / 0，夜间把后 49 页整页读完，笔记在架构基线第十三节）；303 键 = m 38 / n 81 / i 184。以后只要 `docs status` 报 `changed` 或 `new`，按[版本流程](version-change.md)核完整快照与授权再登记；官方技能参考页（`orca skills get orca-cli --reference …`、`orchestration` 的参考页）随版本现取，不进指纹，升级后重读。已通读：`orca-cli` 主技能、`automations`、`bots`、`orchestration` 全部；只看过标题：browser / composio / google-setup / plugins / slack-cards / bot-import（任务触发时再读）。

## 更新说明（发布说明）与议题

| 来源 | 说明 |
| --- | --- |
| 发布说明 `https://github.com/stablyai/orca/releases` | 每版有“New in this release”摘要和“What’s Changed”逐条 PR；几乎每天一个补丁版；安卓端另有 `android-v*` 预发布，别当桌面版。公开接口 `https://api.github.com/repos/stablyai/orca/releases`，不用登录 |
| 本机筛选工具 | `python3 -B /mnt/d/ws/03-env/03-05-codex-env-win/scripts/orca_version_watch.py digest [--from X] [--to Y]`：把版本之间的更新摘要和与我们相关的条目（账号、bot、自动化、编排、命令行、插件钩子、策略遥测、设置）筛出来，去掉贡献者名字和链接 |
| 议题与维护者回复 `https://github.com/stablyai/orca/issues` | 已用：#57681（固定聊天里的定时静默失败；已入观察）、#27148（定时失败告警；已入观察）、#56311（Ask 模式下定时回合卡在批准框）、#49802（发布冲刺现场报告）、#45607、#67403。只当旁证，结论仍要本机回读 |
| 社区经验 | 用来提示风险和做法，不当事实；写明出处并本机验证后才进规则 |

## 本机取证（官方说“应该如何”，本机回读说“实际如何”）

| 证据 | 取法 | 注意 |
| --- | --- | --- |
| 版本 | `orca --version`；`orca status --json` 的 `result.runtime.appVersion` | 命令行版本与运行中的应用版本可不同，分列 |
| 命令清单 | `orca agent-context --json`（1.4.322 实读 455 条） | 没有 `settings` 命令；用 probe.py 保存前后快照比较 |
| 设置现值与历史 | Orca 档案数据库只读回读，见[界面操作与回读](gui-and-readback.md) | 不直接写；每小时一份备份可看某项设置在哪个小时变的 |
| 账号与额度 | `orca account list --json` | 见[账号与额度](accounts-and-quota.md) |
| 模型目录 | Windows 侧 `orca agent models --agent codex`（WSL 里会报 capability_unsupported） | 随活动账号变化 |

## 官方修复观察（等官方处理的事项，2026-12-16 起）

基线 `orca-baseline.json` 的 `upstream_watch.items` 记要盯的官方议题/PR（类型、盯它的原因、阶段、评论数）。命令（`python3 -B /mnt/d/ws/03-env/03-05-codex-env-win/scripts/orca_version_watch.py …`，WSL 里加 `ORCA_CLI_COMMAND=orca`）：

| 命令 | 作用 |
| --- | --- |
| `upstream status` | 联网读公开接口，报每项阶段（`open` / `closed:原因` / `merged` / `released:版本` / `installed:版本`）、评论数、是否有动静 |
| `upstream add N --kind issue\|pr --why '…'` | 加观察项，记当前阶段；`--why` 必写一句“盯它的原因” |
| `upstream accept N[,N]` / `upstream remove N` | 处理完记入基线 / 删除 |

唤醒靠每日自动化的预检（`scripts/orca_prechecks/orca_upstream_watch_precheck.py`，没动静退出 1、不起模型）。当前观察 4 项：#61117（Claude 用量轮询的出口议题）、#57343（“所有主机”用量页的功能 PR，**不是**前者的修复）、#57681（固定聊天里的定时失败无兜底）、#27148（定时失败告警的功能请求）；事项 72 Waiting（等 #61117）。

## 规则

- 引用官方议题或 PR 之前读原文，写一句定性（议题 / 功能 PR / 修复 PR / 关联但不修复）；不凭标题联想。给主人做选择题时，选项里的外部引用同样先核。2026-12-16 把 PR #57343 误称“修复 PR”就是没读正文（正文写明不关闭相关议题）。
- 官方文档、软件界面说明、数据库回读三者不一致时，三层证据都保留，以界面行为 + 回读为实际，向官方议题反馈由主人决定。
- 任何“Orca 没有 X”的结论，必须写明查过哪几处（索引、设置页、命令清单、发布说明）；只查一处不能下“没有”。

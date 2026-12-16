# 触发与认领

用 automations list 找到精确 ID，逐条 show 确认启停、主机、时区、周期、预检、会话模式、精确地址、执行设置和结果目标。再以 runs --id 查指定周期，不能拿最近一次成功替代。一次提醒、周期任务和事件分别识别。未列出的字段记未知。

预定时刻 → 触发记录 → 预检 → 投递 → 原生会话与回合 → 同一业务周期唯一认领 → 实际动作 → 目标回读 → 结果送达。逐段指出证据和首个缺口。手动 run 可能跳过预检，不用它验证定时。取消运行记录也不证明实际进程停止。

暂停后保留常规定时与原断点，仅在授权内处理该事项的专属预约。迟到触发只观察。身份缺失、同周期已有认领、效果未知均不能补跑。接力时查原预约、原生队列与业务水位，再核新负责人和授权。

## 位置、执行端、预检、补跑与失败看门（12-16 夜整页学习后补；依据见架构基线第十三节 13.2、13.6）

先读官方：`orca skills get orca-cli --reference references/automations.md` 与 `/cli/automations`；以下是本机架构的做法和已核事实。

- **位置**：周期自动化一律 `--runs-in new`，不用 `chat`、`chat:<id>`——指定聊天停住或关了，这次运行就失败，Orca 不改道也不告警（官方议题 #57681 开着；本机 12-16 心跳固定在聊天里时有 3 次 “message removed from the Chat before it was sent”）。一次性提醒默认 `--runs-in new`，结果要回某个聊天用 `--results-to`。从非 Home 聊天里建的等待，不写 `--runs-in` 会在建它的那个聊天里跑；要新会话就显式写 `--runs-in new`。
- **执行端**：bot 的自动化默认随 bot 的智能体变（12-22 主线换回 GPT 时，没写死的也会跟着换）。周期的写死：`orca automations edit <id> --agent claude --model claude-sonnet-5-5 --effort medium`（官方：`--agent/--model/--effort` 配 `--runs-in new`；`--agent bot` 回到随 bot）。**不要说“bot 自动化不能固定执行端”**，那是错的。
- **预检**：只对定时触发生效，退出 0 才起会话，其他退出码、出错、超时都跳过并记 `skipped_precheck`；手动 `automations run` 和“立即运行”故意绕过预检，所以手动试跑只能验证会话，不能验证预检逻辑。cron 写法见官方页（RRULE 不认 `INTERVAL`/`COUNT`，“每 20 分钟”写 `*/20 * * * *`）。
- **补跑**：`--missed-run-grace-minutes N`，策略 `run_once_within_grace`——错过后在宽限内只补一次，不是每个错过的点都补；本机多数 720 分钟。周期预检类不用调；一次性提醒按“晚到可接受多久”设。
- **一次性提醒的生命周期**：到点启动后，会话结束时 Orca 会自动把这条提醒连运行记录一起删掉（12-16 22:20 的 97730cf6 实测：22:20:06 起会话，22:22:49 前已从 `automations list` 消失，`runs --id` 返回 “Automation not found”）。所以回读它跑没跑、跑成没，不能靠运行记录，要靠它自己留下的东西（事项评论、业务产物、所属聊天）；**失败的一次性提醒会不会也被删，尚无现场证据**（第一个样本预计是 12-18 12:10 的 5d7e595a）。停用或启用用 `orca automations edit <编号> --disabled|--enabled`（保留运行记录）；`remove` 才会连记录一起删。
- **事件触发**：要“某件事发生时”做事，先跑 `orca automations trigger-options --bot <名称>`，按官方列出的事件选（列表随连接器和 Orca 更新变化，每次建之前都重看），不自建轮询、不另起定时去查；列表里没有合适的事件，就说明并提议最接近的事件或定时。
- **运行记录**：`orca automations runs --limit 100 [--cursor …] --json` 批量读；状态：终态 `completed`、`dispatch_failed`、`skipped_precheck`（预检没放行）、`skipped_missed`（错过且超出补跑宽限）、`skipped_unavailable`（没有可用执行端）、`skipped_needs_interactive_auth`（需要人工登录），进行中 `pending`、`dispatching`、`dispatched`（取自 1.4.311 安装包，官方文档没写，升级后要重核）；Orca 把连续同因的跳过合并成一条并更新 `lastOccurrenceAt`；每个自动化只留最近约 100 条。判断“有没有人没发现的失败”要按自动化分组看连续 `dispatch_failed`，别只看最近一次。截至 12-16 夜（12-12 起）读到的 370 条里 295 条被预检跳过、57 条完成、18 条失败，其中“额度值守”连续 10 次约 5 小时没有任何告警；数字会随新运行增加、旧记录被清理而变，要用时重算。
- **告警**：官方没有（议题 #27148 开着）。现有专用看门：心跳 `collab_heartbeat_watch_precheck.py`、“迁移 T*”`orca_watchdog.py`；其余全部自动化由“全局定时看门”（每小时 7、37 分，预检 `orca_automation_health_precheck.py`）管：高频周期任务连续 3 次失败，低频任务（间隔 ≥ 12 小时，或每天只被放行一次的）和一次性提醒 1 次失败就记事项告警；“起不来”（执行端不可用、需要人工登录）一条就报；脚本不认识的运行状态单独报一次；被预检跳过的和进行中的不计，旧失败过期不重复报。看门自己异常时看事项 77 的评论和它的运行记录；一次性提醒失败后若被 Orca 删掉，看门看不到（见上一条）。
- **他人的自动化**：只出审计清单交主责，不改。

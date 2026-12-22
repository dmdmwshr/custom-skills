# 同目标写入保护（write_guard）

T07 目标锁合同在本技能的落地：所有真实写点（夜间绑定与检查点、接件附包、统一水位、镜像、飞书写入）在产生实际副作用前，先过同一个模块 `scripts/write_guard.py`。CLI 和直接调用走同一入口，不是外包装。

## 合同

- **目标键**：`kind:part/part`，同一真实对象所有入口派生同一个键，与日期无关（`nightly-lane:<通道>`、`waterline:case-waterline`、`case:<项目号>`、`source-batch:<批次>`、`mirror:baseline`、`feishu-ledger:<表>/<键>` 等）。
- **锁**：多目标按键排序取内核文件锁（POSIX `flock` / Windows `msvcrt`），一直持有到真实回读并提交结果；任一目标取不到则释放已取的，拒绝 `TARGET_BUSY`。另有 `.hold` 标记文件（O_EXCL）补跨端：实测 WSL `flock` 与 Windows `msvcrt.locking` 对同一 `/mnt/d` 文件**互不排斥**，对方主机持有的标记一律按 `TARGET_BUSY` 拒绝，直到对方释放，或用 `write-guard release-hold` 带停写证明清除。
- **持久意图**：每目标一份 jsonl（`<业务根>/运行记录/写入保护/`，逐条 fsync，末行撕裂忽略），写前记 `intent` 与预期摘要（replace/append/file），写后读回记 `final`。进程崩溃后意图留在 pending：跨日、同目标的下一个写入方先拒绝 `ORIGINAL_EFFECT_UNKNOWN`，只读对账（`write-guard reconcile`）核到原动作效果并证明原写入方已停写后才放行。
- **代次**：夜间通道有绑定执行时，写入方必须出示该执行的 `--run-key`（`<执行键>`，来自 `nightly bind` 输出）；匿名写入 `WRITER_IDENTITY_UNKNOWN`，旧代次 `STALE_GENERATION`。常规业务日（无 `@`）的计划任务开轮、绑定、执行写入还要受信宿主证明：没有安装宿主证明时 `NO_HOST_AUTHORITY`（见下“未完成”；人工发起的常规日运行见“常规日人工入口”）。
- **重入**：同线程已持有同根同目标时再次进入也是一个新写点：再核身份（执行身份不可被另一执行或人工身份替换，`WRITER_IDENTITY_MISMATCH`；无身份的内层按外层写入者算，不降为匿名）和当前代次（`STALE_GENERATION`），失配拒绝，外层锁、意图与状态保持不变。外层锁一直持有到调用方自己的读回和提交结束，内层退出不释放；内层异常不释放外层，外层异常释放全部。
- **案号**：案卷附包、写入型下载基线、详情等接件写点按批次与 RWID 读出经验证的正式案号（含合并别名、年度采集详情），加显式 `--project-no`，统一落到 `case:<项目号>`，省略案号与显式给案号是同一把锁；锁内再读一次，新增案号补锁。
- **镜像落盘**：`feishu-mirror` 的写前/写后快照在落盘处核写入者：运行键属于该业务日常规通道**或其编号手工子轮**已记录的执行时按该执行身份（只给日期也如此查；当前代次，常规日还要宿主证明，人工通道要有效的人工授权），**每一次落盘前再核一次代次**；运行键只是标签、且当日任一通道有存活执行则匿名拒绝；独立的日常镜像（`--tag day`）仍可人工使用。CLI 带 `--manual-run` 时一并传通道。
- **人工与编号手工通道（独立人工授权）**：`--trigger manual`（含省略触发的默认值）开轮或 `--manual-run` 开手工轮，都需要 `--authorization <id>`；`manual` 触发标签、默认触发、自报姓名与调用方参数**不授予任何写权限**（`NO_MANUAL_AUTHORIZATION`）。授权由 `write-guard authorize-manual --business-root … --lane … --operator … --reason … [--ttl-minutes N --allow-action … --allow-target …]` 在**交互终端**签发：stdin 与 stdout 都必须是 TTY，随机确认语 `AUTHORIZE <通道> <随机码>` 须原样键入，管道、计划任务、代理子进程拒绝（`MANUAL_NOT_INTERACTIVE`）。记录写在 `运行记录/写入保护/人工授权/<id>.json`，绑定业务根、通道、动作与目标模式、1–24 小时有效期并带摘要；`write-guard revoke-manual/show-manual` 撤销与查看。每次开轮、绑定、写入（及每次落盘）都在锁内重读：过期、撤销、改动、别的根/别的通道、动作或目标超出范围都拒绝（`MANUAL_AUTHORIZATION_*`）。授权只附在人发起的运行上，不会把计划任务开的运行变成人工运行（那仍要宿主证明）。"是人在终端"的最终证明属受信宿主；本模块的终端签发是可替换的默认适配器（`install_manual_authority`）。
- **云写入**：飞书传输的创建、更新、删除必须在 `sync.write_scope(<该写入方自己的账本/日志目录>, stable=<创建的稳定键>, key_field=<稳定键字段id> | key_of=<由实际载荷导出键>)` 内发出，传输在发送前核：所属业务根（由该目录定）、基地/表、记录号或稳定键的精确目标是否在该根持锁，**创建时实际载荷携带的键与所持稳定键是同一个**，并重核当前写入者与代次；未声明业务根 `TRANSPORT_ROOT_UNBOUND`，创建未给稳定键 `TRANSPORT_TARGET_UNKNOWN`，未声明键在载荷里的位置 `TRANSPORT_PAYLOAD_KEY_UNBOUND`，载荷带的是别的键 `TRANSPORT_PAYLOAD_KEY_MISMATCH`，其他根/表/键的锁 `GUARD_NOT_HELD`。来源同步创建在发出前被写入保护拒绝时，账本记终态 `NOT_ATTEMPTED`（零外写，不留待核意图），报告状态 `GUARD_REFUSED_NOT_SENT`。
- **不误拦**：异案、异目标不互相拦；只读命令（`status`、`timeline`、`report`、`write-guard status`）不取锁；手工运行车道（`YYYY-MM-DD@编号`）和无车道的人工维护按目标锁与意图办，不要求宿主证明。
- **飞书**：既有账本仍是云端效果的唯一记账；本守卫 `journal=False`，只在账本目标（稳定键 + 记录号）上加锁，传输层 `LarkCliTransport.upsert/create_record/delete_records` 见“云写入”。

## 跨日项目动作（project_action）

项目的 `t07_actions` 原行是业务动作的唯一裁决；本模块只在各目标的意图日志里记 登记 → 确认 → 子动作 → 终结 的关联，让**未决的项目动作跨日、跨代、直调、人工、相交别名都挡住相交写入，异案不挡**。接口与证据来源见 [接口形状](#)（交付证据目录 `spec/接口形状-project_action.md`）：

- `ProjectBinding(period, action_key, attempt_id, lane, run_key, targets, intent_digest)` 固定不覆写；`project_action(root, binding=…, identity=…)` 由已持完整排序目标锁、同代的调用方进入，锁内先按无日期目标查原未决，再持久登记，之后 `ticket.confirm_registered()`（共享侧自己读项目原行）才允许任何共享效果，`ticket.settle(...)` 只与项目已提交的同代原行比对，共享写成功不解项目未决。
- `pending_project_actions(root, targets)` 只读；`reconcile_project_action(root, original=…, identity=…, readback=…, commit=…)` 自取锁、只读回原效果，需授权的当前代身份与 `ProjectLedger.read_stop_evidence` 认证的父子停写证据，只补 APPLIED/NOT_APPLIED，缺证维持待核；项目已终结而共享未解可幂等补齐。裸 `project_ref`、`StopProof` 布尔值、自构原行、自报 manual 都不解锁。
- 原意图摘要全链：`ProjectRow.intent_digest` 必填，确认、结账、恢复（含 commit 之前与之后的每次回读）都要求项目行里的摘要非空且等于登记时的绑定摘要；缺值、错值、同键同结果同证据但意图变化、跨回读漂移一律保持待核，不调项目 commit、不产生新效果、不撤销。外层 `guarded(..., journal=True)`（本机文件效果，默认）让共享日志记预期落盘并在项目终结后补子动作；`journal=False` 只在效果由调用方自己账本判时用，项目未决与恢复不受影响。范例与表见交付说明 2.0/2.1。
- 恢复的合法转换：从未确认的登记（REGISTERED）不能凭项目行 APPLIED 文本解除（须可信读回给出同一非空证据）；仅项目可信回读无行才撤销；补交前后的每次回读严格比代次、摘要、结果、证据，已交给项目提交的结果与证据被持久记录，之后项目持久的证据不同则不替换、继续待核；传入的旧待核查询只作起点，持锁后重读最新全部主/范围/子目标，范围扩展则按完整稳定排序重新取锁重验。
- 共享已结而项目未确认或项目行丢失：`locate_settled_project_action(root, binding=<项目持久绑定>, identity=…)` 只读、锁内、按完整稳定排序锁重核范围，返回已结的结果、证据与项目已提交行快照（`settled.project_row()` 即项目应恢复的行）；绑定、数据根、日志或证据冲突/缺失一律拒绝待核，不重跑业务。
- 项目证据完整保存：共享终态的 `evidence`、`committedRow.evidence` 与交给项目提交的 `project_commit_attempt` 都按项目原文整段保存（不截断、不去空白），并记 `evidenceChars`；单条上限 65536 字符，超限拒绝（保持待核）。定位与复读核长度与项目行逐字一致；没有长度记载且长度达到旧截断上限（500）的旧记载原值未核实，定位拒绝、保持待核，不补造。所有比对（结案、恢复、定位、项目提交回读）都是逐字精确比对，不做 strip 等归一化：只差首尾空白即视为不一致，保持待核。`project_commit_attempt` 回执必须带与全文一致的 `evidenceChars`；无长度且长度达到 500（旧截断）或声明长度与实际不符的回执不可信，恢复不据其结案，也不用其前缀当证据，保持待核。定位已结动作（`locate_settled_project_action`）、已结动作的幂等恢复和重入同一已结动作，在完整范围锁内用同一校验逐个核主目标、副目标、嵌套子目标和文件目标的日志：每条终态都须有有效结果、与全文相符的真实长度、与原绑定一致且全文逐字相同的项目已提交行快照，各日志之间结果、全文、依据和快照必须一致；任一条不合格或不一致（如副目标声明 530 实 531、副目标快照首字符被换成制表符）即拒绝并保持待核，不返回可确认的终态、不改写任何日志、不放行未决列表为空的情形。只缺终态的目标（崩溃的结案）仍按原语义列入 `unclosed` 由恢复补齐。重入已结动作（`project_action` 遇到同一已结登记）同样先按持久登记取最新完整范围，在范围锁内（调用方只持绑定目标时由本模块补取，取不到则拒绝）用同一规则逐目标核验，才交回既有结果；有坏证据、目标日志冲突或还缺终态（须先 `reconcile_project_action` 补齐）都保持待核，不补项目确认、不重放、不写共享账。
- `install_project_ledger` 与 `install_host_authority`、`install_manual_authority` 同属受信宿主安装位；生产默认没有项目账读取器，项目动作被拒（`PROJECT_LEDGER_NOT_INSTALLED`）。
- 不能映射到案号的整文件水位写入，在业务根有未决项目动作时停办；`upsert_case` 锁 `case:<项目号>`；整文件替换且已决定性读回的子动作不阻挡无关案卷。
- 历史入口：`bind-end LOST` 须证明派发进程已不在，且只记 `endProof{runnerStopped, childrenProven:false, effectsProven:false}`，不证明子进程停写与原效果；`finish --refresh-stats` 只准原 FINISHED 行（否则 `REFRESH_REQUIRES_FINISHED`）；`add_detail(supersede_carried=True)` 必须同时给被移旧详情指纹（`--supersede-expected-fingerprint`），裸请求拒绝；`extend_material_batch` 的目标含两个批次、每个 RWID 和已证案号，锁内重解析，漂移 `TARGET_DRIFT`；`request_case_material_collection` 与 `add_detail` 同受管。

## CLI

- 退出码 **5**：`写入保护拒绝（<code>）…`，未发生写入或原动作效果待核，先只读回读，不重放。
- 夜间执行者写入时带 `--run-key <执行键>`（`nightly checkpoint/finish/…` 与五个飞书写命令均可带 `--run-key`，手工运行带 `--manual-run`/`--date`）。
- `write-guard status|reconcile|release-hold --business-root <根> [--target …] [--intent …] [--original-writer … --parent-stopped --children-stopped]`：状态只读；`reconcile` 只读回读，不重放原动作；`release-hold` 只在已证明对方停写时用。`write-guard project-status --target …` 只读列出相交的未决项目动作；`authorize-manual|revoke-manual|show-manual` 管理人工授权。

## 未完成（保持生产拦截）

- 没有受信宿主原生执行证明与跨端互斥证据（`install_host_authority` 无实现）：常规业务日开轮和绑定执行一律被拒，不伪造凭据。
- `.hold` 只是 WSL/Windows 的软互斥，需宿主层证明才算跨端互斥；对方崩溃遗留的标记须用 `release-hold` 清。
- `夜间工具` 项目侧调用方需要改为传 `--run-key`，本仓未改。
- 匿名人工维护与未认证的计划写入方在没有宿主证明时无法区分；因此匿名写只在通道没有存活执行时放行。
- Windows 上 Python 读不到 /proc 与命令行：`bind` 接管仍保持原有保守行为（无法证明旧执行停写即拒绝，须先 bind-end）；`bind-end --state LOST` 只在系统查询确认派发进程已不存在时记录，进程仍在或被复用则不记。
- 归档被拒后的水位回滚改为逐字节恢复原文件（原先重写 `updatedAt`，时钟跨秒时留下不同摘要与未决写入意图，负载下偶发失败）。
- 真实首派身份、跨入口（WSL/Windows）真实排他、宿主认证的交互终端与操作者、01-04 对 `ProjectLedger` 的真实适配与停写证据来源均未证明；`manual` 授权的终端签发不是宿主对"是人"的证明。
- 本机缺 P18 保护合同副本时 `test_feishu_source_sync.py` 整体跳过：来源同步的创建/更新路径只有 `test_write_guard_boundaries.py` 中的合成用例覆盖，完整合同仍待有副本的主机验收。

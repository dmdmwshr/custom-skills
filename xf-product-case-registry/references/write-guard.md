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
- **人工与编号手工通道（独立人工授权）**：`--trigger manual`（含省略触发的默认值）开轮或 `--manual-run` 开手工轮，都需要 `--authorization <id>`；`manual` 触发标签、默认触发、自报姓名与调用方参数**不授予任何写权限**（`NO_MANUAL_AUTHORIZATION`）。**r9：授权只认宿主出具的 HostAuthority 记录**，终端键入确认语的自签已关闭（`write-guard authorize-manual` 一律 `MANUAL_SELF_SIGN_CLOSED`，见“r9”节）。记录的核验仍是每次开轮、绑定、写入（及每次落盘）在锁内重读：过期、撤销、别的根/别的通道、动作或目标超出范围都拒绝（`MANUAL_AUTHORIZATION_*`）；`write-guard revoke-manual/show-manual` 撤销与查看记录。授权只附在人发起的运行上，不会把计划任务开的运行变成人工运行（那仍要宿主证明）。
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

## 入口授权（r5，联测发现并经独验确认的缺口）

- **云写入必须出示执行身份**：`authorise_write` 在真实发送点要求写入方是已记录的执行（`--run-key` + 通道，手工子轮另带 `--manual-run`）；匿名或只有 `actor` 自报身份一律 `WRITER_IDENTITY_UNKNOWN`，不论该业务根有没有存活执行（云目标 `feishu-ledger:…` 不带通道，原先按目标通道判断看不见隔壁的定时执行）。出示了身份则照旧核当前代次、宿主证明或人工授权。
- **`nightly bind-end` 须出示身份**：被结束那次执行自己的运行键（`--run-key`，只核键与该执行一致，不要求当前代次，所以已收尾或暂停的通道仍可结束）**或**对该通道、动作 `nightly.bind-end`、目标 `nightly-lane:<通道>` 有效的独立人工授权（`--authorization`）。两者都没有 `WRITER_IDENTITY_UNKNOWN`，连“已结束”的幂等回答也不给匿名者。派发进程仍在运行仍拒绝；`LOST` 仍须系统证明进程已不在。运行键只作参数核对，不作为该命令的会话写入身份（落点复核的是当前代次，而 bind-end 恰恰用于已收尾的执行）。经人工授权结束他人执行时，读不出进程表（Windows Python）的停写证明由宿主/项目承担，共享侧不读项目证据；只持运行键则见下条 r6。
- **r6 补：运行键只是选择器，不是凭据**（`run.json` 可读）。只出示自己的运行键、且系统没有证明派发进程已停（读不出进程表、进程仍在或被复用）时，`bind-end` 还要该通道的受信来源背书：常规业务日须受信宿主证明（没有安装时 `NO_HOST_AUTHORITY`，生产现状即拒绝），编号手工通道须其记录的人工授权仍有效；系统已证明停写（进程不存在）时自己的键足够。调用方自己出示的独立人工授权不变（r5 行为）。派发进程被判定仍在运行永远拒绝。
- **r6 补：在途状态未知即拒绝（fail closed）**：来源/接件/历史写入的根内在途判断只在记录真正读到时才得出“没有”；运行目录无法列举、通道目录缺 `run.json`、`run.json` 读不出/不是合法 JSON/不是运行记录，一律 `EXECUTION_STATE_UNKNOWN`，匿名写拒绝（执行身份自己与只读恢复守卫不受影响；根里根本没有运行目录才算无执行）。
- **r6 补：`source await-download` 先拒后写**：身份、代次、在途判断在等待与任何写入之前做（`write_guard.preflight`，无锁无写）；观察结果在同批次、同 RWID、同案号的锁内重读批次状态再写，等待期间执行已结束则按落点复核拒绝，`browser-capture.json` 与水位保持原样。
- **r7 补：失败、残缺、漂移、拒绝访问一律按未知（fail closed），锁内判定用锁内最新值**（系统盘点见 r7 报告盘点表）：
  - 在途记录须是**完整合法**的运行记录才可得出“没有在途”：`date` 与所在通道一致、`status` 为文本、手工通道的 `lane` 声明与目录一致、`executions` 若出现必须是列表且每条有 `sessionId`/`receipt`/可解析的 `boundAt`、`runnerPid` 为正整数、`endedAt` 与 `endState`（ENDED/ENDED_ERROR/LOST）成对。空对象、`executions=null`、日期与通道不符、残缺条目一律 `EXECUTION_STATE_UNKNOWN`；新开轮尚无 `executions` 字段的记录仍合法。`nightly.bind/bind-end/begin/open_executions/run_view/write_evidence/progress_info` 读同一条严格路径。
  - 读取中漂移即未知：单个记录读两遍（解析的字节与读后字节一致、文件标识前后一致），根内整体扫描在读完最后一个记录后再列举通道并复核每个记录的文件标识与内容摘要；读到之后被改写、通道增减一律 `EXECUTION_STATE_UNKNOWN`，锁内那次扫描同样（缓存命中只按文件标识，同大小同毫秒的原地覆盖写不在此检出）。
  - 进程查询失败不是“进程已退出”：Windows `OpenProcess` 失败只有 `ERROR_INVALID_PARAMETER`（87，无此进程）算已退出，拒绝访问（5）及其他错误为未知；`GetExitCodeProcess` 失败为未知；Linux 读不出 `/proc/<pid>/stat`（权限等）、`os.kill` 返回 EPERM、读不出 `cmdline`、pid≤0 均为未知。`bind-end` 的 Windows 停写捷径只认明确的“无此进程”。
  - `source await-download`：等待期间同一批次/RWID 被改绑到别的案号或并入别的记录时，锁内重读到的记录与等待前不是同一案卷，则零写入并以 `TARGET_DRIFT` 拒绝（命令行与直调一致），重试从预检重新开始；写入与水位只用锁内重读的案号。同类锁内重解析（`guarded_call`）读不出批次状态或解析出错也按未知拒绝，而不是当作“目标没变”。
  - 日志与持有标记：事件不是对象、缺 `action`/`effect`、日志读不出，统一 `JOURNAL_UNREADABLE`；持有标记可解析但不是持有者记录，`TARGET_BUSY`，不当作已死持有者接管。
- **`finish --refresh-stats` 属人工授权写入**：已收尾运行的历史统计修订须有效的独立人工授权（动作 `nightly.finish`），缺则 `NO_MANUAL_AUTHORIZATION`；普通 `finish` 不受影响。
- **来源/接件/历史写入**：目标是 `case:`、`source-case:`、`source-batch:`、`waterline:`（不带通道）的写入，业务根内**任一通道**有未结束的绑定执行时，没有执行身份的写入方（裸 CLI、直调、只有 `actor`）`WRITER_IDENTITY_UNKNOWN`；合法入口是该执行自己的身份，或带独立人工授权的编号手工子轮的执行身份。业务根内没有存活执行时人工自己的写入不变；只读恢复守卫（`recovery=True`）与镜像、云账锁等其他目标不受此条牵连。
- **授权动作名按功能分开**：原先同步与范围剔除都用 `feishu-run`。现为 `feishu-sync-run`（来源同步的创建/更新/对账）与 `feishu-scope-retire-run`（范围剔除的云端删除）。`Ledger.locks(keys, run_id, kind=…)` 的 `kind` 必填；传旧名 `feishu-run` 得 `ACTION_RENAMED`（不静默映射），其他名 `ACTION_UNKNOWN`。发送点按动作核对：删除只在 `feishu-scope-retire-run` 下，创建/更新不能在其下发出，反之同步动作不能删除（`ACTION_KIND_MISMATCH`）。人工授权的 `actions` 须逐个列出两者之一（或明确的通配），旧授权里的 `feishu-run` 不再匹配任何动作，需重新签发。异常登记、周期、登记等其他云写入动作名（`feishu-exceptions`/`feishu-period`/`feishu-register`）不变。
- 项目侧（01-04）需配合：计划任务的 `bind-end` 带本次执行的 `--run-key`；人工历史收尾的 `bind-end` 与 `finish --refresh-stats` 带 `--authorization`，授权动作含 `nightly.bind-end` / `nightly.finish`；所有云写命令带 `--run-key`；授权清单改列新动作名。

## 真实写点一律要受管身份或人工授权（r8，消防定乙：不依赖有无在途执行）

r7 及以前：来源/接件/历史/归档等“案卷与水位写点”只在业务根里**有未结束的绑定执行**时才拒绝匿名写入，没有在途执行就放行（人工归档因此“无在途时无需任何身份”）。r8 取消这个依赖：**不论有没有在途执行**，真实写点的写入方必须是下列二者之一，否则在第一个文件落地前以 `WRITER_IDENTITY_UNKNOWN` 拒绝，零写入（退出码 5，提示里附授权办法）：

1. **受管执行身份**：该通道已记录执行的 `--run-key <执行键>`（手工子轮另带 `--manual-run`，并带 `--date`），按原有规则核当前代次、宿主证明或人工授权；
2. **维护授权**（人工授权通道，下称 maintenance lane）：宿主（网关）出具的、对**具体动作名与目标**有效的授权记录（r9：不再是终端键入），以 `--maintenance-authorization <授权号>` 随命令出示（直接调用为 `write_guard.authorized(<授权号>)` 上下文）。授权的动作、目标、有效期在写入前、**每个落点前**重新核（`recheck`），过期、撤销、动作或目标不符一律拒绝并保持零写入或按意图日志待核。维护授权不接受裸 `*` 或空的动作/目标，必须写具体动作与目标（可带前缀通配如 `organize.*`）。

仍有执行在途时，匿名与维护授权写入照旧被拒（r5 规则）；此时人工只能走编号手工子轮自己的执行身份。只读命令（`local-verify --check-only`、`status`、`report` 等）不需要授权。

### 人工归档的具体用法（r9：授权记录由宿主出具）

```
# 1. 经宿主（网关）取得针对 local.verify-and-archive 与 case:<项目号> 的授权记录号（一次一轮、仅当日有效；终端键入确认语的自签已关闭）
# 2. 归档（org_case / org_spec 的 archive 阶段就是这条命令），宿主在自己的进程里装好 HostAuthority 后调用：
python3 <skill>/scripts/registry_cli.py local-verify --project <项目号> ... --maintenance-authorization <授权记录号>
```

没有宿主安装 HostAuthority 时，这条命令（以及任何 T07 写入）一律 `NO_HOST_AUTHORITY` 拒绝，零写入；命令行本身从不安装宿主。直接调用 Python 接口时写 `with write_guard.authorized(<授权记录号>): verify_and_archive(...)`。任何拒绝都不写入（连命令计时记录也不写），错误信息里带同样的办法。

### 写点清单（每点：原条件 → 现条件 → 测试，测试均在 `scripts/test_r8_write_policy.py`）

| 写点（守卫动作名） | r7 原条件 | r8 现条件 | 测试 |
| --- | --- | --- | --- |
| 人工归档 `local.verify-and-archive`（含 `local-verify --project`，目标 `case:<项目号>`、内含水位） | 有在途执行才拒匿名；无在途放行 | 执行身份或维护授权（动作 `local.verify-and-archive`，目标 `case:<项目号>`）；无授权零写入 | a1 a2 a4 a5 a6 a7 b1 b2 |
| 确认文件写入 `local.confirm-documents`（`case:<项目号>`） | 无守卫 | 同上，新增 `guarded_call` | b1 b2 |
| 案卷整理阶段 inventory/ocr/split/normalize-images/normalize-office/compose/source-facts-ingest（动作 `organize.<阶段>`，目标 `case:<项目号>`，仅已配置工作区内） | 无守卫（直接写案卷工作区与水位） | 执行身份或维护授权；水位写入由同一授权覆盖；每个叶子命令都接受 `--maintenance-authorization` | d1 d2 d3 |
| 来源/接件写点 `source.*`（add-detail、add-followup-observation、add-page、admit-observed-material-case、attach-detail-segments、attach-package、await-download-record、begin-capture、derive-material-batch、extend-material-batch、finalize-capture、record-download-baseline、request-case-material-collection、resolve-refreshed-package-conflicts） | 有在途执行才拒匿名 | 执行身份或维护授权（动作 `source.<名>`） | b1 b2 e2 e7 |
| 已知案卷采集/打包 `source.capture-known-case`、`source.package-known-case`（脚本入口） | 无守卫 | 同上，脚本 `--maintenance-authorization`（`writer_session`） | b1 b2 c5 |
| 人工入口 `manual.accept / acknowledge-gaps / rebind-evidence / resolve-pending`、`amendment.amend / abandon`、`supplements.attach` | 有在途执行才拒匿名 | 执行身份或维护授权（动作同名） | b1 b2 |
| 工作区配置 `workspace.configure`（`workspace-config:root`） | 无守卫 | 已初始化的根需要授权；全新根（尚无 `运行记录`）首次配置豁免 | c3 b0 |
| 直接水位写入 `save_waterline / upsert_case / archive_document_subset / archive_verified_case / switch_mirror_access / initialize_legacy_waterline / exclude_out_of_scope / restore_excluded / classification_rebind.rebind`（`waterline:*`） | 有在途执行才拒匿名 | 执行身份或维护授权（动作 `waterline*`）；嵌在其他守卫内时用外层授权 | c1 d2 f1 |
| 夜间通道写入 `nightly.begin/bind/bind-end/checkpoint/coverage/delay-cause/finish/record-pre-incomplete/record-snapshot`（`nightly-lane:<通道>`） | 有绑定执行才核身份；无在途执行时匿名写入通过（begin 另有宿主/人工规则） | 非执行写入方须维护授权（动作 `nightly.<名>`，目标 `nightly-lane:*`），开轮规则不变 | c2；test_write_guard 夜间收尾用例 |
| 飞书登记计划 `plan_enterprises / plan_online_sales / plan_label_list`（`register-batch:<类别-日期-摘要>` + `register-pending:all`） | 无守卫 | 执行身份或维护授权（动作 `feishu-register-plan.<类别>`） | c4 |
| 飞书登记创建 `create_enterprises` | 仅云行目标；批次状态读不出时无锁继续 | 另持批次级目标 `register-batch:<名>`；读不出批次即 `TARGET_DRIFT` 拒绝；云写入仍要执行身份 | e6 |
| 飞书云写入、镜像、周期/异常/范围剔除（`feishu-*`、`mirror:*`） | 云写入一律要执行身份（r5） | 不变（已是“无在途也要身份”） | r5 既有用例 |

分类里**不加授权**的写点：派生/计划/规格/报告/OCR/MinerU 缓存与导出（可再生成，不是业务状态，类别 D），写入守卫自身的锁/标记/日志（类别 I），只在已守卫入口内运行的辅助函数（类别 H）。完整盘点见 `scripts/write_point_inventory.py`（126 个写文件函数，`test_g1` 用 AST 扫描强制等同，新增写点未分类即失败；`test_g2` 同样盘点“开守卫”的位置，`test_b0` 核注册表）。

**未纳入策略的写点（OPEN，如实保留）**：`annual_browser.write_new`（年度浏览器新文件写入，r9 盘点补入，未纳入守卫）、`feishu_source_sync.migrate_ledger`（一次性 `--apply` 账本迁移，不在业务根守卫内）、`initial_scope._atomic_json`（范围外登记 JSON，在水位锁守卫内但自身无单独守卫，被其调用方授权覆盖）。

### 两种凭据与授权的一轮、一日、bind-end（架构裁决，并入 r8）

r8 只认两种凭据：网关/受信宿主证明的受管身份（`--run-key`，常规日由 `HostAuthority` 证明，共享侧不验签），或宿主出具的人工授权记录（r9：终端自签已关闭）。二者皆无即拒绝。授权记录再收紧：记录带 `businessDay` 且不晚于当日 24:00，跨日即 `MANUAL_AUTHORIZATION_EXPIRED`；维护授权**一次一轮**（一次命令调用、一个 `authorized` 块），首个落点登记 `<宿主记录号>.round`（r9：按宿主记录号，不再依赖授权文件是否存在），另一轮复用得 `MANUAL_AUTHORIZATION_CONSUMED`；编号手工通道的授权在该通道于签发后 bind-end 即 `MANUAL_AUTHORIZATION_ENDED`，续办须另签授权、`nightly begin --authorization` 再 `bind`。`write-guard reconcile` / `release-hold` 命令行同样须维护授权（动作 `guard.reconcile` / `guard.release-hold`）；生产代码从不安装宿主、人工或项目校验器（测试 h5 守住）。字段、校验顺序、拒绝码、失效条件见交付的《T07-r8共享侧凭据校验接口说明》。测试 h1 h1b h2 h2b h3 h4 h5。

### r9：只认 HostAuthority 出具的记录，终端自签关闭（架构确认，总调度事项5）

1. **没有 HostAuthority 一律拒绝，接口缺省不放行。** 未安装宿主校验器时，常规业务日执行、人工授权（含维护授权、手工通道、bind-end 背书）、`write-guard reconcile/release-hold` 都 `NO_HOST_AUTHORITY`；默认没有任何校验器（`host_authority()` 与 `manual_authority()` 皆 None，测试 i1e 在新进程里核）。授权记录文件、授权号、`manual` 标签、`--actor` 自报都不是凭据。
2. **终端键入确认语的授权路径关闭。** 任何跑命令的代理都能自己键入（一个 pty 即可），等于代理自签。`write-guard authorize-manual` 一律 `MANUAL_SELF_SIGN_CLOSED`（退出码 5，不提示、不写记录）；`confirm_on_terminal` 一律拒绝；`issue_manual_authorization` 只收宿主的 `HostIssuance`（来源、消息号、代次齐全），命令行够不到它——它是宿主/测试用的参考记录写入器。没有保留“离线人工维护工具”：代理入口是否可达无法在共享侧证明，所以直接关闭。
3. **宿主出具的记录必须完整。** 校验器返回 `HostRecord(record_id, source, message_id, generation)`：`source` 是 `scheduled`（计划任务开的执行，`HostAuthority.verify`）或 `manual`（人工授权，`HostAuthority.verify_authorization`，或宿主装入的 `install_manual_authority` 槽位）；没有返回、返回布尔值、缺项、来源不符一律 `HOST_RECORD_INCOMPLETE`，未写入。
4. **记录留给独验回读。** 每个写入意图（`<业务根>/运行记录/写入保护/…` 的 intent 事件）带 `authority` 数组，逐条是 `recordId / source / messageId / generation`；人发起的运行在 `run.json` 的 `manualAuthorization.hostRecord` 里保留同样四项。`journal=False` 的飞书云写入由账本自己记，守卫不重复记。
5. **仍保留的口径（如实）**：全新业务根首次配置（尚无 `运行记录`，没有可保护的状态）不要凭据；执行结束 `bind-end` 在系统已证明派发进程不存在时仍单凭该执行自己的运行键接受（r6 口径，不涉及宿主缺省放行）。

6. **r8 独验退回并入 r9。**
   - **M1 授权结束不比整秒。** bind-end 在执行项写 `endedAtNs`（`time.time_ns()`），并把该轮授权的号、宿主记录号和 bind-end 实际出示的授权号记入 `run.json` 的 `endedAuthorizations`；人工手工通道判“已结束”只按“授权号在 `endedAuthorizations` 内”或“授权记录的 `issuedAtNs` 严格早于某次 `endedAtNs`”。同一整秒内、bind-end 之后新签的授权仍有效（测试 h3 / h3b；`test_manual_lane_generations_old_and_anonymous_writers_through_the_real_cli` 连跑 40 次全过）。
   - **S1 通配授权不可签发。** 维护通道签发时，动作模式须有至少 3 个字面开头字符（`organize.*`、`source.attach-*` 可以），目标模式须有字面 `类别:` 且名字不以通配符开头（`case:3200*` 可以；`?*`、`c*`、`[!z]*`、`*:*`、`case:*`、无冒号一律 `MANUAL_AUTHORIZATION_SCOPE`）。测试 a8。
   - **S3 周期基线纳入守卫。** `feishu_period.run` 写 `save_baseline` 时在业务根守卫内（执行身份或维护授权），落点前登记期望摘要并占用该授权一轮；此前仅更新基线而无云端行变更的一轮是匿名写入。测试 i5。
   - **S2 写点盘点扩大。** 盘点扫描覆盖 `Path.open("w"/"a"/"x"/"+")`、`os.open` 写标志、`.save`；17 条新命中均已分类（见 `write_point_inventory.py`），`annual_browser.write_new` 登记为 OPEN。
   - **S4 反例补充。** 改 `actions` 不重算摘要 → `MANUAL_AUTHORIZATION_INVALID`（i6）；同一授权的嵌套块是同一轮、新的顶层块是下一轮（i7）；一轮只办一轮对任意宿主记录号都成立（i8）；bind-end 按记录号结束授权对任意宿主记录成立（i9）。
   - **终端签发的维护授权不放行任何 T07 目标（消防返工二自测追加）。** r8 终端路径写出的授权记录（摘要有效、在范围、当日、未过期，但没有宿主来源/消息号/代次）：无宿主 → `NO_HOST_AUTHORITY`；即使特意装入记录校验器 → `HOST_RECORD_INCOMPLETE`；覆盖 `write-guard reconcile`、`release-hold`、`local-verify` 归档、受守卫写点、编号手工通道 `nightly begin --authorization`，均零写入（测试 i10 i10b）。已安装旧版（无 `write_guard`）不受此约束，须靠发布替换。

测试 `test_r9_host_credentials.py`（i1–i10）；变异对照见 r9 报告。

### r10：停写判定认进程创建时间，进程号被复用不再误拒（消防业务请求）

- **根因**：Windows 上守卫的 `_start_token` 读 `/proc`，恒为空，原写入进程退出后进程号被别的进程占用，`_stop_established`（结清、中断恢复）按“仍在”拒绝（`ORIGINAL_WRITER_NOT_PROVEN_STOPPED`）。
- **记录**：Windows 上写入意图、持有标记、项目意图的 `start` 记 `win-ms:<进程创建时间，Unix 纪元毫秒>`（与 01-04 项目端 `t07_host` 早先写的格式相同，读 `GetProcessTimes`）；Linux 仍是 `/proc` 起始计数，格式不变。
- **判定**（`_windows_process_state(..., token)`，`_process_alive`，`process_exists(pid, token)`）：仅当操作系统证明该进程号现在无进程、进程已退出，或**读得到**的创建时间与记录相差超过 2 毫秒（另一个进程），才算原进程已停。记录里没有可用的创建时间（旧记录、别种标记、损坏标记）、进程在跑但创建时间读不到、查询被拒绝或失败，一律按原判定（在跑即在，拒绝方向）。POSIX 读取者遇到 `win-ms:` 标记同样当作“无标记”，不会误判已停。
- **损坏标记的严格解析**（r10 独验退回项2）：`win-ms:` 之后只认 12–15 位 ASCII 数字、且落在 2000-01-01 至 9999-12-31（毫秒 `946684800000`–`253402300799999`）之内才算创建时间；全角/阿拉伯等其他文字的数字、正负号、空白、下划线、十六进制、超长整数、范围外的值都按“无标记”处理（在跑即在，拒绝方向），不会再被 `int()` 读成合法值而判成已停。
- **其他同类判定**：`nightly bind` 的派发进程号可附 `runnerStart`（`--runner-start`；绑定自己的进程号时自动读取），`execution_stopped` 与 `bind-end` 的 Windows 回退据此判进程号复用；没有则按原判定。**`runnerStart` 的可信度同 `runnerPid`（r10 独验退回项1）**：二者都由绑定者给出，不对照真实进程核验；给一个与在跑派发进程不符的 `runnerStart`（或给一个已死的 `runnerPid`），都会被读成“该号已被别的进程占用/已停”。它不是新的放宽来源，只是同强度的又一个登记项——登记权限（谁能执行 `nightly bind`）沿原有控制；格式损坏的 `runnerStart` 按上条处理，不会判已停。`nightly._pid_alive`（Linux，核命令行含运行器名）、`clear_foreign_hold`（凭点名的停写证明，不查进程）、持有标记接管（内核锁已证同机无持有者）不依赖进程号，不改。
- 项目端换版后可删掉对 `_start_token` / `_process_alive` 的包装（`_pin_writer_identity`）。测试 `test_r10_pid_start_time.py`。

### r7 独验退回三项的修复（并入 r8）

- `guarded_call` 首次解析目标遇 I/O 错误：原先吞掉异常、不持锁就调用写函数；现在调用前以 `TARGET_DRIFT` 拒绝，函数自身的参数错误仍由函数报告。`source_intake` 的批次状态、载荷文件、预检同理（`_resolved_projects/_payload_of/_preflight_intake`）。测试 e1 e2 e7。
- 根内执行扫描**不再有缓存**：每次扫描都重新读取并复核文件标识与内容摘要，准许写入的判定只依据本轮内容。测试 e3。
- 飞书账本状态读：事件不是对象、事件类型未知，或 final/reconciled/human_release 指向没有 intent 的标识，一律 BLOCKED（`UNKNOWN_EVENT` / `UNMATCHED_EVENT`），保留待核，不再视为 CLEAR。同类：项目动作日志无法读取、中间行损坏、非事件行、项目记录缺绑定或 pkey 一律 `JOURNAL_UNREADABLE`（末行撕裂照旧忽略）。测试 e4 e5。

### 嵌套归档一次完成（消防新缺陷）

调用方已持有 `case:<项目号>` 与水位守卫时再调用 `local-verify`：归档把工作目录整体移入历史，内层先写在工作目录里的 `local-verification.json` 被外层守卫读回成“缺失”，一次调用的意图因此留成待核（r6、r7 均复现）。根因是守卫只比较写入时的路径，不知道目录被自己的归档移走。修复：`archive_verified_case` 移动前登记 `note_moved(源, 目标)`，各层守卫的预期效果按移动后的位置读回（回滚后的位置也可读），只学到移动而未自己写过的外层不计为写入方。结果：一次调用即终态，重入的全范围校验与 fail closed 不变；归档中途失败（回滚）仍是“部分已写”并保持待核，等只读对账。测试 f1 f2 f3 f4。**项目端可以改回一步**：用执行身份（`--run-key --date --manual-run`）或 `--maintenance-authorization` 调一次 `local-verify` 即可，不再需要拆成两步绕过。

### 未盘到的 except 与读取（须说明，不声称全盘）

逐处审阅了 write_guard、nightly、workspace_state、source_intake、feishu_source_sync（40 处吞异常均为保守方向，`return None` 即“未采纳”）的 except 与缓存；`registry_cli`（约 104 处）、`ocr_runtime`、`record_*`、`ledger_views` 等多 except 模块未逐处审阅，记为未核。工作期间的载荷文件 JSON 内容竞态残留；`nightly._item_closed` 的单次调用内存备忘保留（每次调用新建，不跨调用）。

## CLI

- 退出码 **5**：`写入保护拒绝（<code>）…`，未发生写入或原动作效果待核，先只读回读，不重放。
- 夜间执行者写入时带 `--run-key <执行键>`（`nightly checkpoint/finish/…` 与五个飞书写命令均可带 `--run-key`，手工运行带 `--manual-run`/`--date`）。
- `write-guard status|reconcile|release-hold --business-root <根> [--target …] [--intent …] [--original-writer … --parent-stopped --children-stopped]`：状态只读；`reconcile` 只读回读，不重放原动作；`release-hold` 只在已证明对方停写时用。`write-guard project-status --target …` 只读列出相交的未决项目动作；`revoke-manual|show-manual` 撤销与查看宿主记录（`authorize-manual` 已关闭）。

## 未完成（保持生产拦截）

- 没有受信宿主原生执行证明与跨端互斥证据（`install_host_authority` 无实现）：常规业务日开轮和绑定执行一律被拒，不伪造凭据。
- `.hold` 只是 WSL/Windows 的软互斥，需宿主层证明才算跨端互斥；对方崩溃遗留的标记须用 `release-hold` 清。
- `夜间工具` 项目侧调用方需要改为传 `--run-key`（计划任务 bind-end 与云写命令）并为人工历史收尾传 `--authorization`，见上节；本仓未改。
- 匿名人工维护与未认证的计划写入方在没有宿主证明时无法区分：云写入一律要身份；来源/接件/历史写入在业务根内有存活执行时拒绝匿名，没有存活执行时仍放行（见“入口授权”）。
- Windows 上 Python 读不到 /proc 与命令行：`bind` 接管仍保持原有保守行为（无法证明旧执行停写即拒绝，须先 bind-end）；`bind-end --state LOST` 只在系统查询确认派发进程已不存在时记录，进程仍在或被复用则不记。
- 归档被拒后的水位回滚改为逐字节恢复原文件（原先重写 `updatedAt`，时钟跨秒时留下不同摘要与未决写入意图，负载下偶发失败）。
- 真实首派身份、跨入口（WSL/Windows）真实排他、宿主认证的交互终端与操作者、01-04 对 `ProjectLedger` 的真实适配与停写证据来源均未证明；终端键入确认语不是“是人”的证明，已关闭（r9）。
- 本机缺 P18 保护合同副本时 `test_feishu_source_sync.py` 整体跳过：来源同步的创建/更新路径只有 `test_write_guard_boundaries.py` 中的合成用例覆盖，完整合同仍待有副本的主机验收。

### r11：`source await-download` 的预检继承外层守卫的执行身份（消防业务事项120，首夜取包被拒）

- **现象与根因**：项目网关把每个 source 步骤包在自己的守卫里（`session(执行身份)` + `guarded(目标, 执行身份)`），再进程内调用共享命令入口；入口对没有 `--run-key` 的命令会开 `session(无执行)`，遮住了外层的会话身份。`guarded()` 对本调用已被外层守卫持有的目标，本来就回落到外层守卫的写入方；但 `await_download` 开头的 `write_guard.preflight` 只读被遮住的会话，于是业务根里有在途执行时，每案都退出 5 `WRITER_IDENTITY_UNKNOWN`。全共享只有这一处用 `preflight`；其余判写入方的地方（`authorize_external_write`、`Guard.recheck`）早已是“会话身份，否则持锁守卫的身份”。
- **修法（与消防代理提议的补丁同向，另修）**：`preflight` 与 `guarded` 共用 `_covering_guards` / `_outer_identity`：本线程已在**同一业务根**持有本调用**目标**的外层守卫才出借其写入方，且只在会话身份为空时；随后与 `guarded` 一样做 `_same_writer`（不得换成另一个执行）。提议的补丁没有 `_same_writer`，且为内联；本版把“出借规则”收为一处，两条路径不会再分叉。
- **不放宽的部分**（测试 b1–b5）：没有外层守卫（裸调用、只带 `--actor`）仍拒绝并在等待前零写入；外层守卫在**别的目标**或**别的业务根**上不出借身份；会话里点名另一个有效执行 → `WRITER_IDENTITY_MISMATCH`；外层执行已结束 → `STALE_GENERATION` 在预检就拒；外层守卫自己没有写入方（维护守卫）不出借，业务根里有在途执行时仍拒绝。预检与落点守卫对同一外层守卫给同一结论（测试 d1），预检不比落点守卫更宽。
- **边界（未改）**：与 `guarded` 一致，外层守卫只覆盖本调用目标的一部分时也出借（`guarded` 一直如此）；该范围由网关的项目票据（`_ticket_gate`、`_record_scope`）和落点守卫继续约束，本版不收紧。
- 测试 `test_r11_preflight_inherited_identity.py`：整轮（request-material → 假下载 → await-download --attach）在网关守卫内成功一次；同一键重送被 `ORIGINAL_ACTION_ALREADY_RECORDED` 拒绝、零写入；无守卫的直调仍 `WRITER_IDENTITY_UNKNOWN`；真实命令入口 `registry_cli.main` 在网关守卫内退出 0、在外退出 5。

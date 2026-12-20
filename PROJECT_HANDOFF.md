当前写入者：无；R1精确filler源入口退役已落盘，提交/推送与独验状态见本节及仓外回执；registry S2维护保持。

## 2026-12-20 事项 83｜Orca 1.4.315 对象、监测与续办（受管源待验）

- 原架构会话交办，Claude 周限，Windows Codex 经已运行的配对 WSL 在原目录接续。实际 gpt-6.3-astra high。原仓 main `2d0ef8d35a3e7ac709fc07b2ad1463d28bcd8561` 为本次全部源文件和测试的精确改前值，按该提交与原路径取回。本文件原索引 `6dd4e1d14581eb5f77e5445bc1c27fc01060fc12`，原工作区 `6fcb74c6b6b5b66561e05decce03246c28e3ac75`，只新增本节，保留其他在途差异。
- orca-operations-diagnostics 原 2026-12-17.1，agent-collaboration 原无版本，dispatch-brief、quota-handoff 原 2026-12-18.2，verify-and-rework 原 2026-12-18.1。本次五项统一 2026-12-20.1。修正探针把 raw 根计为第 76 页，补对象关联、项目直开、归并、关闭归档、额度预约和自动化最高 Sol。监测 656de45c 每日 08:52 仍只报告，沿事项 83 原架构聊天主责，主责已切 Sol medium 新回合，已回读原定义，尚无自然运行。详见 Windows 03-05 `docs/orca-objects.md` 和提交 e8795fd、353cd02、fc4d35e。
- 复验用 `python3 -B -m unittest scripts.tests.test_orca_operations_probe scripts.tests.test_ai_platforms`，39 项通过，另核五份元数据、相对引用、平台映射和总调度源文件。公开索引实取 75 页，latest 返回 v1.4.316，未评估该版。Windows CLI 与运行端 1.4.315，官方 orca-cli、orca-computer-use、orchestration 仅预演，均 keep。
- 待验后另按受管流程发布。通用两项核 Windows Codex、借用其技能路径的 OpenCode 与 WSL Claude。总调度三项走 `scripts/publish_bot_skills.py` 独立发布，核 Bot 家目录和目标客户端链接。分开核源提交、发布副本、安装树哈希与新进程发现，不能推定旧会话更新。未推送、安装、改账号、调度或正式状态，未验证自然运行、实投、归档恢复和新进程加载。

## 2026-12-14 用户直接指令：信息化归档技能｜软件开发简版 Word 同批校验和恢复（事项37 / ITG-20261214-WX-SW 续办）

- 来源与写入者：用户 12 月 14 日原业务复核直接指令“要同步更新流程 Word、材料及依据索引 Excel 与文件模板，相关 skill 流程里面应该有要求，有不足的流程可以优化相关 skill”；本次仅事项37（事项36已独立验收，正式事务 20261214_164409_217176）。原生 WSL Claude（claude-sonnet-5-5）在本源仓原地实施，Orca Task task_b0175936a2b6；占用范围限 `xf-information-file-manager/` 技能内部和本节，发布或停止时解除。证据与登记在 D:/ws/05-temp/20261214_信息化指导文件_无锡支队软件开发流程复核/技能续办。
- 变更：独立软件开发简版 Word 作为可选派生成果并入 `compilation_companions`（spec `standalone`、记录 `standalone`），随 prepare-companions、preview、apply、verify、recover 同批处理；无此字段的旧台账、未登记旧简版和旧调用不变。简版按候选 Excel 独立校验标题、顺序、每条文件名、缺项与多项、模板号/文号泄漏、备注列、单表和链接；登记后软件开发表受管内容变化而未同批提供新简版时拒绝，仅手工列变化沿用。新增只读漂移报告（登记/现物摘要、简版部件级差异索引、仅手工列变化、未登记旧版本）、锁文件对象与受阻命令报告、精确确认后再次漂移拦截，以及 `mirror-check`（同步副本延迟为待同步、未知内容为冲突）。
- 测试：test_companions 由 22 项增至 32 项（含 subprocess 走正常命令入口，覆盖丢一条名称、锁、精确漂移、提交中途失败与恢复后重验、长名称与 60 节点、人工列只变、E 盘延迟回读）；全仓 54 项中 5 项为本机既有环境错误（缺 reportlab、WSL 文件名长度限制），与本次无关且改动前即存在。
- 边界：只证明结构、名称与链接，不代表版式、分页或整册导出；未对正式业务目录、D/E 盘或已绑定业务任务做任何操作；该技能仅 Windows 受管渠道发布（platforms.json 未声明 WSL 安装），不装 WSL，不改客户端启用状态。独立验收由未参与实施的 Windows Codex 另办。
- 发布与释放：代码提交 `afa72dd`，Windows 实机运行发现并修复测试路径分隔符问题的提交 `8767bb2`，均已推送并回读 origin/main；仅按 Windows 受管渠道（platforms.json 无 WSL 安装声明）精确发布 xf-information-file-manager：源/发布镜像/安装副本/Codex/Gemini 10 文件逐项 SHA-256 一致，启用开关未变（codex、gemini），新 Codex 进程 skills/list 唯一 enabled、errors 空（无模型回合），Windows 已安装副本 test_companions 32 项通过。库结构 31（Desktop 4.0.49）不在已核验 content_hash 结构内，按脚本保留旧值未写入，cc_switch_control verify 的 db_hash_match=false 如实保留，待 CC Switch 协调升级核验后处理。恢复点 C:\Users\12070\.cc-switch\skill-backups\20261215-032108-241-custom-skills-before-sync 与 20261215-032218-114-custom-skills-before-sync。本批占用已释放；独立验收由未参与的 Windows Codex 另办，证据目录见上。
- 独验返工（task_eecec5349873，2026-12-15）：独验报告 5 项失败已修——晚期失败恢复先预检再搬动（records_after 后值证据、旧事务保守兼容、预检后变化即停）、人工列按登记快照、七列表头/格式精确合同（自定义须授权）、链接片段与外部材料绑定、preview 明示历史锁。test_companions 41 项（WSL 与 Windows 已安装副本均通过）；全仓 63 项仅余 5 个既有环境错误。提交 `c8877d3` 已推送并经 CC Switch 受管发布（备份 `skill-backups\20261215-034120-355-custom-skills-before-sync`，四处 10/10 摘要一致，新进程发现 enabled、errors=[]）。CC Switch schema 31 摘要未验（db_hash_match=false）与旧 Pillow 仅作影响核对，未处理。限制与证据见仓外 `技能续办\独验返工\返工实施报告.md`；由原独验员增量复测。
- 第二次定点返工（task_1582f7b4e6aa，2026-12-15）：关闭复验剩余两组缺陷——recover 对经管目录、PDF、配套成果、台账/目录/待核/版本说明逐对象“移走前核、移走后核实际字节、写回不覆盖”，后续对象被改或消失即停并保留外来内容，未完成写 `transaction.json.recovery` 断点、退出非零、绝不写 recovered，核定后可续办；外部出具材料的关系链接与 fldSimple/复合字段共用逐格目标绑定，内部表（显式绑定、备注T号、物理存在）不能充当外部凭据，无法核验的活链接字段拒绝。提交 `6735486` 已推送并经 CC Switch 受管仅发布本技能（备份 `20261215-035940-751-custom-skills-before-sync`，四处 10/10 一致，新进程发现 enabled、errors=[]）；Windows 源码与已安装副本 75 项均 OK，schema 31 摘要与旧 Pillow 仍仅作影响核对。限制与证据见仓外 `技能续办\第二次返工\第二次返工实施报告.md`，由原验收员增量独验。
- 第三次定点修订（task_59bf8199d278，2026-12-15）：只修复验第二次复验的经管目录写回覆盖——`recover` 的目录写回改为 restore_tree 逐条目独占创建（硬链接成位，位置已有任何对象即拒绝覆盖，上级路径与形态变化同样拒绝），断点增 `recovery.tree.written/pending`，碰撞退出非零、phase 保持 failed、不认领外来对象，核定后可续办；取走对象被同期换成目录/链接时无覆盖驻回。提交 `c429284` 已推送并经 CC Switch 受管仅发布本技能（备份 `20261215-041153-908-custom-skills-before-sync`，四处 10/10 一致，新进程发现 enabled、errors=[]）；Windows 源码与已安装副本 79 项 OK，exact tree-write-gap 经真实 CLI 注入验证。限制与证据见仓外 `技能续办\第三次修订\第三次修订实施报告.md`，由原验收员最后一处独验。
- 第四次定点修订（task_c3b0d82e0961，2026-12-15）：只修复验第三次复验的受管目录本身被普通文件占位后重试误报 recovered——recover 预检、移动前后、写回与最终核对用 shape() 区分缺失/普通目录（含空目录）/普通文件/链接与联接（lstat、不跟随）/其他，未知占位在移动前拒绝并保持原位、断点不改写，移动时才发现则仅在原位空缺时无覆盖驻回，否则保全字节与证据，均退出非零、不写 recovered；核定移存后可续办。提交 `fe66d88` 已推送并经 CC Switch 受管仅发布本技能（备份 `20261215-042444-211-custom-skills-before-sync`，四处 10/10 一致，新进程发现 enabled、errors=[]）；Windows 源码与已安装副本 83 项 OK。限制与证据见仓外 `技能续办\第四次修订\第四次修订实施报告.md`，由原验收员独验。
- 第五次定点修订（task_b41d3c7819b4，2026-12-15）：只修第四次复验的受管目录内部联接先被枚举——recover 链路的 scan/protected/scan_snapshot 增 strict 参数并改用 walk_entries（os.scandir 逐项 lstat 判形态，真实目录才下钻，联接/符号链接/重解析点/特殊对象在打开前拒绝并报位置，不列目录、不读目标），observe、take_tree、写回快照遍历、文件模板目录同用；非恢复调用保持原遍历。提交 `55b861f` 已推送并经 CC Switch 受管仅发布本技能（备份 `20261215-043620-526-custom-skills-before-sync`，四处 10/10 一致，新进程发现 enabled、errors=[]）；Windows NTFS 联接（mklink /J）探针验证 6 组位置/目标组合零枚举零读取，Windows 源码与已安装副本 85 项 OK。限制与证据见仓外 `技能续办\第五次修订\第五次修订实施报告.md`，由原 Windows 独验员增量复验。
- 第六次定点修订（task_30f93a2c45dc，2026-12-15）：只修第五次复验的旧模板快照联接被读取——recover 对事务目录、transaction.json、before 备份根下旧模板/配套成果/PDF/台账记录备份先用 check_backup_path 逐级 lstat 判形态（中间须目录、末级须文件，联接/符号链接/重解析点不跟随）再摘要或复制，所有备份来源在任何移动前先核形态与摘要，写回前再核并校验复制摘要；safe() 改为先判链接再 resolve。提交 `6ba074e` 已推送并经 CC Switch 受管仅发布本技能（备份 `20261215-044915-198-custom-skills-before-sync`，四处 10/10 一致，新进程发现 enabled、errors=[]）；Windows 源码与已安装副本 89 项 OK（1 项 Windows 文件符号链接 skip）。限制与证据见仓外 `技能续办\第六次修订\第六次修订实施报告.md`，由原 Windows 验收员独立复验。

## 2026-12-14 信息化归档技能第七次修订（恢复对象的写回前校验）

- 提交 354d3cff（基线 6ba074e）：recover 对经管快照文件在暂存处按事务清单摘要校验后才发布；所有备份来源预检记录文件标识，写回时同一句柄核对身份，摘要相同的另一物理文件、无文件标识平台均保守失败。
- 已发布 Windows 受管副本（恢复备份 20261215-050348-599-custom-skills-before-sync），待原 Windows 独立验收员独验；报告见原任务目录 技能续办/第七次修订/第七次修订实施报告.md。

## 2026-12-15 信息化归档技能第八次修订（预检绑定同一句柄、成位保持同一已验对象）

- 提交 b98dd92（基线 354d3cf）：预检摘要与文件标识取自同一打开句柄；写回暂存件独占创建并持有同一句柄直至不覆盖硬链接成位，Windows 以仅共享读取阻挡他人写入/改名/删除/替换（实测），不能证明时明确失败。
- 已发布 Windows 受管副本（恢复备份 20261215-051816-126-custom-skills-before-sync），待原 Windows 独验员独验；报告见原任务目录 技能续办/第八次修订/第八次修订实施报告.md。

## 2026-10-28 用户直接指令：飞书多维表格填报 Skill（FEISHU-CASE-20261028 v1 / B02）

- 来源：用户直接指令，Codex 派发给 Claude（Sonnet 5.5）实施；基线 main `0c90cec38eaef090176a0f41e852ca46b71844cd`。写入范围仅 `feishu-bitable/`（新）、`platforms.json` 对应新项、`cloud-docs/SKILL.md` 一行指向、本节。
- 内容：飞书多维表格建模、规范导入填报、增量维护、统计与导出对账；`scripts/preflight_bitable.py` 为标准库 JSON 预检/导出对账（只读，不调飞书接口），匿名合成数据测试 13 项。消防案卷模型只在 `references/fire-product-case-schema.md`（匿名）。
- 支持声明：Windows 工作流（`managed_wsl=false`），云端实操为 Codex 经 Ego 在测试/正式 Base 的有限观察。已实测并写入 `references/import-and-verification.md`：文本键转双向关联的一次匿名探针（唯一首列文本主键、交叉顺序两条匹配成功、双向反向数量对账一致，选“不保留未匹配”），原生日期导入导出保留，导入后须核表头首行/字段类型/长文本（说明类列曾被识别为多选而改写标点），导入入口曾新建 Base。未验证：重复键、大小写/空格/前缀匹配，多账号权限、表单提交、CLI Base 写入，公式在正式 Base 的实测。
- B11 权限经验（同主需求，文档）：实测“开启高级权限”可进入角色配置页且未见收费提示，但不等于权益核定或隔离已实现；预置普通角色默认可能可编辑全部表，须逐角色/逐表审查、成员映射与双账号验证；Codex 已将能力探针精确放弃/恢复并刷新回读，未保存新角色、未添加成员、未购买试用邀请，**八队隔离配置未完成**。已写入 `references/modeling-and-permissions.md`；本节不记发布完成。
- B10 证据层（同主需求，文档）：最终云端导出由 Claude 独立重算——七表键/原列逐值一致，反向边 314/313 完整，9 个动态字段 86 行逐格与明细重算一致（合计 259/37/65/4/187/33/7/0/9），临时新增联动与恢复均核对；导出里公式列仍是字符串，但云端指标卡求和正确，故 Skill 改为“导出序列化类型与云端运算类型分开核验”；新增键盘批量粘贴定位纪律、增删联动测试≠权限验收、链接分享需新截图回读、高级权限资格未核定。多账号权限、表单提交、官方 CLI Base 能力仍未验证；本节不记发布完成。
- B09 经验收口（同主需求，仅文档）：①被清空的单选列已据规范源按主键恢复，B08 逐格回读通过（含原空行，反向边完整）；②公式 `IF(...,"",COUNTIF)` 曾使导出数字变字符串，已改全数值 COUNTIF 并扩至 9 个计数字段，**UI 已保存、最终导出与增删联动验收仍在进行，不记最终通过**；③分组“待核实”与源空值映射、无日期子记录不推断年度、公式 0 的含义、静态快照需标注；④原生筛选视图需保存并刷新、不是权限；⑤导出查全空空壳行，清理前先核；⑥权限边界不变：未邀请/公开/购买试用，高级权限与多大队隔离未实测，表单新增测试不算权限验收。均已写入 `references/import-and-verification.md`。
- B07 经验补丁（同主需求）：正式库观察到“单选→双向关联”转换无提示地清空全部非空值，文本→关联则保留；已写入 `references/import-and-verification.md` §3：类型转换前保留导出、区分源类型、样本后仍全量回读，不把 UI 成功当数据保留，不把文本→关联结论推广到其他类型。
- 当前状态（B10 收口）：Claude 主力分析、规范化、Skill 实施和最终数据独立复算；Codex 完成云端实现、9 项统计增删联动与恢复、四个视图保存后刷新、案卷→检查→产品连续浏览及分享范围刷新回读。原列与两级反向边、774 格公式均通过。根 Codex 完成源差异审查；脚本未改，沿用 Windows/WSL 13 项测试及本轮 quick_validate、git diff --check。进入本轮精确提交推送与发布；准确提交、安装摘要和独立客户端发现以本批仓外回执为准。Claude 占位已释放。上面的未完成表述为当时批次状态，当前以本行及 B10 为准。

## 2026-10-27 用户直接指令：WPS 原生派生名称去敏返工（v3/a5 / R2）

- 来源：原用户已授权 WPS-MEMBER-SKILL-20261027/v1 全链路，现行 specVersion=3；Claude g3 对 `de0a033ee964350dcbca148361fb44b734af568c` 的正式审查事件 `wps-v3-a3-review-rework-01` 要求修正 R2。上一版11组 Windows 定向检查通过，但产物/未绑定名称汇点实际泄漏，Claude另确认资源和ZIP条目汇点；本节不把该批写成 accepted。旧失败、Windows/Claude原证据和旧已发布 v2/a2 均保留。
- 本批为正式 attempt `WPS-MEMBER-SKILL-20261027-v1-a5`，executionId `dispatch-cc6e50d9c5d67b67b38054e1d3a7fc95`，仍由原 WSL Codex `01a15701-c0b2-7c12-ab6b-9e9256ce3e92` g1 单写。a4 未起新回合且已由 main 按原协议 stop/资源对账/restart 结清，证据 `D:/12070/Documents/工作台管理报告/WPS会员功能Skill-20261027/02-25-entry/A4_SETTLEMENT_READBACK.json`；本批不重放旧预留或更换入口。已完成本批 delivered→snapshot→started。
- 现场起点 main/实时远端同为 `de0a033ee964350dcbca148361fb44b734af568c`，工作树干净；正式 expectedSource 为该返工基线，冻结 spec 中的 `6e755933` 是旧已验收基线。全局、项目、协作及 Skill 规则摘要与本线程已读版本一致，实际本回合仍 never/danger-full-access；不宣称热加载。
- 仅改封装、对应测试、runtime.md 和本交接。持久化/stdout 前用原始观察的复制视图，保留请求解析后的输出范围前缀及精确请求路径，只对原生相对名称去敏，覆盖 artifacts.path、resources.path、ZIP条目名与 unboundFiles；原生事件的已知路径字段同样区分公开路径与派生名称。共享资源对象不原地修改，每个派生字符串每个出口只处理一次，回读不按新密码再次处理。
- 展示路径/ZIP条目明确标 pathRedacted/nameRedacted，另有 nativeNamesRedacted/unboundFilesRedacted；实际文件、Markdown引用、ZIP原件不改名或改写，真实摘要/大小/CRC保持。去敏展示值不是可用路径，无可逆映射，可能不能唯一定位，须在授权 outputScope 内本地按原回执和摘要核对，不重放。长密码和合法短密码0/a均覆盖，键、status、requestIdentity及已知请求路径保持精确。
- 新结果标 nativeNameViewVersion=1；缺标记的旧 schema2 结果可能已有R2原生名称，旧密码不可从新请求推断，故只回读有限 unknown/preNameViewRecord 提示，不返回旧正文、重写原件或执行。R1身份、schema2意图/fsync、argv传密、非秘密冲突、同号改密码不重放、schema1安全回读不退回；共35个顶层函数相对本批基线逐段复核未变。
- 自测：WSL Python3.14.4 的5项针对性方法通过，涵盖11个名称汇点场景（文件/Markdown资源/ZIP×长密码/0/a，以及非零/超时）、3个公开请求路径场景、2个短密码新解释器场景，最终源字节共产生16份真实自建进程回执；另有共享对象复制/单次处理与旧schema2原件/mtime不变用例。日志 `implementation/secret-hardening-a5/targeted-self-tests-final.json`；前一候选日志保留。13份冻结输入、a3已过11组与旧v2/a2证据仅按SHA绑定复用，不重跑原生28help、旧17组或完整28项套件。
- 原规格活动报告仍为 `/srv/work/tasks/WPS-MEMBER-SKILL-20261027-v1/formal-v1/implementation/secret-hardening-a3/IMPLEMENTATION_REPORT.json`；本批报告原件及提交号、父提交、推送/实时远端、9项交付摘要、runtimeIdentity、真实权限/解释器、保护对象和未测层，统一回读 `implementation/secret-hardening-a5/IMPLEMENTATION_REPORT.json`（同一任务formal-v1根）。旧a3报告已核SHA `ea3be9f3a28cd33a14cc862405caf23c2addf1ff397980d523869aa9a93ef9d0`，冻结于 `formal-v1/non-wps-tests/secret-hardening-a3/FROZEN_IMPLEMENTATION_REPORT-v3-a3.json`；仅按本批授权原子更新活动报告，旧件不改。正式交付回执为a5同目录 `DELIVERY_COMPLETION.json`。
- 用户“先只查接口，我继续使用”仍有效：无WPS/COM/GUI/转换/编辑/AI、共享进程控制或真实资料外传。CAD缺图失败、OCR变化/photo2pdf兼容部分、CAJ及新封装原生转换/COM/AI/窗口隔离未验均保留。AGENTS/CLAUDE、其他Skill、cloud-docs/README/platforms、忽略pyc、安装副本/旧脏检出及原terminal_unknown不动。交接在末次提交前定稿释放，最终push后不再追加源码/交接差异；delivery进入review即停写，由main组织准确新字节的Windows独验和Claude审查，accepted前不发布，原03-05后续仅更新wps-office。


## 2026-10-27 用户直接指令：WPS 密码身份增量修正（v3/a3）

- 来源：用户已授权 WPS-MEMBER-SKILL-20261027/v1 的探索、集成、交付及独验，主责将原密码保护目标内 R1 缺陷纳入现行 specVersion=3 / attemptId=WPS-MEMBER-SKILL-20261027-v1-a3；原 WSL Codex `01a15701-c0b2-7c12-ab6b-9e9256ce3e92` g1 单写者，executionId `dispatch-b68564e44889fc9d8191b3729800b4d3`。已沿原协议 delivered→snapshot→started，不重放旧 claim 或管理批次。
- 基线：`6e7559338baf2db92efcb54b21955768e7016339`。原 v2/a2 accepted 及 Windows 已发布基线按现行任务单保留，不回滚、不重装或重跑旧业务；源码开始时 main 干净。旧交接、历史回执、原 terminal_unknown 及其批次映射缺口保持，不据本次修正解除未知。
- 最小改动仅 `wps-office/scripts/wps_cli.py`、`wps-office/tests/test_wps_cli.py`、`wps-office/references/runtime.md` 与本交接：新记录采用 schemaVersion=2 / requestIdentity，身份只取非秘密字段与固定秘密存在/形状标记，任何深度的密码子树均不参与；同号改密码只回读，非秘密变化（含 evidenceDir/水印文本/秘密存在或形状）明确冲突，先于任何子进程。旧格式只返回有限 unknown 提示，不比较/返回旧含密摘要，不改写或重放原文件。
- 密码不再参与公开身份或结构化元数据的替换；原生回显载荷和 stderr 仍去敏。合法短密码 a/0 不破坏键、状态、摘要与回读；原生 argv 传密、排他 fsync 意图和超时/未知保护保留。固定28命令目录及31个其他顶层函数逐段比对未变，含参数校验、argv、进程捕获、原生帮助探测、事件绑定和产物边界。cloud-docs、platforms.json、README、AGENTS.md、CLAUDE.md、安装副本/缓存未改；忽略的 pyc 原字节和时间保持。
- 本次自测：WSL Python3.14.4 的11项必要用例通过，覆盖两个不同合成密码、批次仅一个密码变化、open/edit/source、嵌套身份/拒绝、秘密与公开文本/路径碰撞、不同 evidenceDir、合法短密码在新解释器的 stdin/stdout 与持久 JSON、旧记录字节/mtime 不变，以及真实自建子进程超时/非零/崩溃/并发不重放。最新测试原件 `targeted-self-tests-final.json`；先前候选测试也保留。旧17组 Windows 离线独验、28项 WSL 用例、16项管理器与原生28帮助证据仅按 SHA 绑定复用，未重跑，不能替代本次新字节的 Windows 增量独验。
- 当前用户“先只查接口，我继续使用”仍有效：本轮未启动、附着或控制 WPS/COM，未转换、编辑、GUI、AI 或结束共享进程。CAD缺图仍为内容失败，OCR变化/photo2pdf兼容为部分通过，CAJ、新封装原生转换/COM/AI/隔离窗口及会员权益未验。离线合成进程不冒充真实 WPS。
- 本批最终提交号、父提交、精确推送/实时远端回读、全部8项源码 artifact 和入口/测试/catalog 摘要、真实宿主与权限、自测及旧证据复用，统一回读 `/srv/work/tasks/WPS-MEMBER-SKILL-20261027-v1/formal-v1/implementation/secret-hardening-a3/IMPLEMENTATION_REPORT.json`；正式 delivery 回执在同目录 `DELIVERY_COMPLETION.json`。交接于最终提交前定稿，最终 push 后不再追加源码/交接脏差异。
- 交付进入 review 后停止写源，未实施 Windows Codex 对同一 runtimeIdentity 的准确源字节做针对性子进程独验，Claude g3 正式审查；验收前不发布。后续仅原03-05维护者精确更新 wps-office，本轮不重复 cloud-docs 或操作安装目录。当前源码自测通过不代表新版本独验、安装发现或业务验收已通过。


## 2026-10-27 用户直接指令：WPS 会员能力 Skill WPS-MEMBER-SKILL-20261027-v1（v2/a2）

- 来源：用户授权探索、集成和受管交付；优先 Claude Opus5.5/max 的型号已验证，但原受管临时实施消费者不可用，按用户“如果不行就codex开发”由原 WSL Codex `01a15701-c0b2-7c12-ab6b-9e9256ce3e92` g1 实施。唯一源码不变，基线 `005fadf4578a0c7e3066eccbb47f40ef7102b6df`；正式 executionId `dispatch-ac5419d7dcfbdbae75c4811800249520`，只沿原协议事件交付，不改长期 provider、模型默认或客户端开关。
- 本轮用户最新“先只查接口，我继续使用”覆盖旧七包中的实际转换/GUI测试要求：未创建或附着 WPS/COM 实例，未转换、编辑、AI 或操作/结束共享窗口与进程。当前暂停不固化为 Skill 永久禁令。此前“不新增 WPS 通用 Skill”的旧决定仅在本次明确的新 Skill 目标内被覆盖；全局规则和其他项目不改。
- 范围：新增 wps-office 的入口、两份按需参考、标准库封装及离线测试；最小更新 cloud-docs 本地/云端分流、platforms.json、README 与本交接。Windows 专用且 managed_wsl=false；不编辑安装副本、旧脏 Windows 检出或插件缓存，不安装到 WSL。
- 行为：固定28命令及逐命令参数；argv不经shell，输入和水印摘要、云授权依据与输入摘要绑定；全新独占输出范围、禁止覆盖、目录/Markdown/ZIP边界；主机级runId排他持久意图、未知不重放、密码全出口去敏；只管理本次CLI句柄。catalog/probe/run均有实际可调用帮助，不开放install/login或通用编辑透传。
- 自测：WSL Python3.14.4 的28项离线行为测试通过，覆盖实际自建子进程、并发仅一次、超时/非零/部分失败/缺产物、事件与产物绑定、密码、目录替换与资源边界；27份冻结原始响应逐字节回核（实际26种命令，cad2pdf另有finish证据，CAJ未测）。现有管理器16项通过；两项Skill格式、UTF-8/引用/语法与Windows平台拒绝门禁通过。原管理器历史已知失败在当前基线未复现，未越界修复。
- 质量及待测：CAD回转缺图为内容失败；OCR字符/排版变化、photo2pdf解析器兼容差异为部分通过；新封装真实原生转换、多输入/改名/错误形态、Windows具体参数/路径行为、COM、保存重开、窗口隔离、AI和会员权益未验。本次源码自测不冒充原生WPS或Windows独验。
- 本批提交号、父提交、准确远端回读、最终文件摘要、实际宿主/解释器/权限、观察和交付artifact集合由 `/srv/work/tasks/WPS-MEMBER-SKILL-20261027-v1/formal-v1/implementation/IMPLEMENTATION_REPORT.json` 回读；自测原件 `self-tests-commit.json`、格式检查和协议请求/响应均在同目录。正式 delivery 后由未实施 Windows Codex 跑离线独验，原 Claude reviewer 独立判断；review接受前不发布，Windows精确发布/发现由原03-05维护者完成。
- 原 terminal_unknown 及其批次映射缺口保留，本次未解除、重放或覆盖旧任务，不给无冲突工作新增永久冻结；原固定自动化、恢复引用、AGENTS.md、CLAUDE.md和账号保持。最终交接已定稿并在末次源码提交前释放首行；不在最终推送后追加交接脏差异。

## 2026-10-27 用户直接指令：流量任务迁移及旧 WSL 入口清理

- Windows/Ego 迁移已发布提交3139ec6bfd473bf318205f5f4dc46ebc1083e8b5；用户后续明确要求清理相关WSL项目、会话和目录。本批仅修正server-traffic-sync入口与运行恢复说明中的旧“暂停/目录保留”状态；原WSL任务及目录已删除、会话归档，恢复位置以现行03-10交接为准。
- 现行Windows真实两站同步及八份订阅核验已通过，原业务代码不再变更或重复采集。03-08编号保留、应用移除留用户操作。受管发布按同一Skill精确同步到Windows/WSL，保留客户端开关，核对逐文件摘要及新进程skills/list；本批提交号、发布与发现回读见D:/ws/05-temp/20261027_server-traffic-win-migration/wsl-retirement/skill-publication.json。业务清理细节只维护03-10唯一交接。


## 2026-10-26 用户直接指令：消防产品标准维护 FIRE-STANDARDS-20261026/v1

- 用户要求修正当前业务疏漏、优化对应 Skill、每周更新并控制磁盘与清理，浏览器优先 Ego。实际源码实施者 Windows Codex，唯一源仓不变，基线74429966b6f3df6537ede7ad3777a7db836bf6b9；本轮仅 xf-product-standards、platforms.json 对应依赖及本交接。
- 变更：官方元数据校验覆盖无PDF版本、缺件完成转入research_history保留原因、认证范围及证书转换证据独立、退出范围保留PDF并排除当前统计；Ego默认、只读周计划、离线盘退出及清单式临时重复件清理。周期维护通过用户授权的Codex当前会话每周自动化，未新增常驻服务或WSL安装职责。
- 验证：Windows Python3.12 + fitz回归27项；含坏元数据、已入库待办、离线盘、越界路径、范围/参考共享副本、失败/恢复材料不清理与坏清单回执。Claude独立只读审查会话501506cd-8a8c-4a9e-b248-c4a01d30e3a0发现的阻断已修，增量复核无阻断；该审查未运行Windows测试，不代替正式业务验收。
- Windows Codex实际正式库构建与校验：保留687个来源产品、277版本、267份PDF副本/152份不同PDF，44条已入库缺件转历史，仍缺125份，CCC当前39项+退出5项保留；11份临近实施标准经Ego实际核对。一次官方全文下载返回0字节，未入库，失败材料/续办入口保留。全库状态核对基准未虚增。
- 源码提交号、受管精确发布、客户端开关与新进程发现、周任务及业务最终回读见仓外 D:/ws/05-temp/20261026_fire-standards-maintenance/release-receipt.json。正式业务唯一状态沿D盘资料库PROJECT_HANDOFF.md；本源仓不存业务JSON/PDF。只发布Windows受管xf-product-standards，不装到WSL，不修改其他Skill或旧遗留检出。


## 2026-10-23 用户直接指令：能力整合 CAPABILITY-MERGE-20261023/v1 阶段2（实际写者 WSL Claude）

- 来源：用户直接指令及明确“还是让 claude 执行包括项目优化合并”；Codex 协调与独立验收，范围与审查纠偏见仓外 `D:/12070/Documents/工作台管理报告/能力整合-20261023/`（任务范围.md、PHASE1_REVIEW_AND_PHASE2_SCOPE.md）。本节写入期间的唯一源仓写者为实际 Claude 会话 `1588e8b8-933d-44db-a6c1-60efa553e496`；本地候选提交后释放，其他脏文件无。
- 本批源码：`playwright-browser-control`（并入 playwright/playwright-interactive/webapp-testing，新增隔离模式 `scripts/isolated_cli.py`、修复 with_server 残留服务缺陷）、新 `native-gui-control`（Cua/Windows-MCP 双后端路由）、`cloud-docs`、`notion-workflows`、`cloudflare-platform`、`github-flow`、`security-review`、`research-data-ops`（并入 macro/okxnew×2，三旧目录已移除）、`video-intake`（视频唯一核心，`bilinote-video-note`/`video-download` 降为兼容桩，旧脚本路径与 `references/local-config.json` 保持供 Slack 机器人使用）；`platforms.json`、README、`obsidian-notes`（去 json-canvas 指引）、`windows-from-wsl`（指向统一入口）、`summarize-link-note` 文案同步。
- 阶段3已执行（实际写者 WSL Claude，回执仓外 `D:/12070/Documents/工作台管理报告/能力整合-20261023/claude/stage3/STAGE3_RESULT.md`）：推送 6e8ae68 并实时回读一致；WSL/Windows 受管发布 15 个 Skill 三方摘要一致；旧入口发现降级（Windows 启用 96，精确 29 个关闭）；json-canvas 精确卸载（Windows CC 行 124，`.canvas`/vault 未动）；MCP 精确删除 Windows `windows_mcp`、`cua-driver`、WSL 四个 `playwright-*` 及 CC `windows_mcp` 行；机器人旧路径兼容入口已装（契约检查与 03-05 测试 68 项通过，机器人配置/服务未动）；01-08 AGENTS.md 两行文案同步。未做：机器人 `bilinote_script` 切到新路径并重启（03-05 负责人窗口）、`C:\Users\12070\.codex\AGENTS.md` 文案（Codex）。
- 验证与回执：仓外 `…/claude/stage2/`（STAGE2_RESULT.md、receipts/）。已知既有失败：`scripts/tests` 的 `test_all_source_entries_have_platform_declarations` 因 `pyweixin-rpa` 无平台声明在基线 HEAD 即失败，本批未处理。

## 2026-10-20 新增 windows-from-wsl、claude-session-ops 两个 Skill

- 源提交：`f14d0d6975731aac85ba1b973e6824b661823cfa`（`f14d0d6`），已推送既有 `origin/main` 并实时回读一致。新增两个 Skill 和最小只读检查脚本，仅同步 README 与 platforms.json；按现场使用仓库根目录布局。
- 验收：格式、UTF-8、引用、脚本实跑与受管管理器验证通过；源文件、安装副本和发布记录哈希一致。新 Codex 进程在源仓及工作台目录均发现唯一 enabled 入口，`errors=[]`，未启动模型回合。
- 发布记录：`/srv/work/host-baseline/skill-releases/20261020T015629912725Z`。
- 完成回执：`/srv/work/tasks/2026-10-19-two-skills-01a15701/outputs/completion.json`。Claude 链接已通过指定同步脚本完成并回读确认，分别指向本机 Codex 受管安装副本。
- 真实业务会话创建、派发、归档以及 Windows 界面和设备操作未执行；本次 Skill 发布验收无未完成项。本轮仅补写交接、单独 docs 提交并推送既有远端，不重跑发布；补录提交号与推送回读记录在同任务目录 `outputs/handoff-closeout.json`。
- 本项目收尾规则（用户本次明确）：以后每个任务结束都必须在 `PROJECT_HANDOFF.md` 写一条，包含提交号和回执路径；当前提交号需避免自引用时，由该回执记录并可回读。

## 2026-10-20 用户直接指令：Codex 项目管理 Skill 与前台规则

- 用户要求：前台操作优先少用但不另行询问；将项目改名、路径迁移、项目登记与会话重建整理为 Skill，并给 WSL Codex、Claude 安装。该请求不触发真实项目迁移或会话重建。
- 新增 codex-project-manager，保留一份跨平台流程；4 份按需参考分别覆盖桌面名称、目录/登记迁移、会话/绑定和历史证据。声明平台与 WSL 受管名单已补齐。桌面和独立 app-server 项目身份、归属和执行目录分别核验。
- 只读名称核验器在 Windows 通过 14 项检查及 27 项真实改名回执复核；WSL 完成初版 10 项检查，最终修订测试与安装发现按本轮发布回执验收。独立行为试读 4 场景通过，并修正错误标记漏检和混合远程项目输入边界。
- Windows 全局规则与 WSL 共享规则明确：已授权任务后台不可用时可短暂前台操作，无需再问；保留用户本次明确不抢焦点/禁止前台的限制。WSL Codex 链接与 Claude 导入均回读到同一规则源；未启动模型或重启服务。
- 源仓先核对并整合远端 26b3645，保留既有 MarkItDown WSL 变更；本轮只发布 codex-project-manager，不顺带升级其他 Skill。Windows 使用 CC Switch 精确发布，WSL 使用现有受管发布器，Claude 沿既有链接机制。
- 用户追加统一 Codex 默认完全控制，随后明确已有会话可由本人手动修改。本 Skill 补充创建/续接/重建及自动化绑定的权限回读，区分只读行为与受限沙盒、全局默认与旧会话覆盖；不直接改内部状态或正在执行回合。首版双端 14 项检查和安装发现已通过，追加仅为流程文档，最终发布仍沿同一精确 Skill。
- 最终源提交、实时远端、Windows/WSL/Claude 安装与新进程发现、恢复点及未验收层级统一记录于 Windows 仓外 D:/12070/Documents/工作台管理报告/Codex项目管理Skill-20261020/completion.json。未出现成功回执前不把计划发布写成已完成；无需为记录提交号改写同一载荷。

## 2026-10-19 用户直接指令：Claude 独立能力补齐中的 MarkItDown WSL 适配

- 本次只改 markitdown-local/SKILL.md 与 platforms.json；原 convert.py 不变。Windows 原路径保留，WSL 使用协作项目独立文档环境的 MarkItDown 0.1.8。受管平台增加 WSL，不宣称其他 Linux 已安装。
- 已用虚构 Word、Excel、PPT、PDF 四格式实跑同一 convert.py：全部提取中文成功、源文件 SHA256 不变；已有输出被拒绝覆盖且内容不变。测试证据在 /srv/work/tasks/2026-10-19-claude-capability-upgrade/markitdown-publication/acceptance/receipt.json。
- 源仓先从已核对干净的 4bd9ab8 快进到远端 2d1f46f，保留其中其他 Skill 的 5 个提交；本轮仅提交上述两文件及本节，精确发布 markitdown-local。发布提交、远端回读、安装/发现证据与恢复点由同任务目录 publication.json 记录，未有成功回执前不视为完成。
- Windows 安装副本本轮不变；WSL Claude 通过既有同步脚本链接受管 Codex 副本。源码、安装、发现和模型调用分开验收；Claude 实际调用按主任务 19:00 安排执行。

# 2026-10-18 路径迁移收尾交接

状态：六仓路径提交及双端受管安装验收完成。更新时间：2026-10-18T17:35:39-07:00。
线程 ID：`01a14f63-00e3-7d12-97f0-b5f9e6904eff`。
本仓 `/srv/workspaces/02-software/02-25-custom-skills`；WSL 用户 zhangzhen，CODEX_HOME `/home/zhangzhen/.codex`。

## 授权与执行范围

仅提交六仓本次迁移路径差异；只有 custom-skills 推送既有 dmdmwshr/custom-skills main。Skill 安装通过 WSL 发布器与 Windows CC Switch，未直接编辑安装副本；未改业务逻辑、Codex config.toml、并发 workbench/slack-workbench 项目及其配置，未重启相关服务。Claude 同步仅运行指定脚本管理 Skill 链接。原历史备份与未知回执保留。

## 提交结果

六仓路径提交标题均为 `chore: 迁移到新目录规范路径`；交接记录单独提交。

| 仓库 | 本任务路径提交 | 远端处理 |
| --- | --- | --- |
| 02-23-itpg-platform | `2e45ff080f86a2052e3b028934f46598481f8070` | 未推送 |
| 02-27-macro-strategy | `619363780544c18c2b636eba96560459bf5b32dd` | 未推送 |
| 03-02-claude-codex-collab | `4bd11dbdca722b1d0e90a6686665915b96def321` | 未推送 |
| 03-03-codex-host | `983be602ba92dfe1261fb59dee10a03090389fa0` | 未推送 |
| 03-08-server-traffic-sync | `a0974ebe24474b515802625d3cf2ddfbcb62c2ce` | 未推送 |
| 02-25-custom-skills | `d6d1249f2c3957266b63d261ac7f09eaa5da94c6` | 已推送既有 main |

custom-skills 初次发布提交为 `29aad6dcb121405bf7ec7b0258ee3fa36903bd2b`（单独交接提交），git ls-remote 已确认。本文为最终验收说明的独立逻辑提交，不改变 Skill 载荷；提交后 WSL 发布登记对齐最终源提交，Windows 同步最终说明并核对载荷不变。最终 HEAD、实时远端、最后安装源提交与发布目录见仓外 final-verification.json，避免将本文的自引用提交号写成不可能稳定的值。

六仓在本文提交前均已回读干净。协作仓另有并发任务的后继提交 `5426336ba5942bcba5f52172d544c95f04f32425`，直接继承本任务 `4bd11db`；该并发提交已保留，未由本任务推送。最终六仓状态再次记入 final-verification.json。

## 审查与修正

初始 41 个文件逐仓 diff 审查；逐文件确认备份等于原 HEAD、迁移结果可由原前缀替换规则重现。信息化仓三处历史 legacy 引用被错误带入新源码根，已按备份恢复，未迁移历史数据。

custom-skills 原 17 文件及交接精确备份后，从 62961da 快进同步远端 20 个既有提交至 75ecfbe，再重应用迁移规则。最终只修改 21 文件、29 处路径，涉及十项 Skill：applio-rvc-manager, bilinote-video-note, comfyui-production-manager, obsidian-notes, personal-memory-on-demand, playwright-browser-control, pyweixin-rpa, summarize-link-note, wsl-backup-audit, xf-information-file-manager。未 stash/reset/clean，未丢弃未知修改。

## 验收证据

- 六仓 UTF-8、相关 Python 语法/JSON、diff --check 和精确暂存检查通过。
- 十项 quick_validate、55 项本地引用通过；421 个跟踪文本文件旧根检索零命中，不含 Git 历史。
- personal-memory-on-demand/scripts：`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v test_memory_config`，5 项通过。
- comfyui-production-manager/scripts：`PYTHONDONTWRITEBYTECODE=1 python3 test_delegate_model_downloads.py`，9 项离线测试通过，无真实下载或远程传输。
- Windows 重跑只读预检：候选脚本哈希与 WSL 审查版本一致，PowerShell ParseInput 无错误，7 个目标目录存在。
- WSL 精确安装 personal-memory-on-demand（7 文件）与 playwright-browser-control（26 文件）；受管预演、apply、verify 通过，33 文件的源/安装/发布记录一致。新进程各发现唯一 enabled 入口，errors=[]，model_turn_started=false。首次恢复点 `/srv/work/host-baseline/skill-releases/20261019T002951195197Z`；最终提交锚点回执另见 final-verification.json。
- Windows 主机 DESKTOP-K65KC17、用户 12070。源仓干净并与确认发布提交对齐；CC Switch 对上述十项执行 -WhatIf 与真实同步，十份物理 Codex 副本同步成功。源/CC Switch/Codex 三方共 101 文件 SHA-256 一致，来源登记为 dmdmwshr/custom-skills/main，enabled_codex=1；各客户端启用开关和既有 content_hash 与数据库备份相同。独立 Codex 进程发现十项唯一 enabled 入口，errors=[]，未启动模型回合。
- Windows 自动备份：`C:\Users\12070\.cc-switch\skill-backups\20261019-083121-009-custom-skills-before-sync`；含安装旧副本及 SQLite 在线备份，未删除。
- `/srv/work/claude-codex/sync-claude-skills.sh` 成功；13 个 Claude Skill 链接逐一回读，精确指向 Codex 安装入口，目标 SKILL.md 存在，保留未动 0。
- WSL Codex skills、Windows CC Switch skills 与 Windows Codex skills 三个根运行 grep -rIlF：旧根零命中、stderr 空；排除 .git、__pycache__、pyc。grep 退出码 1 表示正常零匹配。模式涵盖迁移旧短名和 Windows 旧根的反斜杠、JSON 转义、正斜杠及挂载路径形式；不篡改 Git 历史。

## 历史断点与剩余项

原只读预检在本地 stderr 解码时发生 UnicodeDecodeError，该旧调用仍 UNKNOWN，回执没有被新成功结果覆盖。Claude 修复字节采集包装器并保留原版；用户明确授权重跑一次。本任务改用较短的只读请求，产生独立成功回执。缺少交接文件不算失败，已按用户要求新建。

无剩余功能、安装或迁移验收项。最后交接提交后的 Git、源锚点及安装回读以 final-verification.json 为最终事实；本次不验收或启动这些 Skill 的业务任务。仅更新已有 Skill，不触发软件首次安装或新顶层项目盘点。

## 回执与恢复点

统一回执根：`/srv/work/tasks/2026-10-18-workspace-migration/closeout-01a14f63`。原迁移 outputs、backups/files 保留。

- migration-audit.json、reviewed-files.json、各仓 patch、repository-commits.json：初始审查及五仓本地提交。
- custom-before-integration/、custom-upstream-before-path-fix/、custom-path-changes.json、custom-commit.json：精确备份及 21 文件路径提交。
- skill-validation.json、offline-test-0/1.json、prepublish-verification.json：格式、离线测试与引用。
- publication-push.json、wsl-publication.json、windows-source-sync.result.json、windows-manager-dry-run.result.json、windows-manager-apply.result.json：首次发布与自动备份。
- windows-hash-verification.result.json、windows-discovery.result.json、claude-skill-sync.json、old-root-scan.json：哈希、登记、发现、链接及旧根检索。
- final-verification.json 及 final-* 回执：最终交接提交后的源锚点、实时远端、六仓清洁与载荷一致性。
- command-failure.json、stopped-state.json、handoff-before-publish.md：历史失败与原未知边界，未覆盖。

回退只处理本任务精确差异，先核对现有内容是否仍属于本次版本，保留后续用户修改、并发提交和未知状态；不以旧备份覆盖活动数据。

## 2026-10-22 用户直接指令：诊断 Skill 单次被动采样与五类操作卡

- 用户授权实施“多需求协作、Claude 按需使用与长期维护方案”。本源仓只认领 `codex-local-state-diagnostics/SKILL.md` 与新增 `references/passive-maintenance.md`；Windows 采样器实现由 03-05 原项目负责，不复制源码或新增服务。
- 载荷提交 `6075c21b3e886d862ca933aa0ca52932a3fbbe85`，Claude 窄返工提交 `60011414480186603da7eeacae997e749f3aecd5`。新增人工单次 `--passive` 路由与模型断连、看似卡住、工作空间/会话加载、工具慢操作卡；主动诊断及获授权修复分别处理。旧缺失 Skill 引用改指项目规则与 03-02 唯一协作规范，不改默认角色或权限。
- 源格式、UTF-8、引用及原有 8 文件摘要保全通过；真实 Claude 已核两处返工与冻结摘要，源规格通过。工具独验、远端同步、Windows 单 Skill 安装及新进程发现按仓外 `D:/12070/Documents/工作台管理报告/按需协作实施-20261022/skill/completion.json` 分层记录，未取得对应成功回读前不能称完成；本条不替代发布回执。
- 受管同步沿现有 CC Switch，限定这一 Skill，保留全部客户端开关与历史备份。当前 CC Switch 4.0.16/schema 20 的实际登记代码在隔离副本验证通过，新增客户端字段及 content_hash 保持；活跃数据库未用于该测试写入。
- 本次全部恢复点、源规格独验、受管发布备份、逐文件三方摘要和发现结果留仓外；本交接提交号由同一 completion.json 记录以免自引用。没有启动模型业务、修改运行配置或新增定时诊断。

## 2026-10-22 用户直接指令：项目启动登记与浏览器约束（WB-FLOW-20261022/v1）

- 本轮唯一源写域为 `codex-project-manager` 与 `playwright-browser-control`，载荷提交 `1be38703a3613d458c8bab89a3f2025772173200`，仅三文件说明/启动模板修改。准入后由目标聊天核对人工添加的应用身份、目录、分区和实际权限，引用03-01唯一 `PROJECT_REGISTRATION.md` 与 `status/ensure` 完成自身登记并回原交接继续已授权工作；不复制总表或请求实现。
- 浏览器保留Chrome、账号资料、副屏及后台约束；一次未发现/连接失败先核原入口，不切Edge或借Seth替Default、新建运行根掩盖缺口。引用03-05默认离线预检，配置检查、显式运行、业务登录及物理清理分别结论化，不把旧缺失写为当前故障。
- Codex root 已独立核对三文件及权威接口并PASS。03-01登记依最新r2独验通过，r1失败与旧冻结保留；浏览器工具独验和当前运行配置观察也分层留证。源、提交推送、Windows精确两Skill安装、三方哈希、七客户端开关/其他110行保护及一次无模型新进程发现，以仓外 `D:/12070/Documents/工作台管理报告/治理完善实施-20261022/tools-skills/RELEASE_COMPLETION.json` 为最终发布指针；此条不替代尚未取得的发布回读。
- 工具/Skill资源盘点为派生候选，权威仍为既有项目总表和CC Switch；MCP三缺口仅列后续维护候选，不授权安装、启停、卸载或第三Skill修改。未进行浏览器连接/凭据调用、MCP启停、业务运行或自动化变更。Windows发布不证明WSL、Claude安装或旧聊天热加载。
- 本轮精确源基线、独验、安装前数据库只读摘要及发布自动备份均保留；回退先对账后续修改和实际引用，只处理本轮精确载荷，不覆盖活动数据。

## 2026-10-22 用户直接指令：整个Codex工具链核查与修复（TOOLCHAIN-20261022/v1）

- 用户要求覆盖全部Skill/MCP用途、相似项主备与合并删减、正常失败重试和本轮自有UI收尾，并减少重MCP常驻；凭据沿现状，不进行密钥库改造。工作台按所属范围协调，本源负责人只写本轮Skill文案与精确CC开关，不接管业务。
- 本轮自有文案提交 `9fbc17182b339d8727ee7e2b27725f939f66c0aa` 已推送既有origin/main并实时回读一致：browser可选诊断、Chrome主/Edge经核备用、普通读取/未派发的有界恢复与未知写入对账；Comfy同地址只读health瞬时失败最多补读一次，映射补当前0.52.205及03-05现有入口引用。自有B1片段及B2文案由未实施Codex独验PASS，未把外部实现或本轮文案当真实新后端验收。
- 另有用户安排的浏览器参数预检并发修复，主责可见聊天 `01a16182-8841-7cc1-b99b-0582bbfc2d78`。用户已明确“请协调后合并”；其已完成参数预检精确提交 `de34f00e73abca3431780be41de7204150692e1e`（父9fbc171），31自检与15独验通过并释放源/index写权；本负责人继续必要的无参数snapshot/readback失败分类修复，12隔离自测及未实施Codex14独验通过，保留其参数预检AST。双方变更沿原main统一精确同步browser+comfy。此前未知外部差异已固定保存，本轮自有提交排除其run-code段/脚本/测试，原工作副本保留；不得覆盖、stash或假clean绕过发布条件。
- 当前状态：载荷提交 `c320f6d3386bd392c82f4e9c9aeb7e3328115c9b`（父de34f00）已推送并实时回读一致，源main清洁后沿原受管脚本精确同步browser+comfy完成。browser28文件、Comfy5文件在源/CC安装/Codex三方逐文件摘要一致；全部112条登记的7客户端开关不变，非目标110条整行及10个源登记不变。双cwd新CLI分别发现两个目标及官方pdf唯一启用、旧pdf禁用、零加载错，自有进程退出；既有活动聊天热加载、WSL/Claude发布不在本轮验收层。新代码仅使同身份、无未决业务失败的无参数读取错误可正常再读；旧unknown/readback_required、metadata/进程/成员变化和写入失败不解锁，不自动重连或重放。 源代码增量已由未实施Codex14隔离用例独验通过；参数预检31自检/15独验及先前真实Chrome/Edge自有页循环证据复用，未追加真实浏览器或业务测试。同步恢复点为 `C:/Users/12070/.cc-switch/skill-backups/20261022-225208-498-custom-skills-before-sync`；最终发布分层回执为同证据根 `RELEASE_COMPLETION.json`，只补本交接的后续提交不改变载荷，不重复同步。同步继续既有CC受管入口，源/安装/Codex文件树及新进程发现分别验收，Windows成功不代替WSL/Claude。仓外唯一状态和回退指针：`D:/12070/Documents/工作台管理报告/工具链核查修复-20261022/skills/RELEASE_STATUS.json`。
- B3已单独完成：只将 `openai/skills:skills\.curated\pdf` 的enabled_codex改0并新增旧pdf精确路径的Codex禁用项；官方pdf插件启用保留、112行除该字段外不变、其他客户端和安装/符号链接保留。双cwd新CLI旧pdf=false、pdf:pdf=true、零加载错，自有进程退出；未宣称旧活动聊天热加载或内存改善。已有SQLite在线备份、原配置/安装/链接证据；回退仅恢复精确开关及该路径覆盖，不整库/整配置回灌。回执：`PDF_DISABLE_DRY_RUN.json`、`PDF_DISABLE_APPLY.json`、`POST_B3_SKILL_DISCOVERY.json`；独验在同需求rules/review/B3_POST_APPLY_REVIEW.json。
- 全量派生能力清单与相似族矩阵保存在同一skills证据根。系统官方openai-docs/creator/installer已刷新启用发现；缓存旧版及pptx无安全删除证据而保留。Cua为工具自身官方Skill包、kdocs为CC第三方源，未直接编辑安装物；03-05已补现有Cua短生命周期及WPS365既有CLI/账户能力边界入口。

## 2026-10-22 用户直接指令：CLAUDE-ENH-20261022-WINMCP/v1/a1 实施占位

来源：Claude 代用户派发。按需恢复 Windows-MCP；当前唯一 Skill 实施者 skills_readonly，仅写 windows-mcp-on-demand/**、platforms.json 本项及本节。当前实现与必要测试；待根线程独立审查，未提交推送或安装，真实运行等待用户本人录入令牌。其他差异保留。

本轮停止点（已释放源写入占位）：仅保留 windows-mcp-on-demand/scripts/common.py、server.py、client.py 及 references/server.toml 四个实现文件；9项隔离测试通过，未执行真实服务或GUI。第二批包含任务登记/凭据录入脚本及Skill入口、平台声明的组合源写入被自动审批拒绝，原始理由仅为“blocked by policy”，未换通道或拆分重放。未提交、未推送、未发布或安装；未创建计划任务、令牌或服务。源码保持未完成候选，不作为已发现/已可用Skill。仓外文件哈希、测试及Git状态见 /srv/work/tasks/2026-10-22-windows-mcp-skill-a1/implementation-stop.json；真实本机/SSH完整闭环和独立验收均未覆盖。后续仅在解除具体审查阻断后续接，保留已写源码及其他差异。


## 2026-10-23 用户本人直接授权：Windows-MCP v1/a1续接

主责01a163ba-d4d6-71b1-b023-7be9c06769a3；实际写者/root。用户本人授权补齐7项源文件、受管发布并两端安装，令牌由本人录入。本轮仅认领windows-mcp-on-demand/**、platforms.json本项及本交接自身节；TOOLCHAIN占位已释放，其他差异保留。备份/证据 /srv/work/tasks/2026-10-23-windows-mcp-skill-resume。


### Windows-MCP v1/a1：发布与无令牌验证完成，等本人录入

- 7项补齐、共11文件载荷已审查并提交c367cf0；与远端11提交保全合并be44bd2，最终载荷e4df54f4f7e76ed8b837510f1aed6f70c0d7d5d3已推送实时回读一致。空触发器计数实机缺陷已修；PowerShell null/空/单/双计数0/0/1/2、真实XML节点0及未实施Codex窄独验通过。既有9单测/8身份模拟通过；失败和独验范围保留。
- WSL原发布器精确安装并verify；最终回执/srv/work/host-baseline/skill-releases/20261023T005835467157Z/windows-mcp-on-demand.json。新原生Codex进程唯一启用发现；Claude既有同步器仅新增该Skill链接并回读，未执行模型回合，不宣称旧聊天热加载。
- Windows沿原CC管理器精确-Skill发布，发布检出在D:/12070/Documents/claude-codex/claude-enhancement-20261022/windows-mcp-v1-a1-resume/release-checkout（仅冻结发布用途），旧Windows脏检出未改。11文件源/安装/Codex三方摘要一致，112原Skill整行及10仓库源不变；新增Skill仅启用Windows Codex。两次CC恢复点20261023-085438-040、20261023-085914-703。
- Windows专用任务已登记，12070、Limited/Interactive、无触发器、30分钟上限，动作绑定C:/Users/12070/.codex/skills/windows-mcp-on-demand/scripts/server.py；当前物理Codex副本。数据ACL仅12070/SYSTEM；无令牌、无服务启动。本机与WSL SSH同一客户端status均stopped，start在派发前拒绝token_missing_user_input_required，任务运行时间未变、端口/专用进程为空。
- 按用户本人原指令停在本机Set-Token.ps1交互录入；真实HTTP鉴权/15工具/截图/元素/中文输入/启动停止闭环待录入后继续。未代填/读取令牌、未改全局config、未重启现有应用/服务、未操作业务UI。
- 唯一结果报告D:/12070/Documents/claude-codex/claude-enhancement-20261022/REPLY-tools.md；本轮仓外证据windows-mcp-v1-a1-resume/含独验转录、三方摘要、WSL发现、PRETOKEN_VERIFICATION.json、原报告备份，COMPLETION.json记录本交接提交。此文档收尾不改变冻结载荷，不重复发布；写入占位释放，无自动继续。

- 跨主机最终逐字节核对发现Windows发布检出增量pull继承全局core.autocrlf=true，两个文件换行转换；仅该发布检出固定为false，按Git已提交对象原字节恢复并逐对象验证相同后刷新索引，源代码无变更。再次原CC精确发布，恢复点20261023-090939-819；最终11文件在WSL权威源、WSL安装、Windows发布检出、CC安装及Codex安装全部SHA256相同，Windows新进程发现和本机/SSH无令牌验证再通过。最终Windows回执WINDOWS_RELEASE_VERIFICATION-44c21f6.json；此前换行版本、回执及备份保留。此后仅交接文档提交，不重发载荷。


### Windows-MCP v1/a1：本人录入后真实行为验证完成

- 2026-10-23用户本人本机隐藏录入成功；用户先后明确暂停桌面操作，主责沿原授权完成Windows与WSL SSH实际鉴权、15工具、截图、Snapshot中文值、中文Notepad输入、不保存关闭及停止。原始证据D:/12070/AppData/WindowsMCP/receipts/live-20261023-a1；汇总windows-mcp-v1-a1-resume/LIVE_VERIFICATION.json。令牌仅由运行程序使用，未输出、未复制至WSL。
- 自建句柄9969510、7086042、25043136最终均消失；原用户3021364保留且最小化，最终ChatGPT前台/输入焦点与鼠标[1337,1219]恢复。本机和WSL停止回读无监听/自有进程。未宣称后台键鼠隔离。
- 上游App的模糊标题与缓存曾误展开原用户Notepad，未输入已恢复；第一次空白窗消失原因未知。输入/关闭期间有其他桌面操作，精确断言失败的动作未派发。源文档补充完整Snapshot、唯一句柄、当前控件和控制者核验，保留原失败，不改上游运行时或扩大工具权限。
- 本轮仅更新本Skill入口/操作说明及自身交接，无实现代码变更。将沿原管理器精确发布两端并核摘要/新进程发现；最终发布提交与独立读证结论见REPLY-tools.md。未参与实现Codex独立读原始证据及停止现场，范围不是独立重复GUI执行。
- 当前全局config相对本轮原基线另有3个键变化（model_reasoning_effort及两个插件项），来源未归因；本任务未写或回滚，windows_mcp常驻仍false。不能再使用早期“全局配置哈希未变”的当前断言。

- 用户直接指令（本聊天最新AGENTS规则）已覆盖旧固定主备排序；本次最终说明同步为Cua Driver与Windows-MCP按任务/真实效果互补，保持前台、鼠标和输入焦点时优先后台。仅文案调整，无工具、权限或运行时变更。

- 最终发布已完成：载荷/文案a64e64b4f9e2a31f95d83038d16200e66849b5e4；WSL恢复点20261023T022614718626Z、Windows CC恢复点20261023-102659-528。11文件跨端摘要一致，两端新进程唯一启用发现、无加载错误，无模型回合，自有验证进程退出；Windows其余112条Skill和仓库源不变。完整独立读证及最新互补路由窄审均通过，保留限制，回执同REPLY-tools.md。末次服务补证10:12已停止，无监听/自有服务进程；三自建窗口消失，原用户窗口恢复。源文件与index、桌面和服务占用均释放，后续协调方可沿最新提交合并自己的明确范围。当前“等待令牌”仅为保留的历史阶段，已在Skill当前状态修正；本需求交付完成，无自动继续。


## TOOL-EXPERIENCE-20261023/v1 现成工具路由与数据边界（用户直接指令）

- 本轮实际源写入者 Codex tool_experience_pruning_rules；自2026-10-23原Windows-MCP收尾e7b1fd5释放后，精确认领 windows-from-wsl/SKILL.md、待实测定稿的文档/OCR相关最小文案及本节；源/index在提交时短暂串行。Windows镜像只快进与精确发布，不双边修改。原Windows-MCP已发布的路由及11文件双端验收直接复用，不重复实现或测试。
- 用户明确要求现成工具自主实测、“不用代码，就是AI自主测试，看效果流畅度”；只改文案/现成发现链接与客户端状态，不开发测试脚本、适配器、监控或新通道。windows-from-wsl移除原生GUI必须交Windows Codex的旧要求，继续复用现成CLI/SSH；产品专属授权、常驻自动化与未知不重放边界保持。
- 原生规则候选已由未实施Codex审查，R1a两点返工已通过；实际业务测试由原批次负责，不以源文本或发现自称业务验收。当前文档主备待同样本终版，CC安装等唯一桌面批次完成Figma官方UI仅停用后再实施。
- 冻结、恢复与分层回执：D:/12070/Documents/工作台管理报告/现成工具自主实测-20261023/pruning-rules/；不改全局默认模型、权限、服务、业务或原失败/未知结果。

- 2026-10-23用户直接指令：【停止前端测试 现在比较忙 其他继续修复】。本轮全部GUI/前台测试及Figma的CC官方UI停用暂停，不换通道继续、不重放原审批拒绝删除；原生批次已确认没有CC UI/数据库写入在途。文件、规则、源与受管发布按授权继续。Figma8项及24个活动客户端开关保持原状，标用户暂停待办。
- windows-from-wsl载荷56a9391593193a54e03e59f349e136b7d26a04eb已推送并实时回读，WSL精确发布恢复点20261023T025617448216Z；2文件安装核验通过，新Codex进程唯一enabled/errors=[]，无模型回合。源/WSL安装/既有Claude链接SHA相同，未新增Windows安装、未动CC数据库，旧聊天热加载未覆盖。
- R2仅将platforms.json中Windows-MCP的两个过期precredential验证字符串改为03-05唯一交接与分层回执指针，未实施Codex已独立审通过；支持平台、受管名单和执行参数不变，不重跑原GUI。后续文档主备按同样本终版后最小修改并同批精确提交。

- 文档同样本终版已到并由未实施Codex核读：普通Office沿当前官方Documents/Spreadsheets/Presentations主用；WPS桌面已验CLI仅作Windows导出/分页复核备选，与WPS365授权分开，未找到其官方Skill实体，不把内嵌版本当发现；PDF文字层沿官方Poppler/pdfplumber，MarkItDown轻量提取备选；云OCR/模型先核当前输入授权，RapidOCR只核既有项目API文字+bbox，不推广该项目环境。Docling/MinerU本批未测专用保留，Zerox为远端模型专用而非默认文档解析。证据documents/REPORT.md，失败与未覆盖原样保留。
- R3五文件最小差异及R2两个元数据指针已由未实施Codex独审通过，并逐文件冻结基线CAS保存回读；本源仅windows-mcp-on-demand/references/operations.md、zerox-local/SKILL.md、platforms.json和本节。MCP补目标不可见不盲点、用户活动停输入、当前明确暂停不恢复、截图像素/UI树分层范围与未知动作对账；纯说明修复，没有程序变更或GUI复测。受管发布只按原平台精确两端安装，不新增WPS/RapidOCR通用Skill或依赖。
- Figma插件及官方Computer Use插件产品卸载已回读；8个CC Figma Skill的原删除在进程创建前被自动审批拒绝，未重放。用户暂停CC界面停用后，沿官方已证实的Codex逐Skill enabled=false配置完成8个路径的非破坏性发现禁用，新CLI实际输入目录无8项；CC实体、登记、24条客户端链接及Gemini/OpenCode开关仍保留，不能称实体卸载或全客户端停用。完整恢复与回执在pruning-rules，未动共享运行时。

- 本批非界面发布完成：载荷ea247519e5caf769ea9e64f971f8c9b1e6abeec2已推送回读；Windows精确MCP11/Zerox2文件，WSL精确MCP11文件沿原管理器发布。恢复点Windows20261023-113139-011、WSL20261023T033105451545Z。13文件四层摘要及MCP另含WSL实体/Claude既有链接11文件相同；新Windows原生CLI实际输入目录与WSL原生发现通过，无模型回合、无GUI。CC111非目标整行、10源及全部7客户端字段保持，8项Figma行与config未变。03-05本轮规则两行精确本地提交4c94395，无远端；两项目共享交接只保存自身节，非Git全局/协作规范只保存。完整分层回执与精确摘要在pruning-rules/RELEASE_COMPLETION.json、R3_RELEASE_READBACK.json，本收尾仅文档不改载荷、不重复安装；源/index和配置写入占用释放，GUI暂停项不自动恢复。

## TOOL-EXPERIENCE-20261023/v1 windows-from-wsl：WPS 后台 Ctrl+S 说明（用户直接指令，Codex 派发）

- 实际写者 WSL Claude；仅 `windows-from-wsl/SKILL.md`「界面、联接与设备」新增一条，限定本机 Cua 0.34.0 + WPS 表格 12.1.0.28802 后台 `hotkey ctrl+s` 曾被当作字符 `s`、回执 unverifiable 不足证明保存，样本保存优先工具栏 UIA 保存并回读文件/重开核值，内部原因与前台 Ctrl+S 未证。不加通用门禁。
- 源提交 `b9e7f17b545aeda494a199405c21a2229ebc1c8c` 已推送并经 `git ls-remote` 实时回读；WSL 受管发布记录 `/srv/work/host-baseline/skill-releases/20261023T093044226130Z`，源/Codex 安装/Claude 链接三方 SHA256 一致，新进程发现 enabled=true、errors=[]，无模型回合。Windows 仅 remote_payload，未安装。
- 回执（仓外）：`D:/12070/Documents/工作台管理报告/现成工具自主实测-20261023/native-ego/continuation-a4/SKILL_IMPLEMENT_RESULT.md`。候选 B（ego-browser 无可维护源）未实施；03-05 交接由 Codex 写。

## CAPABILITY-MERGE-20261023/v2 阶段 4：video-intake 定点修复与 Ego 默认浏览器入口（Claude 实施，Codex 待复验）

- 实际写者 WSL Claude（Sonnet）；仅本地候选提交，未推送、未发布、未改活动配置。
- video-intake：F1 已登记成品摘要变化时拒绝下载并保留原件/回执/索引，`--no-overwrites` 返回的本次未写入既有文件不签回执，不同内容的旧回执改名 `.prev-*`；F2 `resume --receipt` 核文件/字节/摘要，不符 exit 1 不重下；F3 `existing_notes` 改前文元数据精确匹配，同一请求指纹直接复用不再调用模型，人工/已修改笔记不动并写候选笔记，旧附件归档 `history/`，不再删除/改名任何笔记；F4 POST 连接丢失/回包异常/5xx 记 unknown 且进度回执 `unknown`，轮询明确 FAILED 立即失败并保留 task_id，轮询查询失败记 unknown，下载超时保留 unknown 锁，需 `--clear-unknown-lock`。
- 新测试 `video-intake/tests/test_video_intake_integrity.py`（15 项，进程内，WSL 可跑）；原 19 项不退。WSL 缺 yt-dlp/ffmpeg，Windows 媒体用例 7 项仍跳过，未在 Windows 复跑。
- 浏览器：`playwright-browser-control`、`windows-from-wsl`、`native-gui-control` 文案改为默认 `ego-browser`，Playwright/Chrome/Edge 为备用，需用户明确指定。
- `scripts/tests` 有一项既有失败（`pyweixin-rpa` 缺平台声明），与本批无关，未改。
- 发布阶段待办：推送；`publish_wsl_skills.py --skill` 发布 playwright-browser-control、windows-from-wsl、native-gui-control；video-intake 不在 WSL 受管名单，需同步到 Windows 副本与机器人旧路径 shim 实际读取的核心并做隔离契约验证；删除 `~/.claude/skills/cua-driver` 手工链接（同步器不会重建它）。

### 阶段 4 返工（对 5f7cc4a 的 Codex 复验 R1–R5）

- R1 下载成功后先记 `fetched` 传输证据，探测被拒后 `--allow-silent` 凭同路径同摘要证据接续；R2 复用须附件束逐文件摘要一致且笔记未被后续生成替换，否则重新生成；R3 受保护笔记/附件原路径原字节不动，新结果用 `candidates/<时间>/` 独立附件束；R4 POST 空/缺编号确认记 unknown；R5 未结清的进度回执不覆盖不重发；F1 文案、resume 成功 action 小修。
- Windows 真实工具链全套（yt-dlp/ffmpeg/ffprobe + 旧 PS 入口）见仓外 `STAGE4_REWORK_RESULT.md`。

### 阶段 5：文案收敛与发布（Claude 实施）

- notion-workflows：删除已失效的 `rmcp_client` 开关步骤，改为先查现有连接、确需接入再 `codex mcp add` + 用户本人 `codex mcp login`，登录后刷新/新会话，不无条件重启；本批未添加/登录 Notion。
- playwright-browser-control：文首改为“默认 ego-browser，备用仅用户当前明确要求才用”，去掉对已退役 x-message-monitoring 的例外。
- 发布回执见仓外 STAGE5_RESULT.md / PUBLISH_RECEIPTS.json。
- 发布（源 fd8e7e8，已推送并 `git ls-remote` 回读一致）：WSL 发布 playwright-browser-control、native-gui-control、windows-from-wsl，记录 `/srv/work/host-baseline/skill-releases/20261024T010523042514Z`，源/安装/Claude 链接一致，新进程发现 errors=[]；Windows 经 CC 精确发布 video-intake、playwright-browser-control、native-gui-control、notion-workflows（发布检出 release-checkout，恢复点 `C:\Users\12070\.cc-switch\skill-backups\20261024-090610-154-custom-skills-before-sync`），源/CC/Codex 三方摘要一致；机器人旧路径（自建skills 脏检出）仅替换 video-intake 的 video_intake.py、SKILL.md、tests/test_video_intake_integrity.py，其余 196 项差异与 bilinote local-config 未动；核心 SHA256 85a17f48…7097f；已删除 `~/.claude/skills/cua-driver` 手工链接（备份见仓外 cua-link-backup.txt）。详见仓外 STAGE5_RESULT.md、PUBLISH_RECEIPTS.json。

## CAPABILITY-MERGE-20261023/v3 阶段 A：drawio-local 取代 MCP、腾讯文档移除、源仓审计（Claude 实施，Codex 待验）

- 写入者 WSL Claude；本批本地提交 e0a3d18（cloud-docs 移除腾讯文档）、663025b（drawio-local 重写）、9b7e011（pyweixin-rpa 平台声明 + README 清单）；未推送、未发布、未卸载任何实体。
- drawio-local：改用官方 draw.io Desktop 32.6.1 命令行（便携解压到 `C:\Users\12070\.local\share\codex-tools\drawio-desktop\32.6.1`，`current` 联接），带 Mermaid/CSV 转换、ELK 预设、正交避障（本机实测名 `orthogonalEdge`，官方文档的 `libavoid` 在 32.6.1 报 Unknown layout）、PNG/SVG/PDF 导出、多页读写与形状检索脚本、本地参考文档；旧 `@drawio/mcp` 8 个工具逐项对照见仓外 DRAWIO_EQUIVALENCE.md，未覆盖项已列出。旧 MCP 注册与 npm 包本批未动。
- 审计（仓外 SOURCE_AUDIT.json）：52 个 Skill 中唯一建议删除的是 x-message-monitoring（业务已退役，仅余 WSL 安装与 Claude 链接）；候选补丁 CANDIDATE_retire-x-message-monitoring.patch 未应用；video-download、bilinote-video-note 是仍被机器人路径和提示引用的兼容桩，须由 03-05 持有者迁移后再删；CC 中“未启用”的 cloudflare 后端条目是前门的文件后端，不是废弃；notion/gh/security/playwright 等被前门合并的上游条目仍是 enabled，属 Root 的 CC 治理。
- 发布阶段待办（未执行）：推送；Windows CC 精确发布 cloud-docs、drawio-local、（pyweixin 仅 platforms 变更无需安装）；根 Codex 删除 Windows 四个腾讯 MCP、停用的 tencent-docs 实体与全局 drawio MCP 表/CC 行；x-message-monitoring 是否应用候选补丁由根决定。


## 2026-10-24 CAPABILITY-MERGE-20261023/v3 最终交付（用户直接指令）

- 用户直接指令：删除腾讯文档能力、drawio转Skill并删除MCP、梳理未启用与自建废弃项；适配CC Switch新版，尽量CLI控制与后续AI升级Skill，并核自建同步。用户明确授权配套升级并重开CC Switch；Claude本轮主力只作临时覆盖，Ego长期默认保持。
- 原实际Claude完成方向及候选；独验复现XML写坏/备份覆盖、更新来源漂移/联接越界/漏验客户端等问题后返工。Claude原入口连续两次ECONNREFUSED且无新效果，根Codex依既有替补规则完成剩余修复，未参与实现的Codex完成必要独验；旧失败与范围限制全留。
- 代码607e6c4c28801bc436ab8e4722e527c62faafe7f已推送并在干净Windows发布镜像回读。实际发布cc-switch/drawio-local/cloud-docs/pyweixin-rpa，另按既有启用状态对齐playwright-browser-control/windows-mcp-on-demand/xfrhtx-cli；49个Windows自建Skill的131目标1587次文件比较全部相同，9开关保持。WSL只退役X活动入口，其他安装不盲目全装。
- drawio使用官方Desktop32.6.1按需CLI，标准XML解析与Expat页跨度定位、唯一备份、布局/避障、格式转换导出等按独验/复用范围交付；新安装list/set/get与中文PNG导出及新进程发现通过后，才删除旧drawio全局MCP表和CC原停用登记。
- CC Switch Desktop4.0.19已按授权重开；CLI5.11.3稳定用户入口已装，实库22。控制集中cc-switch Skill：doctor、check-updates、按计划/范围update、verify；自建仍只走本源提交推送→干净Windows镜像→精确发布→回读，没有后台全量升级。发布器真实Codex/Gemini同批发布与失败逆序恢复已独验；选中其他启用客户端会明确拒绝。结构21/22原生内容摘要算法已核。
- 腾讯四MCP及官方腾讯活动Skill/登记/cloud-docs路由移除；x-message-monitoring从源、Windows/WSL活动安装、登记退役，业务原件、旧项目、失败/未知与恢复点保留。当前主源51项，Windows49项；路由后端、其他客户端仍启用的旧格式、备用浏览器和视频机器人兼容入口保留。旧Windows自建skills检出有用户差异/兼容引用，未开发、整体同步或清空。
- 全量回读发现两个Gemini缺入口和WindowsMCP唯一额外生成缓存，先备份再精确对齐。源35个Git忽略/未跟踪pyc、10缓存目录已冷备验证后清理；发布器仅增-B防后续缓存，14项独立静态回读及真实PS夹具通过，最后只重发cc-switch。旧候选缓存/失败证据不删。
- 真实原生CLI list通过；check准确为部分失败（下载链路及旧openai doc上游目录撤除），严格影子库公开源重试仍下载失败，未执行生产update，未把“58项”宣称全升级。模拟CLI成功、真实PS发布/回滚、原生网络成功更新分开报告；后者未验收。受控检查实际5427条真实保护项均保持。
- 浏览器默认Ego及既有WSL IAB依赖不动，其他MCP定义与ComfyUI项目继承语义保存。本轮不再重启机器人、不恢复暂停/未知、不发消息。新软件事实登记因health显示Graphiti/Neo4j不可达未发盘点，不重启/换模型，另留待补录。
- 唯一汇总：D:/12070/Documents/工作台管理报告/能力整合续验与MCP评估-20261024/prune-v3/最终工具清单与升级验收.md；CLOSEOUT.json、FINAL_ALL_CUSTOM_FILE_PARITY.json、各独验/恢复点同根。最后本交接纯文档提交与远端/镜像确认见SOURCE_HANDOFF_PUSH.json；不改变已验Skill代码。仅提交本需求路径，不整体暂存其他作者文件。

## 2026-10-25 用户直接指令：本机环境模型角色接入（ENV-MODELS-BROWSER-20261025/v1）

- 用户明确保留原本地代理，不迁入CC Switch；模型名称改用本机环境变量，小模型为gpt-6-luna，并在全局规则明确各项目按本机环境接入。浏览器空间/页面被关闭或缺失时按原账户和授权直接重建继续，结束精确收尾，相关全局保存由03-11/03-02与03-05原入口负责。
- 本源只改video-intake的环境角色读取、对应说明和两项回归。Windows每次读AI_MODEL_STRONG/AI_MODEL_LIGHT的当前持久用户值，兼容机器/进程环境及旧文件；显式型号与显式隔离配置优先，不改变下载、笔记提交、恢复或归档契约。
- 载荷35d8f30409d6f92c361321e7cf48e0001fc5bba6已推送，并经干净Windows镜像fresh-fetch回读；原WSL ls-remote连接失败留证，没有盲目重推。精确发布video-intake到既有CC安装及Codex入口，10文件两目标同字节，原九客户端开关及121个非目标登记保持，新Codex进程发现唯一enabled入口，无模型回合。
- Windows48项回归通过；WSL48项中41通过、7项平台专用跳过；四个实际读取器的5组隔离行为检查通过。安装入口实际默认strong解析gpt-6.1-sol，light回读gpt-6-luna，显式型号仍优先。
- 真实云模型调用另受原代理上游登录凭据拒绝（401/token_expired），其原生续期连接失败；没有切换账号/代理、写记忆事实、重启或恢复机器人，不将配置/元数据健康算作真实调用通过。该限制交03-05原维护入口，失败证据保留。
- 仓外回执与恢复点：D:/12070/Documents/工作台管理报告/浏览器恢复与模型环境变量-20261025/。本需求源修改与发布已交付，文件占位释放；其他需求和旧恢复链保持。


## 2026-11-03 用户直接指令既有授权：filler单项退役收口（FEISHU-MASTER-20261103/v2/R1 spec4/a5）

- 原父需求已授权单项受管卸载与旧入口去重。仅删除已被registry接收的兼容filler两文件、README对应退役句和platforms对应项；原Git历史/本机完整恢复副本保留。registry及其他Skill文件不改，不全量发布或同步。
- Windows原生CLI实际卸载一次，目标数据库行及CC/Codex/Gemini三个目标目录均不存在，其他技能/配置表及358处目录保持。原生启动意外改写settings，a4真实失败保留；a5已在完整after CAS下将其原子恢复为卸载前原字节，未重放卸载、未恢复SQLite或停桌面。
- 原整仓写范围已经公开spec-update收缩为本次具体路径；registry S2不在本次写范围内，共享Git仅在精确本次提交时短占用，不阻挡其文件开发。原生父方后续要求不省略越界fileEffects在a4终态已记录后到达；原全量证明、拒绝、纠正证明及顺序均保留，未追认旧范围或改账。
- 原R2A恢复失败标准不改，R2B/C/D既有通过复用；源提交/远端回读及独立增量结果分别记录，当前本节不代独验accepted。唯一证据根：D:/ws/05-temp/20261103_工作台_飞书主库迁移评估/R1/retirement-a2/implementation/rework-a4。
- 本节实际UTC：2026-11-03T15:00:39.052005+00:00。

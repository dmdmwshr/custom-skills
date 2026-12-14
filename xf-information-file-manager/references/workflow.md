# 台账和命令

基础归档只使用Python标准库；实时PDF启用后使用应用提供的Python、pypdf、pdfplumber、reportlab及Pillow，Word副本由本机既有LibreOffice转换，不向系统Python安装依赖。所有文本 UTF-8，用户阅读的 TXT 使用 UTF-8 BOM。

`scripts/file_manager.py --root <业务根目录> inventory` 只读输出材料数量。

`preview --manifest <候选台账>` 只读校验并输出预计变化；`apply --manifest <候选台账>` 执行；`verify` 核验正式台账与固定目录快照；`recover --transaction <事务目录>` 恢复失败事务。

## 候选台账接口（schema_version=1）

顶层包含 `documents`、`issues`（中文待核实事项字符串列表）、`changes`（本次人工核实的简要变更说明，一项一行）、`coverage_sources`（本次全量覆盖原始材料列表，可为空但不能删除已覆盖材料）。路径均相对业务根目录，禁止越界及符号链接。记录中不得写入密钥。

`changes` 直接用于面向读者的 TXT，参考“第一部分——某文件——已更新为试行版，见某号文”。只写主要新增、替代、作废或排序变化，避免路径、校验值、内部编号和长篇审核过程；详细依据保存在文书 evidence，缺口放 issues。未提供 changes 时，脚本根据实际入编差异生成简要说明。TXT 后附按三部分排列的最新主文件目录，不展开附件、电脑文件树，也不伪造书籍页码。

每个 document 包含：

- `id`：稳定唯一编号，与汇编可变序号无关。
- `title`、`issuer`、`level`、`topic`、`business`、`date`（YYYY-MM-DD或空）、`number`（无文号为空）。
- `short_title`：用户明确要求的可选短名，仅控制档案名、汇编名及当前目录显示，仍保留原层级和主题标签；不再自动追加文号。正式全称继续保存在 `title`，文号、稳定 id 和文件内容校验值不变，排序仍按正式全称计算。后续候选台账必须保留该字段，避免下一次更新恢复长名。
- `archive_category`：1—5；`section`：1—3，表示汇编三部分。
- `status`：现行、历史留存、征求意见稿、已作废、已替代、待核实、临时材料之一；`included`：是否进入实时汇编。
- `replaced_by`：新文书 id 列表；`evidence`：明确的正文或用户更新要求依据。
- `members`：成员列表，每项 `source` 为现存文件相对路径、`sha256` 为原件内容校验值、`role` 为 main 或 attachment、`name` 为附件规范名（主文忽略）、`in_compilation` 指该格式是否进入实时汇编。`sources` 可列所有重复来源。

有多个附件或文件格式时，同一文书只排一个汇编目录序号。不同内容且同名的版本自动加短校验值后缀；保留每项的 `archive_path` 与 `compilation_path` 输出。脚本不负责从正文自动猜测这些业务字段；代理负责阅读并填写，脚本负责确定性校验、排序、操作和记录。

`status` 为“已作废”或“已替代”时，脚本自动给档案文件或文书文件夹及主文件添加 `【作废】` 前缀，必须有明确 evidence；“已替代”还必须填写有效 replaced_by。前缀不进入 title、canonical_name，不影响正常文件的排序。归档状态不能靠文件名推断。仅取消收录设置 included=false，不更改有效状态；旧版被替代须保留旧文书记录，并另建或关联新文书，不把旧成员从台账删除。

用户明确迁移位置后，可在候选台账增加 `protected_relocations` 对象，键为旧目录相对前缀，值为新目录相对前缀。脚本只更新保护记录，不移动任何专项文件；每个历史文件必须在映射后的保护范围内存在且校验值一致，映射重叠或碰撞拒绝执行。成功后映射留在事务记录，正式台账移除此临时输入字段并采用新保护快照。当前保护范围包含汇编根目录下除实时版之外的专项，以及根目录所有“9、”开头的独立业务目录。

`coverage_sources` 每项为 `path` 与 `sha256`；每个原始材料校验值必须出现在新台账中。候选台账还必须保留正式台账已有的每个文书 id 和历史成员校验值。同一文件归入不同文书允许，但不应仅因文件改名创建新文书。

## 状态与异常

preview/apply 拒绝：受管根目录丢失、路径越界、重解析点、校验值变化、重复文书 id、缺少主文、无效分类、汇编未选择主文、替代目标不存在、未保留旧档案内容、目标路径碰撞。缺元数据可保留空值，但应写入 issues。

事务位于 `归档管理/事务/<版本号>`。prepare 阶段生成完整目标文件并校验；backup 阶段复制全部受管目录和管理记录；apply 阶段先替换档案目录再替换汇编材料目录；最后写台账、TXT和成功回执。失败不生成成功版本，并保留事务、备份和阶段。恢复只处理该事务记录的受管目录与管理记录，固定汇编和流程梳理始终只读。

正式台账是下一次候选台账的起点，成员 source 会更新为稳定档案路径，保留原始 sources；不要继续依赖已移动的输入路径。预览本身不写文件；需要留存时可将标准输出保存至业务管理目录。

## 文件名缩短与历史事务存储

跨 Windows 与 NAS 同步时，中文名的 UTF-8 字节长度可能超过对端单个名称的限制。用户已要求缩短名称时，在候选文书设置 `short_title`，不要把正式全称、文号或旧来源直接覆盖成简称。

为防止新事务备份重新生成旧长名，候选台账可带 `snapshot_relocations`：旧逻辑相对路径到短名存储相对路径的对象。同时明确目录及其内主文件的映射；只允许在同一受管目录内改名，目标必须与新布局的原件校验值一致，不得碰撞、不可逆或仍超过 255 UTF-8 字节。apply 的 before 与 replaced 使用短名物理存储，事务的 before 逻辑索引、管理记录原件和历史校验值保留；recover 按映射恢复原始逻辑布局。映射保存在事务记录，不留在成功提交的正式台账。

已完成历史事务中的长名副本使用 `migrate-storage --transaction <事务相对路径> --relocations <映射JSON>` 整理。此命令只改 before/replaced 的存储名称，先校验全量内容和管理记录、备份原 transaction.json，再记录映射和迁移回执；不重放业务、不改历史版本状态和原逻辑路径。失败事务禁止整理。完成后按 `scan_snapshot` 对逻辑清单和原哈希核验；原始 transaction.json 备份与迁移回执保留在原事务中。


## 实时PDF接口与事务

正式台账仍为schema_version=1。compilation_pdf_required=true表示本项目已经启用PDF维护，后续候选不得取消。旧台账不含此字段时基础归档照常兼容。

每件included=true的文书必须有book_selection.reviewed=true及parts数组。每个part以member_sha256绑定本件已收入实时版的成员，首个part必须为实时选定的唯一main；独立制度、指南或指标表可作为后续part，不能只合并通知。part包含page_count、keep_ranges（1起始闭区间列表）、excluded_ranges（ranges及reason）、evidence；保留与排除页段必须完整覆盖转换PDF且不重叠。可选crops以页码字符串为键，值为[左、下、右、上]归一化坐标，仅裁派生页。excluded_members逐项保留未采用成员的校验值及原因，不从档案删除任何成员。

命令：`--root <D盘业务根> prepare-book --manifest <候选台账> --workdir <本批临时目录>`；可用--soffice显式指定现有转换入口。workdir必须在业务根之外。生成失败写build-failure.json，保留转换日志和中间材料；不修改正式台账。成功将compilation_pdf_candidate写入候选台账，包含候选文件绝对路径和构建记录。每次authoring和视觉检查遵循当前官方PDF技能；本命令的结构核验不代替视觉验收。

prepare-book先重排候选布局，核对成员、页段与源文件校验值后构建。PDF优先合并原页面，Word转换只读取短名副本，采用独立file:///配置目录；混合正文/表单页采用局部高分辨率派生裁图，防止裁后仍带隐藏表单文本。缓存绑定原件和转换PDF双校验值，异常不盲覆盖。

compilation_pdf正式记录包含schema_version、profile、revision、path、sha256、input_fingerprint、document_count、page_count、toc_pages及documents（每件id、section、sequence、首个PDF页、连续正文起始页、页数、原件及转换校验值、选页依据）。输入指纹覆盖文书顺序、显示名称、文号日期、参考状态、所选正文内容和页段；不包含无关附件或运行目录。仅附件变化时prepare-book返回reused，apply沿用原PDF并说明。新正文、名称、排序、收录或选取变化但未prepare时，preview/apply拒绝提交，不能沿用旧PDF。

apply把候选PDF与材料一并暂存校验，before保存登记旧PDF；写入阶段旧PDF移至replaced，新PDF原子改名进入实时根部，再核验并写台账、目录、说明及成功回执。只处理记录中的精确PDF路径；目标新出现未知文件时拒绝覆盖。事务记录book_before/book_after，失败recover检查新改动与备份完整性后保留失败现场，并恢复材料、PDF和管理记录。已成功提交事务不能用recover覆盖后续业务。

verify兼容旧账；启用后必须核对PDF文件校验值、输入指纹、29件或当前入编件数、顺序、起始页、可点击目录、书签和A4页面。模板变更时更新脚本PROFILE并重建，不将历史模板输出冒充当前版。验收和同步以当前实际成果为准，正常10秒以上延迟不作失败，D盘提交后先等15秒再检查E盘PDF及记录。

### 制作资料、日粒度名称与同日修订

新合成本命名为`网络安全和信息化工作文件汇编（无附件，YYYYMMDD修订）.pdf`，目录首页仅显示年月日；revision仍为北京时间完整时间。同日多次更新可采用相同正式路径，transition只允许校验值与正式登记完全一致的上一版占用目标；apply仍先备份并将上一版移入replaced，再原子发布，新出现的未知文件一律拒绝覆盖，recover兼容新旧PDF路径相同。旧带时分秒正式记录可读，不批量改名历史。

Word清理模块word_pdf.py保留原件及派生docx的文字、媒体和分节，仅统一白底、关闭高亮、阴影等装饰。转换器、清理profile、原件SHA-256共同确定缓存身份；旧doc采用原格式直接导出后清理派生PDF底纹，避免docx中转改变分页；docx在副本中清理再导出。成功缓存位于`归档管理/PDF制作资料/转换缓存/<身份指纹>`，保留original、body.pdf、conversion.json和转换日志，docx另存清理后的body.docx。正式PDF每个part可带conversion_assets及conversion_receipt_sha256；verify复核回执、文件指纹及rendered_sha256。缓存异常保留现场并停止，不以同名新文件覆盖。缓存是制作资料，不是业务台账；选页、收录及目录仍由唯一文件台账管理。

Office编辑占用检查覆盖源成员及受管目录中的 `~$` 文档锁文件。inventory、verify和preview给出可定位提示，apply准备阶段与正式替换前再次扫描。用户保存关闭后重新核对原件校验值，存在内容变化时保留双方版本并重新制作候选。锁文件保留在现场，由应用正常关闭释放。

## 实时完整Word、流程表与文件模板接口

代码`scripts/companions.py`只用标准库解析docx/xlsx，由file_manager调用；WSL与Windows受管解释器均可运行。正式台账仍为schema_version=1，新增：

- `compilation_companions_required`：启用后候选不得取消；旧台账无此字段时全部旧行为不变。
- `compilation_companions`：apply写入的正式登记，含`documents_basis`（入编文书顺序、序号、显示名、文号日期、状态及每个实时成员SHA/角色/名称/实时路径的指纹）、逐件`documents_basis_detail`和不含序号路径的`documents_content_detail`；`word`（路径、SHA、basis、所依据流程表受管指纹、coverage、sections、文件链接，登记`sheets`时受管指纹只计这些工作表）；`sheet`（路径、SHA、受管内容指纹、逐表受管指纹`managed_sheets`、config、template_refs、source_links、base_sha256、保留手工值数）；`templates`（items及retired）；`review`；`accepted_drift`。
- `compilation_companions_candidate`：`prepare-companions`写入候选台账的record、sources（目标相对路径→候选绝对路径）、live_before、actions、impact；apply后移除。

命令（均显式`--root`）：

- `impact --manifest <候选台账>`：只读，输出documents增删改，word.rebuild与word.sheets（null为旧整本规则），sheet.stale_links/stale_refs/review_docs/regenerate，templates.stale/review。
- `prepare-companions --manifest <候选台账> --spec <spec.json>`：只读业务根，校验候选并写候选台账。候选文件须为业务根之外的绝对路径。输出另含`word_scope`{sheets, outside_sheet_changes}；仅未收录工作表变化而沿用Word时word动作为review。
- `preview`增加companions段（create/update/review/reuse、写入及替换文件；未准备时给出blocked与impact）；`apply`同一事务提交；`verify`逐文件核对并重新校验链接与引用；`recover`一并恢复。

spec.json：

- `word`：`source`（null沿用）、`built_from_sheet_sha256`（须等于最终流程表文件SHA）、可选`sheets`（完整Word附录收录的流程表工作表名列表，如`["软件开发","文件清单"]`；仅用于判定重做范围，不表示Word须照录该表全部列，文件清单按SKILL所述历史5栏展示；须存在且不重复，只能随新Word候选设置或更改，沿用时省略或与登记相同）、`coverage`（每件入编文书一条：id、anchor、members[{sha256, form, locator}]、excluded[{sha256, reason}]，成员须恰好覆盖该文书全部实时成员）、可选`sections`[{name, anchor}]。锚点须为书签且被内部超链接指向。
- `sheet`：`source`（null沿用）、`base_sha256`（已有正式表时必填其当前SHA）、`business_sheets`、`index_sheet`、可选`reference_columns`、`row_rules`{表: {key_column, material_column, first_row}}、`manual_columns`、`row_key_columns`（合并单元格按左上值展开）、`manual_overrides`[{sheet, column, row_key, reason}]。
- `sheet.source_index`（可选）：`{"sheet": 清单工作表, "code_column": "A", "link_column": "F", "first_row": 数据起始行, "reference_columns": {流程表: ["G","H"] 或 {"columns": [...], "first_row": n}}}`。清单中数据起始行以后、编号列整格为`F`+三位数字的行才算记录；每条须有指向本次布局真实成员的相对链接，编号与成员均唯一，所指文书不得已作废/替代；引用区内出现的F号必须已定义。`sheet.retired_source_codes`[{code, reason}]用于停用已登记F号。输出写入`compilation_companions.sheet.source_index`：`codes`{F号: doc_id, member_sha256, kind, target, row, history[]}、`references`{F号: [单元格]}、`unreferenced`、`retired`。复核时已登记F号只能指向同一文书（成员换版记history）或按replaced_by指向替代新版。未配置时旧记录与行为不变。impact的sheet段增加`affected_source_codes`。
- `inventory`：已启用或实时根已有配套对象时增加`companions`段（enabled、registered、word、sheet、template_dir、template_files、numbered_templates、locks；已登记时另有registered_templates、missing_templates、extra_template_files、missing_outputs、source_codes），否则输出与旧版一致。
- `templates`：`source_dir`（null沿用，须只含items文件、无子目录）、`items`[{code, file, title, kind∈原附件/原表抽取/自编参考/外部出具, issuer, source{doc_id, member_sha256, locator}, evidence}]、`retired`[{code, reason}]。可选`additional_sources`[{doc_id, member_sha256, locator}]登记多依据模板的补充来源（同文书不同成员允许，与主来源合并去重，重复拒绝），每项同样核验为台账真实成员并记录in_compilation；source仍为主来源，旧单来源记录不变。impact、review与verify把主来源和全部补充来源逐一纳入，同一模板只列一次，`impact.templates.sources`{编号: {stale, review}}点名触发的来源。原附件、原表抽取必须有来源成员；外部出具必须有出具方；已登记编号未出现在items时必须retired，停用编号不得复用。
- `standalone`（可选）：独立软件开发简版Word。字段`source`（候选docx绝对路径，null沿用已登记版）、`built_from_sheet_sha256`（须等于最终流程表SHA）、首次登记须给取数规则`sheet`、`first_row`、`order_column`、`title_column`、`material_column`，可选`name_cut`（默认`〔`，取每行文件名）、`columns`（Excel列→Word列序号，默认序号列0、标题列1，逐项比对）、`forbid_headers`（默认`["备注"]`）。简版须恰有一张表，末列为应备文件（每行一个文件名）；节点、标题、顺序和每条文件名从候选Excel派生后与Word逐项比对，缺节点、缺或多文件名、顺序、模板号/文号符号、备注列、悬空链接均拒绝。登记`compilation_companions.standalone`：path、sha256、config、`sheet_managed_sha256`（取数工作表受管指纹）、nodes、names、parts（部件摘要，供漂移索引）。无此字段的旧台账和spec全部旧行为不变；实时根已有未登记同名简版时prepare只提示（输出`standalone.legacy_unregistered_present`），补登须`accept_drift`精确确认。已登记后取数工作表受管内容变化须同批给新简版，仅手工列变化沿用；actions增加`standalone`，更新说明追加“独立简版Word…”。prepare输出的`impact.standalone`与`impact.sheet_template_refs_changed`列出重做要求和模板引用变化。
- `standalone`格式与链接合约（返工新增）：首次登记或改版须指定`header_profile`（现行`seven-column`：序号、流程名称、流程开始时间、完成时间（预计最快完成时间）、流程进度、牵头部门 + 以「应备文件」开头的末列，共7列、表头逐项精确，默认取数工作表`软件开发`第6行起、A–F列逐列比对，可用`sheet`/`first_row`覆盖，列映射不可改写），或给出自定义`headers`（不含末列）并写`format_authorization`授权依据；两者皆无一律拒绝，任意表头不得进入现行格式，无`headers`的旧登记只核验并在verify输出`standalone_uncovered`。人工列（取数工作表`manual_columns`与简版列映射的交集，如开始/完成日期、进度）：新简版须与候选Excel同批一致并登记`manual_snapshot`；沿用已登记简版时只核登记快照，Excel独立的人工更改不触发重做，Excel自身人工值保护（base_sha256与手工值保留）另行生效；改变取数规则、表头须授权。简版单元格内链接须文字等于该节点材料名，目标限于Excel该行〔…〕中T编号对应模板、F编号对应索引成员，以及`material_targets`{材料名:[目标]}显式绑定的已知索引成员或https出具凭据（登记时校验）；外部出具且无绑定的材料不得带链接；关系片段`#名称`须命中本文书签（完整Word同样检查）；旧登记无`link_binding`时只统计`unbound_cell_links`并记为未覆盖。外部出具材料的允许目标仅限https凭据（含`material_targets`显式列出的）与登记为外部出具的模板路径；内部模板、F号索引成员、备注内部T号均不构成外部凭据；字段形式链接与关系链接共用此校验，无法核验的活链接字段拒绝。
- `recover`断点：未完成时`transaction.json.recovery`={status:partial, evidence, done[], pending[], taken[], observed, error, at}，命令非零退出且phase仍为failed；taken中记录被取走尚未写回，续办时允许缺失并由事务备份写回；其余缺失或改动一律点名停止。
- 模板类型：内部↔外部出具互转须在`templates.kind_changes`[{code,reason}]写明原因且文件字节必须变化（只换标签拒绝）；外部出具模板不得与任何内部文件字节相同；kind_changes含无关编号拒绝。
- `review`：`sheet`{doc_ids, conclusion}须覆盖impact.sheet.review_docs才可沿用流程表；`templates`[{code, conclusion}]覆盖未更新的stale/review模板。
- `accept_drift`[{path, sha256, reason}]：path为业务根相对路径。仅用于核对后接受正式Word/模板手工改动、缺失（sha256为null）或目标处未登记同名文件；被接受的现有文件进入事务replaced。

拒绝条件：缺少或重复覆盖、锚点不存在或不可点击、内部书签悬空、相对链接不在本次布局、本机绝对路径、模板编号不存在或未被流程节点引用、索引缺少编号链接、有节点行缺材料、候选目录含未登记文件、来源不是台账真实成员、正式成果漂移或未知同名、手工值未保留、准备后候选或正式成果变化、Office锁文件。

事务：transaction.json增加`companions_before`/`companions_after`；before/保存全部原配套文件，写入阶段旧文件移入replaced/，新文件由stage/改名进入；目标出现事务外文件拒绝覆盖。recover要求现场配套文件只属于before或after版本，先把现场移入failed-live-*再恢复。成功事务不可recover。

调用方安全顺序：先verify；有`sheet_manual_edits`时以当前正式表为底稿生成候选并保留手工列，填base_sha256；Word/模板人工改动先核对差异并入候选，再用accept_drift精确确认。只在本批临时目录生成候选，不直接写实时根。

只读核对命令：`inventory`的companions段在已登记时增加`drift`（逐对象role、state、登记/现物摘要，简版Word另有`changed_parts`），`preview`在已登记时增加`companions_drift`；`mirror-check --mirror <同步副本根>`比对登记成果和台账在副本上的状态，输出complete、matched、pending（缺或仍为上一版）；副本出现未知内容则报冲突并退出非零。锁文件错误列出每个`~$`文件的疑似占用对象及受阻命令。

恢复预检（返工新增）：apply在写任何记录之前把台账、当前目录、待核实事项与版本说明的后值摘要登记到transaction.json的`records_after`；`recover`在移动任何对象之前按事务前值、后值及路径实际存在情况预检所有将被替换或移走的记录与版本说明，任一现值不属于事务即拒绝并保持所有现存文件原位，随后用同一观察再核对一次，预检与移动之间发生变化同样停止；移动每个对象前再核摘要。旧事务缺`records_after`时仅当记录仍是原值（或台账与事务内版本台账完全一致）才可恢复，其余按“未知不算本事务”保守拒绝。preview在受保护历史（含Excel）存在Office锁时输出`protected_history_blocked`，apply与verify继续阻断，仓外候选准备不受影响。

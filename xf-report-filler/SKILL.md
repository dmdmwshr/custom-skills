---
name: "xf-report-filler"
description: "根据消防产品底册、联网监测源表和月度模板整理通报目录，生成产品或联网成绩登记材料、年度问题汇总及旧版 .doc 档案。用于消防产品案卷 AI 评审与月报衔接、复评查漏、网上巡查底册登记、月度通报、成绩登记和年度汇总；案卷来源整理、本地核验与归档使用 xf-product-case-registry。"
metadata:
  x-custom-skill: true
  x-source-repo: dmdmwshr/custom-skills
---

# xf-report-filler

执行平台：Windows。先核对本机依赖及用户配置；WSL/Linux 不直接套用此入口，远程载荷须单独核验。安装、发现和业务验收按目标平台分别报告，以对应记录及当前实测为准。

资料权威关系：`D:\工作备份\移动硬盘` 是业务主资料，`E:\文件夹` 仅为备份；路径中的“备份”不改变 D 盘主导身份。默认配置、输入、模板和正式成果使用 D 盘。E 盘备份滞后、离线或不同步只记录备份状态，不阻断正常的 D 盘业务写入，不自动用 E 盘还原 D 盘。资料主从关系不自动改变后台同步设置。

本 skill 分三条工作流：

1. **月度产品与联网监测成绩登记**：整理月度通报目录、校验模板版本、生成 `（X-1）月巡查` 成绩材料、处理当月根层两张通报表待补/定稿，并识别根层工作动态文件。
2. **年度产品监督底册问题汇总**：按需扫描本年各月产品巡查底册，兼容 1 月旧版产品监督网上巡查 `.doc` 源，生成年度根目录下的 `YYYY年产品监督底册问题汇总.docx`。
3. **旧版消防产品档案 `.doc` 批量填报**：从旧 `.doc` 或结构化 JSON 生成《消防产品专项监督抽查卷评查记录表》。

让较弱的模型跑通一个月：读 `references/monthly/runbook.md`，所有命令来自 `scripts/monthly_run.py plan`（统一入口 plan/run/qa，今天早于当月 25 日只能待补）。用户本月明确授权的成品更正放在“本月显式覆盖文件”（`references/monthly/monthly_overrides.md`），不写进脚本。

月度流程是当前优先维护对象。月度任务先读 `references/monthly_workflow.md`，再按任务加载 `references/monthly/00_workflow_router.md` 指定的文件对象和数据源对象文档。年度汇总任务先读 `references/annual_problem_summary/00_workflow_router.md`。机器配置分别见 `resources/monthly_workflow.json` 和 `resources/annual_problem_summary.json`。

## 发现不对必须向用户汇报

凡按本流程应当如何、实际并非如此（数据或人员缺失、名录对不上、通报正文缺承办人或联系人、成品之间不一致、检查没跑、流程被改道），发现时当场向用户汇报，交付时再完整列出，不得只写进批注、执行记录或脚本警告。缺的内容不编造，不用旧值顶替。规则和过渡阶段口径见[缺口与异常汇报](references/monthly/gap_reporting.md)。

## 渐进加载规则

- **先区分评审和登记**。只要求照册登记时，读[产品巡查底册](references/monthly/source_product_register.md)及目标文件对象。用户要求 AI 初评、重跑、复评或查漏时，即使已有人工底册，也先用 `xf-product-case-registry` 的[从原卷评审](../xf-product-case-registry/references/case-review-wording.md#从原卷评审)检查本批原卷，再核底册差异。仅查漏时不改正式材料。
- 用户问整体流程：读本文件、`references/monthly_workflow.md`、`references/monthly/00_workflow_router.md`、`references/monthly/01_directory_model.md`。
- 用户要整理目录：再读 `01_directory_model.md`、`02_template_strategy.md`。
- 用户要处理当月根层两张表：读 `output_R01_office_record.md`、`output_R02_product_stats.md`，以及它们依赖的数据源对象。
- 用户要把月考核表同步到金山文档在线表：另读 `output_R01_online_sheet.md`，用 `scripts/monthly_online_sheet.py`（默认只读 plan；官方 kdocs-cli 优先，未登录时按该文档走 Ego fallback）。
- 用户要生成 `（X-1）月巡查` 成绩：读 `source_product_register.md`、联网源表对象、`output_G01_product_archives.md` 到 `output_G05_monthly_report.md`。
- 用户要生成年度产品问题汇总：读 `references/annual_problem_summary/00_workflow_router.md`、`source_product_register.md`、`output_annual_problem_summary.md`、`validation_and_audit.md`。
- 用户要生成或修正 Word 公文类格式：读 `references/document_style.md`；年度汇总还要读年度输出对象文档。
- 用户指出某个文件不合规：只加载该目标文件对象、它依赖的数据源对象和 `validation_and_audit.md`，再改配置、脚本和测试。
- 新增或修改规则时，必须落到具体文件对象文档、对应工作流配置和测试里，不只写在聊天记录或总览文档中。

正式生成 Word 或 Excel 成品时，先按 `references/artifact-visual-qa.md` 运行 `scripts/artifact_visual_qa.py baseline`：业务源和外部Office模板用 `--source`，实际采用的规则文本用 `--rule-source` 冻结版本。全量渲染后，inspection JSON 必须记录所检查成品的 `artifact_sha256`，再运行 `finalize` 和只读 `verify`。收据为 `qa_pending`、`blocked` 或无法回读时，不能宣称最终验收通过。

## 月度执行顺序

先只读审计，不要直接覆盖成品：

```powershell
python scripts/monthly_workflow_audit.py `
  --bulletin-dir "D:\工作备份\移动硬盘\1、工作\2、产品科技联网\1、产品监督\26年\1、月度通报\2607_通报" `
  --bulletin-year 2026 `
  --bulletin-month 7 `
  --score-year 2026 `
  --score-month 6
```

审计确认后整理目录：

```powershell
python scripts/monthly_file_organizer.py `
  --bulletin-dir "<通报月份目录>" `
  --bulletin-year 2026 `
  --bulletin-month 6 `
  --score-year 2026 `
  --score-month 5 `
  --dry-run
```

当月 25 号前，根层两张表走待补模式：

```powershell
python scripts/monthly_bulletin_root.py `
  --bulletin-dir "<通报月份目录>" `
  --year 2026 `
  --month 6 `
  --score-dir "<通报月份目录>\5月巡查" `
  --score-year 2026 `
  --score-month 5 `
  --mode pending `
  --dry-run
```

25 号当天或之后，在用户确认大队填报数据已最终汇总后，才走定稿核对：

```powershell
python scripts/monthly_bulletin_root.py `
  --bulletin-dir "<通报月份目录>" `
  --year 2026 `
  --month 6 `
  --score-dir "<通报月份目录>\5月巡查" `
  --score-year 2026 `
  --score-month 5 `
  --mode final-audit `
  --dry-run
```

成绩月份巡查目录生成产品和联网成绩材料：

```powershell
python scripts/monthly_grade_register.py `
  --month-dir "<通报月份目录>\5月巡查" `
  --year 2026 `
  --month 5 `
  --bulletin-year 2026 `
  --bulletin-month 6 `
  --dry-run
```

按需审计年度产品问题汇总：

```powershell
python scripts/annual_product_problem_summary.py `
  --year-root "D:\工作备份\移动硬盘\1、工作\2、产品科技联网\1、产品监督\26年" `
  --year 2026 `
  --dry-run `
  --review-json "<审计输出.json>"
```

审计无 blocker 后生成年度汇总：

```powershell
python scripts/annual_product_problem_summary.py `
  --year-root "<年度根目录>" `
  --year 2026 `
  --apply
```

用户修改模板后同步 skill 快照：

```powershell
python scripts/sync_monthly_templates.py --dry-run
python scripts/sync_monthly_templates.py --apply
```

## 月度硬规则

- 交付目录保持历史通报的干净结构：只留当月材料、上月巡查源文件和成品，以及照片、联网明细、产品成绩三个正式子目录。整理脚本在实例化前迁移占位目录中的人工材料；同名同内容去重，内容冲突保留并报告，禁止只新建空目录而不迁移。已核对哈希一致的空白模板副本删除，不再创建 `_模板副本归档`。
- 日志、渲染图、视觉收据、中间数据和必要的操作备份放在业务目录以外的本机临时工作目录，不放入通报目录，也不新建隐藏杂项目录。结束前复查占位名与杂项；历史遗留过程目录只有核对来源和内容后才按本次授权清理，不能按名字盲删。Office 锁文件存在时先关闭对应文件，不移动活动锁文件。
- 通报月份目录和成绩月份巡查目录分开：`6月通报` 根层放 6 月当月表，`6月通报\5月巡查` 放 5 月巡查成绩源和成品。
- 外部模板事实源固定在 `resources/monthly_workflow.json` 的绝对路径；知识库模板库中的 `月通报模板` 是唯一标准模板文件夹，根层放当月通报表和工作动态模板，`（X-1）月巡查` 放用户维护的成绩材料模板；成绩材料模板文件和标准子文件夹使用 `YYYY年（X-1）月...` 命名；产品档案和成绩总表等生成底稿保存在 skill 内。
- 生成 `6月巡查` 成绩时，文件名和成绩数据仍按 6 月；但 `2026年6月消防产品监督成绩` 内各大队产品监督档案的评查日期按通报月份写，例如 `2607_通报\6月巡查` 写 `2026年7月`。
- `产品巡查底册（不发）` 和 `基础信息考评截图（不发）` 是数据源，不标 `【待补】`。
- 根层两张表在当月 25 号最终数据确认前，文件名前加 `【待补】`；表格内不写 `【待补】`，待确认单元格只用红色底色标记。
- 正常生成默认不写联网通报历史；只有本次材料已经验收且用户明确确认后，才可使用 `--update-history`。根层待补、工作动态资料待补和已完成的编制交付分别报告，不把生成成功写成整月定稿。
- R02《消防产品监督统计表》待补范围为 B:K：B 列只补大队人员要求数；I 列网售消防产品检查、J 列维修后灭火器检查、K 列加油和加气站点消防产品检查由人工按“总次数（不合格次数）”填写，不自动推算或覆盖。旧表缺少新增列时保留原结构，仅提示人工核对。
- R01/R02 的案卷类来源是飞书统计快照（`data_sources.case_snapshot`，目录含 `cases/checks/products/monthly.ndjson`，目录不内置：用 `--case-data <目录>`、`XF_FEISHU_SNAPSHOT_DIR` 或本机配置 `~/.xf-report-filler/feishu-snapshot.json` 指定，未配置会明确提示；导出来源/时间/完整性见 `snapshot.info.json`），经 `scripts/feishu_case_source.py` 在 pending 和 final-audit 入口只读使用，口径见 `references/monthly/source_feishu_case_snapshot.md`：统计窗口为上月 26 日至当月 25 日，复查不计入初查类统计，检查、项目、产品行分别计数；日期、大队或标记未知的记录单独列出，不计 0；C、D、E、G 为文书份数，快照没有逐份文书记录，不用不合格案数等代理列比较，只列人工核对；用户上报数和 I、J、K 人工列不被明细推导覆盖。历史 Excel 案卷数据只在显式 `--case-data xxx.xlsx` 时作兼容查询。
- 产品底册黄色高亮问题属于私账：不进入成品，不参与扣分。
- 产品公开问题描述只写底册括号前内容；括号内、`ps` 后、字段级细节只用于内部定位。
- 联网公开描述中 CAD 类写“缺点位图”，PDF 类写“缺火灾防控图”。
- 成绩材料显示格式：产品分数固定 1 位小数；联网监测分数在个人执法统计表固定 1 位小数，在个案成绩表固定 2 位小数。

## 年度问题汇总硬规则

- 年度汇总是独立条线，不改变月度 R01/R02/G01-G06 生成逻辑。
- 默认扫描年度根目录下所有 `*产品巡查底册*.docx` 和 `*产品监督网上巡查.doc`；旧版网上巡查源按大队行、案卷信息行、问题行分段解析。
- 同月多源时，新版修改版底册优先，其次新版普通底册，最后旧版网上巡查 `.doc`。
- 年度汇总只生成封面和正文，不生成可见目录页；Word 左侧导航依靠“大队”一级标题和“月份”二级标题跳转。
- 年度汇总按 `references/document_style.md` 的公文格式生成：标题 2 号方正小标宋，正文 3 号方正仿宋，一级标题 3 号方正黑体，二级标题 3 号方正楷体。
- 年度汇总正文按“大队 -> 月份 -> 案卷 -> 问题”组织；同一案卷信息只出现一次，问题列在案卷下方。
- 年度汇总是内部复核材料，正文保留底册括号内细节和旧版网上巡查 `ps` 备注；`ps` 统一写成中文全角括号格式，如 `（ps：备注内容）`。
- 年度汇总正文不放图片、截图、扣分、扣分说明、分值或条款号；这些只写入 review JSON。
- 年度汇总纳入黄色高亮问题，并在输出中继续标黄；黄色只表示需人工复核，不在年度汇总中自动剔除。
- 月度产品登记公开材料仍只写括号前描述；不要把年度汇总的括号/ps 规则套到月度产品档案、通报或科室表。

## 旧版 `.doc` 填报

读取旧 `.doc` 为 JSON：

```powershell
python scripts/reader.py "<旧.doc绝对路径>" "<中间数据.json>"
```

转换仅在独立临时目录操作输入副本，不在原件旁建立或删除同名`.docx`；转换失败保留断点并报错。旧版和月度批量入口均使用独立Word实例、只读打开模板，不复用或退出用户正在使用的Word实例。

按 `resources/template.json` 的完整结构修改 JSON 后生成：

```powershell
python scripts/writer.py `
  "resources\空表.doc" `
  "<完整数据.json>" `
  "<输出目录>"
```

批量生成时把所有案卷放进一个 JSON 数组，不要循环反复调用 writer。

## 修改本 skill

任何优化、细化、修复本 skill 前，先读 `references/skill_maintenance.md`，按变更类型选择需要加载的对象文档、配置和测试。

只修改受管唯一源码仓 `/srv/workspaces/02-software/02-25-custom-skills` 中的 `xf-report-filler`（不使用旧 Windows 目录 `…\.cc-switch\skills\自建skills` 作开发根，也不在其中 pull 或覆盖）。完成后由 Codex 按受管流程提交推送、发布，再验证安装副本 `C:\Users\12070\.cc-switch\skills\xf-report-filler` 是否同步。

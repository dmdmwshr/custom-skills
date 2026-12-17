import copy
import sys
import tempfile
import types
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from docx import Document
from docx.enum.text import WD_COLOR_INDEX
from openpyxl import Workbook, load_workbook


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import monthly_grade_register as mgr


class MonthlyGradeRegisterMonthTests(unittest.TestCase):
    def test_report_history_text_decoding_supports_utf8_bom_gb18030_and_utf16(self):
        text = '（五）联网监测：梁溪大队。'
        for encoding in ['utf-8', 'utf-8-sig', 'gb18030', 'utf-16']:
            with self.subTest(encoding=encoding):
                self.assertEqual(mgr.decode_legacy_text(text.encode(encoding)), text)

    def test_report_history_converter_uses_a_copy_and_a_private_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / '2026年9月通报.doc'
            source.write_bytes(b'original-report')
            section = '（五）联网监测\n梁溪大队的问题。\n'
            def convert(command, **kwargs):
                isolated = Path(command[-1])
                self.assertNotEqual(isolated, source)
                self.assertEqual(isolated.read_bytes(), b'original-report')
                self.assertTrue(any(value.startswith('-env:UserInstallation=file:///') for value in command))
                isolated.write_bytes(b'converter-metadata-change')
                target = Path(command[command.index('--outdir')+1]) / 'result.txt'
                target.write_text('前文\n' + section + '三、下一步工作要求\n后文', encoding='utf-8-sig', newline='\n')
            with patch.object(mgr, 'find_soffice', return_value='soffice'), patch.object(mgr.subprocess, 'run', side_effect=convert):
                self.assertEqual(mgr.extract_monitor_report_section(source), section)
            self.assertEqual(source.read_bytes(), b'original-report')

    def test_history_is_not_updated_without_an_explicit_request(self):
        self.assertFalse(mgr.history_update_requested(types.SimpleNamespace(no_history_update=False)))
        self.assertTrue(mgr.history_update_requested(types.SimpleNamespace(update_history=True)))
        self.assertFalse(mgr.history_update_requested(types.SimpleNamespace(update_history=True, no_history_update=True)))

    def test_personal_month_name_print_layout_and_template_fonts_are_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            template, output = Path(tmp) / 'template.xlsx', Path(tmp) / '2026年9月个人执法统计表.xlsx'
            workbook = Workbook()
            ws = workbook.active
            ws.title = '2025年12月'
            ws['A6'], ws['B6'], ws['C6'] = '梁溪大队', '张三', '=1+1'
            ws['AA6'].font = mgr.Font(name='方正仿宋_GBK', size=16, bold=True)
            workbook.save(template)
            original = template.read_bytes()
            warnings = mgr.write_personal_stats(template, output,
                [{'short':'梁溪','大队':'梁溪大队','立卷人':'李四','题名':'测试案卷','score':9.5,'no_case':False}],
                [], 9, force=False, year=2026)
            result = load_workbook(output)
            sheet = result.active
            self.assertEqual(sheet.title, '2026年9月')
            self.assertEqual(sheet['C6'].value, '=1+1')
            self.assertEqual((sheet['AA6'].font.name, sheet['AA6'].font.sz, sheet['AA6'].font.bold), ('方正仿宋_GBK',16,True))
            self.assertEqual(sheet.page_setup.orientation, 'landscape')
            self.assertEqual((sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight), (1,0))
            self.assertEqual(sheet.print_title_rows, '$2:$5')
            self.assertIn('$AI$6', str(sheet.print_area))
            self.assertTrue(any('待核对' in warning for warning in warnings))
            self.assertEqual(template.read_bytes(), original)

    def test_personal_sheet_with_cross_sheet_formula_is_not_broken_by_renaming(self):
        with tempfile.TemporaryDirectory() as tmp:
            template, output = Path(tmp) / 'template.xlsx', Path(tmp) / '2026年9月个人执法统计表.xlsx'
            workbook = Workbook()
            workbook.active.title = '2025年12月'
            workbook.create_sheet('汇总')['A1'] = "='2025年12月'!A1"
            workbook.save(template)
            warnings = mgr.write_personal_stats(template, output, [], [], 9, False, year=2026)
            result = load_workbook(output)
            self.assertEqual(result.active.title, '2025年12月')
            self.assertEqual(result['汇总']['A1'].value, "='2025年12月'!A1")
            self.assertTrue(any('公式或图表引用' in warning for warning in warnings))

    def test_default_sources_use_d_as_primary_and_e_only_as_backup(self):
        config = mgr.monthly_workflow.load_config()
        primary = r'D:\工作备份\移动硬盘'
        self.assertEqual(config['storage_policy']['primary_root'], primary)
        self.assertEqual(config['storage_policy']['backup_root'], r'E:\文件夹')
        self.assertFalse(config['storage_policy']['backup_lag_blocks_primary_write'])
        self.assertTrue(str(mgr.monthly_workflow.template_root(config)).startswith(primary))
        for key in ['work_plan', 'case_data']:
            self.assertTrue(str(mgr.monthly_workflow.data_source_path(key, config)).startswith(primary))

    def test_xls_conversion_never_passes_original_to_mutating_converter(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'source.xls'
            original = b'original-xls-evidence'
            source.write_bytes(original)

            def convert(command, **kwargs):
                isolated = Path(command[-1])
                self.assertNotEqual(isolated, source)
                self.assertEqual(isolated.read_bytes(), original)
                isolated.write_bytes(b'converter-updated-internal-metadata')
                output = Path(command[command.index('--outdir')+1]) / 'source.xlsx'
                Workbook().save(output)
                return types.SimpleNamespace(returncode=0)

            with patch.object(mgr, 'find_soffice', return_value='soffice'), patch.object(mgr.subprocess, 'run', side_effect=convert):
                workbook = mgr.load_xls_as_workbook(source)
                try:
                    self.assertEqual(source.read_bytes(), original)
                finally:
                    workbook.close()
                    workbook._xf_temp_dir.cleanup()

    def test_resolve_score_month_prefers_filename(self):
        info = mgr.resolve_score_month(
            r"C:\workspace\5月\2026年5月通报.doc",
            default_year=2026,
        )
        self.assertEqual(info["source"], "filename")
        self.assertEqual((info["score_year"], info["score_month"]), (2026, 5))
        self.assertEqual(info["score_month_key"], "2026-05")

    def test_resolve_score_month_from_folder(self):
        info = mgr.resolve_score_month(
            r"C:\workspace\5月\通报.doc",
            default_year=2026,
        )
        self.assertEqual(info["source"], "folder")
        self.assertEqual((info["score_year"], info["score_month"]), (2026, 5))

    def test_resolve_score_month_falls_back_to_runtime_date(self):
        info = mgr.resolve_score_month(
            r"C:\workspace\通报.doc",
            fallback_date=date(2026, 5, 21),
        )
        self.assertEqual(info["source"], "runtime")
        self.assertEqual((info["score_year"], info["score_month"]), (2026, 5))

    def test_load_monthly_templates_accepts_optimized_external_tree_and_builtin_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            bulletin_dir = mgr.monthly_workflow.bulletin_skeleton_dir(template_dir=base)
            score_dir = mgr.monthly_workflow.score_skeleton_dir(template_dir=base)
            bulletin_dir.mkdir(parents=True)
            score_dir.mkdir(parents=True)
            for name in [
                "X月科室月考核情况记录表.xlsx",
                "X月消防产品监督统计表.xls",
                "X月消防产品工作动态（无锡）.doc",
            ]:
                (bulletin_dir / name).write_bytes(name.encode("utf-8"))
            for name in [
                "YYYY年（X-1）月产品巡查底册（不发）.docx",
                "YYYY年（X-1）月个人执法统计表.xlsx",
                "YYYY年（X-1）月消防监督管理系统消防执法质量（个案成绩）.xls",
                "YYYY年（X-1）月通报.doc",
            ]:
                (score_dir / name).write_bytes(name.encode("utf-8"))

            templates, info = mgr.load_monthly_templates(template_dir=base)

        self.assertIn("product_archive_detail", templates)
        self.assertIn("product_summary", templates)
        self.assertIn("personal_stats", templates)
        self.assertNotIn("office_record", templates)
        self.assertEqual(Path(templates["product_summary"]).name, "YYYY年（X-1）月产品监督成绩总表.xlsx")
        self.assertEqual(info["mode"], "external_plus_builtin")

    def test_resolve_score_month_cross_year(self):
        info = mgr.resolve_score_month(
            r"C:\workspace\1月\2026年1月通报.doc",
            default_year=2026,
        )
        self.assertEqual((info["score_year"], info["score_month"]), (2026, 1))
        self.assertEqual(info["score_month_key"], "2026-01")

    def test_resolve_bulletin_month_from_yymm_bulletin_folder(self):
        info = mgr.resolve_bulletin_month(
            r"C:\workspace\26年\1、月度通报\2607_通报\6月巡查",
            score_year=2026,
            score_month=6,
        )
        self.assertEqual((info["bulletin_year"], info["bulletin_month"]), (2026, 7))
        self.assertEqual(info["source"], "bulletin_folder")

    def test_resolve_bulletin_month_falls_back_to_next_score_month(self):
        info = mgr.resolve_bulletin_month(
            r"C:\workspace\6月巡查",
            score_year=2026,
            score_month=6,
        )
        self.assertEqual((info["bulletin_year"], info["bulletin_month"]), (2026, 7))
        self.assertEqual(info["source"], "score_month_plus_one")

    def test_resolve_bulletin_month_infers_cross_year_from_month_folder(self):
        info = mgr.resolve_bulletin_month(
            r"C:\workspace\1月通报\12月巡查",
            score_year=2026,
            score_month=12,
        )
        self.assertEqual((info["bulletin_year"], info["bulletin_month"]), (2027, 1))

    def test_build_generated_history_record_uses_score_month(self):
        record = mgr.build_generated_history_record(
            2026,
            5,
            r"C:\workspace\5月\2026年5月通报.doc",
            "（五）联网监测",
            [],
            {},
        )
        self.assertEqual(record["month_key"], "2026-05")
        self.assertEqual((record["year"], record["month"]), (2026, 5))

    def test_migrate_monitor_history_records_keeps_existing_months(self):
        history = {
            "version": 1,
            "records": [
                {
                    "year": 2026,
                    "month": 3,
                    "month_key": "2026-03",
                    "report_file": r"C:\workspace\3月\2026年3月通报.doc",
                    "selected_cases": [],
                    "source": "scanned_existing",
                },
                {
                    "year": 2026,
                    "month": 4,
                    "month_key": "2026-04",
                    "report_file": r"C:\workspace\4月\2026年4月通报.doc",
                    "selected_cases": [],
                    "source": "scanned_existing",
                },
                {
                    "year": 2026,
                    "month": 5,
                    "month_key": "2026-05",
                    "report_file": r"C:\workspace\5月\2026年5月通报.doc",
                    "selected_cases": [],
                    "source": "generated",
                },
            ],
        }
        migrated, actions = mgr.migrate_monitor_history_records(history)
        self.assertEqual([item["month_key"] for item in migrated["records"]], ["2026-03", "2026-04", "2026-05"])
        self.assertEqual(actions, [])

    def test_migrate_monitor_history_records_raises_on_conflict(self):
        history = {
            "version": 1,
            "records": [
                {
                    "year": 2026,
                    "month": 5,
                    "month_key": "2026-05",
                    "report_file": r"C:\workspace\5月\2026年5月通报.doc",
                    "selected_cases": [],
                    "source": "generated",
                },
                {
                    "year": 2026,
                    "month": 5,
                    "month_key": "2026-05-copy",
                    "report_file": r"C:\workspace\5月\另一份2026年5月通报.doc",
                    "selected_cases": [],
                    "source": "generated",
                },
            ],
        }
        with self.assertRaises(mgr.HistoryMonthConflict):
            mgr.migrate_monitor_history_records(copy.deepcopy(history))

    def test_find_base_info_prefers_root_normal_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            network = base / "2026年5月联网监测基础信息考评明细表"
            network.mkdir()
            root_file = base / "2026年5月基础信息考评截图（不发）.xls"
            nested_file = network / "5月基础信息考评截图.xls"
            root_file.write_text("root", encoding="utf-8")
            nested_file.write_text("nested", encoding="utf-8")
            self.assertEqual(mgr.find_base_info(base, network), root_file)

    def test_find_base_info_keeps_pending_prefix_compatibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            network = base / "2026年5月联网监测基础信息考评明细表"
            network.mkdir()
            root_file = base / "【待补】5月基础信息考评截图（不发）.xls"
            root_file.write_text("root", encoding="utf-8")
            self.assertEqual(mgr.find_base_info(base, network), root_file)

    def test_find_base_info_falls_back_to_network_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            network = base / "2026年5月联网监测基础信息考评明细表"
            network.mkdir()
            nested_file = network / "5月基础信息考评截图.xls"
            nested_file.write_text("nested", encoding="utf-8")
            self.assertEqual(mgr.find_base_info(base, network), nested_file)

    def test_parse_monitor_note_rejects_pseudo_contact(self):
        person, issues = mgr.parse_monitor_note("3202U01557  消防机构联系人、cad、pdf")
        self.assertEqual(person, "")
        self.assertIn("联系人", issues)

    def test_parse_monitor_note_preserves_missing_contact_issues(self):
        for note, expected in [
            ("4374未关联、监督系统编码、pdf", "未关联、监督系统编码、pdf"),
            ("0405未关联参谋、pdf", "未关联参谋、pdf"),
            ("3202U00026   未关联消防机构联系人、pdf", "未关联消防机构联系人、pdf"),
            ("3202U00405未挂靠、pdf", "未挂靠、pdf"),
        ]:
            with self.subTest(note=note):
                self.assertEqual(mgr.parse_monitor_note(note), ("", expected))

    def test_parse_monitor_note_keeps_real_contact_after_full_identifier(self):
        self.assertEqual(mgr.parse_monitor_note("3202U00440曹云皓、pdf、主机日期"), ("曹云皓", "pdf、主机日期"))
        self.assertEqual(mgr.parse_monitor_note("0440 张杰、cad"), ("张杰", "cad"))

    def test_missing_contact_report_does_not_invent_a_person(self):
        _, text = mgr.build_report_sections([], [{
            "short": "经开", "大队": "经开大队", "index": 1, "score": 9.5,
            "联系人": "", "单位": "测试中学",
            "issues_report": mgr.normalize_monitor_issues("未关联、监督系统编码、pdf、缺维保合同维保记录"),
        }])
        self.assertEqual(text, "经开大队的测试中学存在未关联消防机构联系人、监督系统编码缺失、缺火灾防控图、缺维保合同、缺维保记录。")

    def test_report_text_attribution_gaps_flag_missing_people_for_the_user(self):
        product = ("江阴大队陆凯锐承办的甲公司存在生产通报函正文没划掉“销售”；"
                   "宜兴大队的乙卫生院案卷，生产通报函标题和正文都没划掉“销售”；"
                   "江阴大队本月未完成不合格消防产品案卷。")
        monitor = ("宜兴大队王伟平联系的丙公司存在缺人员信息。"
                   "锡山大队的丁公司存在未关联消防机构联系人、缺人员信息。")
        gaps = mgr.report_text_attribution_gaps(product, monitor)
        self.assertEqual([(g["kind"], g["大队"]) for g in gaps],
                         [("product_undertaker_missing", "宜兴大队"), ("monitor_contact_missing", "锡山大队")])
        self.assertEqual(gaps[1]["单位"], "丁公司")
        self.assertEqual(mgr.report_text_attribution_gaps("江阴大队陆凯锐承办的甲公司存在问题甲。", "宜兴大队王伟平联系的丙公司存在缺人员信息。"), [])

    def test_product_sentence_single_clause_issue_reads_smoothly(self):
        def sentence(errors):
            return mgr.product_report_sentence({"大队": "江阴大队", "立卷人": "陆凯锐", "题名": "甲公司",
                                                "no_case": False, "archive_errors": errors})
        self.assertEqual(sentence(["生产通报函正文没划掉“销售”"]),
                         "江阴大队陆凯锐承办的甲公司存在生产通报函正文没划掉“销售”的问题")
        self.assertEqual(sentence(["送达回执名称不准确"]), "江阴大队陆凯锐承办的甲公司存在送达回执名称不准确")
        self.assertEqual(sentence(["甲不规范", "乙不齐全"]), "江阴大队陆凯锐承办的甲公司存在甲不规范、乙不齐全等问题")
        self.assertEqual(sentence(["未写判定文号、规格型号", "标题没划掉“销售”"]),
                         "江阴大队陆凯锐承办的甲公司存在未写判定文号、规格型号，标题没划掉“销售”等问题")

    def test_product_sentence_without_filer_does_not_leave_an_empty_name(self):
        item = {"大队": "新吴大队", "立卷人": "", "题名": "某公司", "no_case": False,
                "archive_errors": ["审批表写错了文号"]}
        self.assertEqual(mgr.product_report_sentence(item), "新吴大队的某公司存在审批表写错了文号的问题")
        item["立卷人"] = "虞昊"
        self.assertEqual(mgr.product_report_sentence(item), "新吴大队虞昊承办的某公司存在审批表写错了文号的问题")

    def test_monitor_combined_missing_documents_and_drawing_suffixes(self):
        self.assertEqual(mgr.normalize_monitor_issues("缺维保合同维保记录、缺维保记录维保合同、CAD图纸、PDF图纸"),
                         "缺维保合同、缺维保记录、缺维保合同、缺维保记录、缺点位图、缺火灾防控图")

    def test_normalize_monitor_issues_uses_public_cad_pdf_names(self):
        text = mgr.normalize_monitor_issues("cad、CAD、缺cad、缺CAD、CAD图、点位图、pdf、PDF、缺pdf、缺PDF、火灾防控图")
        self.assertNotIn("CAD", text)
        self.assertNotIn("PDF", text)
        self.assertIn("缺点位图", text)
        self.assertIn("缺火灾防控图", text)

    def test_monitor_office_text_uses_public_cad_pdf_names(self):
        text = mgr.monitor_office_text(
            "梁溪",
            [
                {
                    "short": "梁溪",
                    "单位": "测试单位",
                    "issues_raw": "cad、pdf",
                }
            ],
        )
        self.assertEqual(text, "1、测试单位缺点位图、缺火灾防控图")

    def test_blank_product_template_item_is_skipped(self):
        self.assertTrue(mgr.is_blank_product_template_item("（）", "扣分："))
        self.assertTrue(mgr.is_blank_product_template_item(mgr.clean_error_line("3、（）"), "扣分："))
        self.assertFalse(mgr.is_blank_product_template_item("责令限期改正通知书填写不规范", "扣分：3.2 0.1分"))

    def test_product_public_description_uses_text_before_parentheses(self):
        cases = {
            "卷内应有的某文书缺失（缺少责令限期改正通知书审批表、证据保全清单）": "卷内应有的某文书缺失",
            "复查现场照片不齐全（缺少门头）": "复查现场照片不齐全",
            "缺授权委托书（缺授权委托书）": "缺授权委托书",
            "消防产品监督检查记录记录不规范（备注栏未填写）": "消防产品监督检查记录记录不规范",
            "责令限期改正通知书填写不规范 ps：具体问题不能进通报": "责令限期改正通知书填写不规范",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(mgr.public_product_description(raw), expected)
                self.assertEqual(mgr.normalize_broad_description(raw), expected)

    def test_validate_person_matches_allows_missing_monitor_contact(self):
        with tempfile.TemporaryDirectory() as tmp:
            template = Path(tmp) / "个人执法统计表模板.xlsx"
            workbook = Workbook()
            ws = workbook.active
            ws.cell(6, 1).value = "宜兴大队"
            ws.cell(6, 2).value = "张三"
            workbook.save(template)

            mgr.validate_person_matches(
                template,
                [],
                [
                    {
                        "short": "宜兴",
                        "大队": "宜兴大队",
                        "联系人": "",
                        "单位": "测试单位",
                        "note": "3202U01557  消防机构联系人、cad、pdf",
                    }
                ],
            )

    def test_product_detail_leak_guard_detects_parenthetical_detail(self):
        clean_record = {
            "大队": "梁溪大队",
            "short": "梁溪",
            "题名": "测试案卷",
            "立卷人": "张三",
            "no_case": False,
            "errors": ["责令限期改正通知书填写不规范（具体问题不能进通报）"],
            "archive_errors": ["责令限期改正通知书填写不规范"],
        }
        self.assertEqual(mgr.product_detail_leak_issues_for_records([clean_record]), [])
        leaked = copy.deepcopy(clean_record)
        leaked["archive_errors"] = ["责令限期改正通知书填写不规范（具体问题不能进通报）"]
        issues = mgr.product_detail_leak_issues_for_records([leaked])
        self.assertEqual(issues[0]["type"], "product_detail_leak")
        self.assertEqual(issues[0]["fragment"], "具体问题不能进通报")

    def test_product_public_description_guard_detects_semantic_detail_rewrite(self):
        record = {
            "大队": "滨湖大队",
            "short": "滨湖",
            "题名": "测试案卷",
            "立卷人": "张三",
            "no_case": False,
            "errors": ["卷内应有的某文书缺失（缺少责令限期改正通知书审批表、证据保全清单）"],
            "archive_errors": ["责令限期改正通知书审批材料缺失"],
        }
        issues = mgr.product_detail_leak_issues_for_records([record])
        mismatch = [item for item in issues if item["type"] == "product_public_description_mismatch"]
        self.assertEqual(mismatch[0]["expected"], ["卷内应有的某文书缺失"])
        self.assertEqual(mismatch[0]["actual"], ["责令限期改正通知书审批材料缺失"])

    def test_yellow_product_register_issue_is_private_and_not_scored(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "2026年5月产品巡查底册（不发）.docx"
            doc = Document()
            doc.add_paragraph("大队：宜兴大队")
            doc.add_paragraph("题名：测试案卷")
            doc.add_paragraph("编号：3202")
            doc.add_paragraph("立卷人：张三")
            doc.add_paragraph("检查人：李四")
            doc.add_paragraph("错误")
            doc.add_paragraph("1、缺授权委托书（缺授权委托书）")
            doc.add_paragraph("扣分：3.11 0.2分")
            private_issue = doc.add_paragraph()
            private_issue.add_run("2、卷内应有的某文书缺失（私账问题）").font.highlight_color = WD_COLOR_INDEX.YELLOW
            private_deduction = doc.add_paragraph()
            private_deduction.add_run("扣分：3.13 a 0.5分").font.highlight_color = WD_COLOR_INDEX.YELLOW
            doc.save(path)

            records = mgr.parse_product_register(path)

            self.assertEqual(len(records), 1)
            record = records[0]
            self.assertEqual(record["score"], 9.8)
            self.assertEqual(record["errors"], ["缺授权委托书（缺授权委托书）"])
            self.assertEqual(record["archive_errors"], ["缺授权委托书"])
            self.assertEqual(len(record["deductions"]), 1)
            self.assertEqual(record["deductions"][0]["value"], 0.2)
            self.assertEqual(record["ignored_yellow_errors"][0]["description"], "卷内应有的某文书缺失（私账问题）")
            self.assertNotIn("私账问题", mgr.product_office_text(record))

    def test_pending_register_roles_do_not_become_person_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "产品巡查底册.docx"
            doc = Document()
            for line in ("大队：宜兴大队", "题名：测试案卷", "编号：3202", "立卷人：待核对", "检查人：李四"):
                doc.add_paragraph(line)
            doc.save(path)

            record, = mgr.parse_product_register(path)

        self.assertFalse(record["no_case"])
        self.assertEqual(record["立卷人"], "")
        self.assertEqual(record["检查人"], "李四")

    def test_product_archive_review_date_uses_bulletin_month(self):
        batch = mgr.build_product_batch(
            [
                {
                    "大队": "梁溪大队",
                    "short": "梁溪",
                    "题名": "测试案卷",
                    "编号": "3202",
                    "立卷人": "张三",
                    "检查人": "李四",
                    "no_case": False,
                    "deductions": [],
                }
            ],
            2026,
            6,
            inspection_year=2026,
            inspection_month=7,
        )
        self.assertEqual(batch[0]["fields"]["评查日期"], "2026年7月")

    def test_write_personal_stats_marks_product_person_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            template = Path(tmp) / "个人执法统计表模板.xlsx"
            output = Path(tmp) / "2026年5月个人执法统计表.xlsx"
            workbook = Workbook()
            ws = workbook.active
            ws.cell(6, 1).value = "梁溪大队"
            ws.cell(6, 2).value = "张三"
            workbook.save(template)

            warnings = mgr.write_personal_stats(
                template,
                output,
                [
                    {
                        "short": "梁溪",
                        "大队": "梁溪大队",
                        "立卷人": "李四",
                        "题名": "测试案卷",
                        "score": 9.5,
                        "no_case": False,
                    }
                ],
                [],
                5,
                force=True,
            )
            wb = load_workbook(output)
            ws = wb.active
            self.assertIn("待核对", ws.cell(6, 27).value)
            self.assertIn("李四", ws.cell(6, 27).value)
            self.assertEqual(ws.cell(6, 27).fill.fgColor.rgb, "FFFF0000")
            self.assertIsNotNone(ws.cell(6, 27).comment)
            self.assertTrue(any("未找到产品立卷人" in item for item in warnings))

    def test_write_product_summary_formats_product_scores_one_decimal(self):
        with tempfile.TemporaryDirectory() as tmp:
            template = Path(tmp) / "产品监督成绩总表模板.xlsx"
            output = Path(tmp) / "产品监督成绩总表.xlsx"
            workbook = Workbook()
            ws = workbook.active
            ws.cell(2, 1).value = "梁溪大队"
            ws.cell(3, 1).value = "锡山大队"
            workbook.save(template)

            mgr.write_product_summary(
                template,
                output,
                [
                    {"short": "梁溪", "score": 10.0},
                    {"short": "锡山", "score": 9.5},
                ],
                force=True,
            )

            wb = load_workbook(output)
            ws = wb.active
            self.assertEqual(ws.cell(2, 2).value, 10)
            self.assertEqual(ws.cell(2, 2).number_format, mgr.PRODUCT_SCORE_NUMBER_FORMAT)
            self.assertEqual(ws.cell(3, 2).value, 9.5)
            self.assertEqual(ws.cell(3, 2).number_format, mgr.PRODUCT_SCORE_NUMBER_FORMAT)

    def test_write_personal_stats_formats_product_and_monitor_scores(self):
        self.assertEqual(mgr.MONITOR_SCORE_NUMBER_FORMAT, "0.0")
        with tempfile.TemporaryDirectory() as tmp:
            template = Path(tmp) / "个人执法统计表模板.xlsx"
            output = Path(tmp) / "2026年5月个人执法统计表.xlsx"
            workbook = Workbook()
            ws = workbook.active
            ws.cell(6, 1).value = "梁溪大队"
            ws.cell(6, 2).value = "张三"
            workbook.save(template)

            warnings = mgr.write_personal_stats(
                template,
                output,
                [
                    {
                        "short": "梁溪",
                        "大队": "梁溪大队",
                        "立卷人": "张三",
                        "题名": "测试案卷",
                        "score": 10.0,
                        "no_case": False,
                    }
                ],
                [
                    {
                        "short": "梁溪",
                        "大队": "梁溪大队",
                        "联系人": "张三",
                        "单位": "测试单位",
                        "score": 9.7,
                    }
                ],
                5,
                force=True,
            )

            wb = load_workbook(output)
            ws = wb.active
            self.assertEqual(warnings, [])
            self.assertEqual(ws.cell(6, 27).value, 10)
            self.assertEqual(ws.cell(6, 27).number_format, mgr.PRODUCT_SCORE_NUMBER_FORMAT)
            self.assertEqual(ws.cell(6, 28).value, 9.7)
            self.assertEqual(ws.cell(6, 28).number_format, mgr.MONITOR_SCORE_NUMBER_FORMAT)

    def test_write_case_scores_formats_product_and_monitor_scores(self):
        self.assertEqual(mgr.CASE_SCORE_MONITOR_NUMBER_FORMAT, "0.00")

        class FakeCell:
            def __init__(self, value=None):
                self.Value = value
                self.NumberFormat = None

        class FakeSheet:
            def __init__(self):
                self.cells = {(3, 1): FakeCell("梁溪大队")}
                self.PageSetup = types.SimpleNamespace()
                self.UsedRange = types.SimpleNamespace(Address="$A$1:$AA$23")

            def ResetAllPageBreaks(self):
                pass

            def Cells(self, row, col):
                return self.cells.setdefault((row, col), FakeCell())

        class FakeWorkbook:
            def __init__(self, sheet):
                self.sheet = sheet
                self.saved = False
                self.closed = False

            def Worksheets(self, index):
                self.index = index
                return self.sheet

            def Save(self):
                self.saved = True

            def Close(self, save_changes):
                self.closed = True

        class FakeWorkbooks:
            def __init__(self, workbook):
                self.workbook = workbook
                self.opened_path = None

            def Open(self, path):
                self.opened_path = path
                return self.workbook

        class FakeExcel:
            def __init__(self, workbook):
                self.Workbooks = FakeWorkbooks(workbook)
                self.Visible = True
                self.DisplayAlerts = True
                self.quit = False

            def Quit(self):
                self.quit = True

        with tempfile.TemporaryDirectory() as tmp:
            template = Path(tmp) / "个案成绩模板.xls"
            output = Path(tmp) / "个案成绩.xls"
            template.write_bytes(b"fake-xls")
            sheet = FakeSheet()
            workbook = FakeWorkbook(sheet)
            excel = FakeExcel(workbook)
            win32com = types.ModuleType("win32com")
            client = types.ModuleType("win32com.client")
            client.DispatchEx = lambda name: excel
            win32com.client = client

            with patch.dict(sys.modules, {"win32com": win32com, "win32com.client": client}):
                mgr.write_case_scores(
                    template,
                    output,
                    [{"short": "梁溪", "score": 10.0}],
                    {"梁溪": {"avg": 9.7}},
                    force=True,
                )

            self.assertTrue(workbook.saved)
            self.assertTrue(workbook.closed)
            self.assertEqual(sheet.Cells(3, 2).Value, 10.0)
            self.assertEqual(sheet.Cells(3, 2).NumberFormat, mgr.PRODUCT_SCORE_NUMBER_FORMAT)
            self.assertEqual(sheet.Cells(3, 11).Value, 9.7)
            self.assertEqual(sheet.Cells(3, 11).NumberFormat, mgr.CASE_SCORE_MONITOR_NUMBER_FORMAT)

    def test_read_monitor_scores_recomputes_avg_over_10(self):
        class FakeCell:
            def __init__(self, value):
                self.value = value

        class FakeSheet:
            title = "Sheet1"
            max_row = 3

            def __init__(self):
                self.values = {(3, 1): "惠山"}
                for col in range(2, 12):
                    self.values[(3, col)] = 9.7
                self.values[(3, 12)] = 97.2

            def cell(self, row, col):
                return FakeCell(self.values.get((row, col)))

        class FakeWorkbook:
            active = FakeSheet()

        with patch.object(mgr, "load_xls_as_workbook", return_value=FakeWorkbook()):
            scores = mgr.read_monitor_scores(Path("联网监测统计表.xls"))

        self.assertEqual(scores["惠山"]["avg"], 9.7)
        self.assertEqual(mgr.read_monitor_scores.last_warnings[0]["raw_avg"], 97.2)

    def test_default_output_files_do_not_include_score_office_record(self):
        outputs = mgr.build_output_files(Path(r"C:\workspace\6月通报\5月巡查"), 2026, 5)
        self.assertNotIn("office_record", outputs)
        self.assertEqual(outputs["monthly_report"], r"C:\workspace\6月通报\5月巡查\2026年5月通报.doc")

    def test_legacy_output_files_include_score_office_record_when_enabled(self):
        outputs = mgr.build_output_files(
            Path(r"C:\workspace\6月通报\5月巡查"),
            2026,
            5,
            include_score_office_record=True,
        )
        self.assertEqual(outputs["office_record"], r"C:\workspace\6月通报\5月巡查\2026年5月科室月考核情况记录表.xlsx")


if __name__ == "__main__":
    unittest.main()


class CaseScoresPrintLayoutTests(unittest.TestCase):
    def test_print_layout_fits_the_used_range_on_one_a3_landscape_page(self):
        calls = []
        page = types.SimpleNamespace()
        ws = types.SimpleNamespace(PageSetup=page, UsedRange=types.SimpleNamespace(Address="$A$1:$AA$23"),
                                   ResetAllPageBreaks=lambda: calls.append("reset"))
        mgr.apply_one_page_print_layout(ws, mgr.CASE_SCORES_RULES["print_layout"])
        self.assertEqual((page.PaperSize, page.Orientation, page.Zoom), (8, 2, False))
        self.assertEqual((page.FitToPagesWide, page.FitToPagesTall), (1, 1))
        self.assertEqual(page.PrintArea, "$A$1:$AA$23")
        self.assertEqual(calls, ["reset"])

    def test_no_profile_leaves_the_sheet_untouched(self):
        ws = types.SimpleNamespace()
        mgr.apply_one_page_print_layout(ws, {})


class ReportHeadingTests(unittest.TestCase):
    def test_headings_keep_with_next_and_body_does_not(self):
        def paragraph(text):
            fmt = types.SimpleNamespace()
            font = types.SimpleNamespace()
            return types.SimpleNamespace(Range=types.SimpleNamespace(Text=text + "\r", Font=font), Format=fmt)

        items = [paragraph("二、网上监测基本情况"), paragraph("（五）联网监测"), paragraph("梁溪大队沈达兴联系的单位存在问题。")]
        mgr.apply_report_fonts(types.SimpleNamespace(Paragraphs=items))
        self.assertEqual([getattr(i.Format, "KeepWithNext", None) for i in items], [-1, -1, None])


class PaperSizeFallbackTests(unittest.TestCase):
    def test_printer_without_the_paper_keeps_template_paper_and_still_fits_one_page(self):
        class Page:
            Zoom = None

            def __setattr__(self, name, value):
                if name == "PaperSize":
                    raise Rejecting_error()
                object.__setattr__(self, name, value)

        class Rejecting_error(Exception):
            hresult = -2147352567

        page = Page()
        ws = types.SimpleNamespace(PageSetup=page, UsedRange=types.SimpleNamespace(Address="$A$1:$K$13"),
                                   ResetAllPageBreaks=lambda: None)
        mgr.apply_one_page_print_layout(ws, mgr.CASE_SCORES_RULES["print_layout"])
        self.assertEqual((page.FitToPagesWide, page.FitToPagesTall, page.Zoom), (1, 1, False))
        self.assertEqual(page.PrintArea, "$A$1:$K$13")


class UnitNameTypoWarningTests(unittest.TestCase):
    def test_known_source_typo_is_reported_but_never_rewritten(self):
        details = [{"大队": "梁溪大队", "单位": "缺锡市救助管理站", "sheet": "梁溪", "row": 9},
                   {"大队": "滨湖大队", "单位": "无锡市梁溪丽都商业发展有限公司"}]
        warnings = mgr.monitor_unit_name_warnings(details)
        self.assertEqual([w["单位"] for w in warnings], ["缺锡市救助管理站"])
        self.assertEqual(details[0]["单位"], "缺锡市救助管理站")

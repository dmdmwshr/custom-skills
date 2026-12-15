import argparse
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import monthly_workflow as workflow
import monthly_workflow_audit as audit
import monthly_bulletin_root as root


def write_fake_template_tree(template_dir):
    config = workflow.load_config()
    skeleton = workflow.bulletin_skeleton_dir(config=config, template_dir=template_dir)
    skeleton.mkdir(parents=True)
    for item in workflow.templates(config):
        path = workflow.external_template_path(item, config=config, template_dir=template_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"template:{item['file']}".encode("utf-8"))
    for item in workflow.bulletin_root_files(config):
        (skeleton / item["skeleton_file"]).write_bytes(f"root:{item['skeleton_file']}".encode("utf-8"))


class StaffRosterAuditTests(unittest.TestCase):
    def test_headcount_differences_are_reported_not_edited_and_history_is_read_only(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        import staff_roster

        roster = {"counts": {"梁溪大队": 8, "经开大队": 6}, "outside_table": {"轨道交通大队": 5}, "blockers": [],
                  "warnings": [], "info": [], "source": "r.xlsx", "sha256": "AA"}
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            current = base / "2026年11月消防产品监督统计表.xls"
            current.write_bytes(b"x")
            history = base / "old.xls"
            history.write_bytes(b"x")
            template_result = {"statuses": [{"id": "T09", "external_exists": False, "snapshot_exists": False}]}
            args = SimpleNamespace(roster="r.xlsx", bulletin_year=2026, bulletin_month=11, history_r02=[str(history)])
            counts = {str(current): {"梁溪大队": 8, "经开大队": 5}, str(history): {"梁溪大队": 12, "经开大队": 6}}
            with patch.object(staff_roster, "read_roster", return_value=roster), \
                    patch.object(audit, "read_stats_headcounts", side_effect=lambda path: counts[str(path)]):
                report, blockers, warnings = audit.staff_roster_consistency(args, workflow.load_config(), template_result, base)
            self.assertEqual(blockers, [])
            by_target = {item["target"]: item for item in report["differences"]}
            self.assertEqual(by_target["this_month_R02"]["found"], 5)
            self.assertEqual(by_target["this_month_R02"]["roster"], 6)
            self.assertTrue(by_target[next(k for k in by_target if k.startswith("history_"))]["historical_read_only"])
            kinds = [w["type"] for w in warnings]
            self.assertEqual(kinds.count("staff_headcount_differs"), 1)  # history differences are listed in the report, not warned as errors
            self.assertEqual(current.read_bytes(), b"x")

    def test_unreadable_roster_is_reported_without_a_fallback(self):
        from types import SimpleNamespace

        args = SimpleNamespace(roster="/nonexistent/roster.xlsx", bulletin_year=2026, bulletin_month=11, history_r02=None)
        report, blockers, _ = audit.staff_roster_consistency(args, workflow.load_config(), {"statuses": []}, Path("."))
        self.assertFalse(report["ok"])
        self.assertEqual(blockers[0]["code"], "staff_roster_unreadable")


class MonthlyWorkflowAuditTests(unittest.TestCase):
    def test_all_source_readers_prefer_populated_alias_over_empty_standard_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            score = Path(tmp)
            legacy = score / '2026年9月联网检测基础信息考评明细表'
            legacy.mkdir()
            (score / '2026年9月联网监测基础信息考评明细表').mkdir()
            (legacy / '联网监测统计表.xls').write_bytes(b'original-stats')
            self.assertEqual(workflow.find_monitor_directory(score, 2026, 9), legacy)
            self.assertEqual(audit.find_network_dir(score, 2026, 9), legacy)
            sources = root.find_score_sources(score, 9)
            self.assertEqual(sources['network_dir'], legacy)
            self.assertEqual(sources['network_stats'], legacy / '联网监测统计表.xls')

    def test_audit_reports_paths_without_mutating(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            template_dir = base / "模板文件"
            bulletin_dir = base / "26年" / "7月通报"
            score_dir = bulletin_dir / "6月巡查"
            network_dir = score_dir / "2026年6月联网监测基础信息考评明细表"
            network_dir.mkdir(parents=True)
            write_fake_template_tree(template_dir)
            (score_dir / "2026年6月产品巡查底册（不发）.docx").write_bytes(b"product")
            (score_dir / "2026年6月基础信息考评截图（不发）.xls").write_bytes(b"base")
            (network_dir / "联网监测统计表.xls").write_bytes(b"stats")
            work_plan = base / "2026年-产品、科技工作计划.xls"
            case_data = base / "产品案卷数据.xlsx"
            work_plan.write_bytes(b"work")
            case_data.write_bytes(b"case")

            result = audit.run(
                argparse.Namespace(
                    bulletin_dir=str(bulletin_dir),
                    bulletin_year=2026,
                    bulletin_month=7,
                    score_year=2026,
                    score_month=6,
                    template_dir=str(template_dir),
                    work_plan=str(work_plan),
                    case_data=str(case_data),
                )
            )

        self.assertTrue(result["ok"], result["blockers"])
        self.assertEqual(result["score"]["input_files"]["product_register"].split("\\")[-1], "2026年6月产品巡查底册（不发）.docx")
        self.assertIn("monthly_report", result["score"]["outputs"])
        self.assertTrue(result["score"]["error_photo_archive"]["path"].endswith("2026年6月错误照片留档"))
        self.assertIn("error_photo_archive_missing", [warning.get("type") for warning in result["warnings"]])

    def test_error_photo_audit_counts_images_not_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "2026年11月错误照片留档"
            product_records = [{"deductions": [{}, {}]}]
            self.assertFalse(audit.error_photo_status(directory, product_records)["is_dir"])
            self.assertFalse(directory.exists())
            directory.mkdir()
            (directory / "记录.txt").write_text("来源", encoding="utf-8")
            (directory / "未保存.png").touch()
            (directory / "惠山1.PNG").write_bytes(b"example image file")
            result = audit.error_photo_status(directory, product_records)
            self.assertEqual(result["images"], ["惠山1.PNG"])
            self.assertEqual(result["image_count"], 1)
            self.assertEqual(result["effective_deduction_count"], 2)
            self.assertIsNone(audit.error_photo_status(directory, None)["effective_deduction_count"])

    def audit_with_case_source(self, prepare):
        from test_feishu_case_source import standard

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            template_dir = base / "模板文件"
            bulletin_dir = base / "26年" / "7月通报"
            score_dir = bulletin_dir / "6月巡查"
            network_dir = score_dir / "2026年6月联网监测基础信息考评明细表"
            network_dir.mkdir(parents=True)
            write_fake_template_tree(template_dir)
            (score_dir / "2026年6月产品巡查底册（不发）.docx").write_bytes(b"product")
            (score_dir / "2026年6月基础信息考评截图（不发）.xls").write_bytes(b"base")
            (network_dir / "联网监测统计表.xls").write_bytes(b"stats")
            (base / "plan.xls").write_bytes(b"work")
            snapshot = base / "snapshot"
            standard().save(snapshot)
            prepare(snapshot)
            return audit.run(
                argparse.Namespace(
                    bulletin_dir=str(bulletin_dir), bulletin_year=2026, bulletin_month=7,
                    score_year=2026, score_month=6, template_dir=str(template_dir),
                    work_plan=str(base / "plan.xls"), case_data=str(snapshot),
                )
            )

    def test_audit_validates_the_feishu_snapshot_read_only(self):
        result = self.audit_with_case_source(lambda snapshot: None)
        self.assertTrue(result["ok"], result["blockers"])
        status = result["data_sources"]["case_snapshot"]
        self.assertTrue(status["ok"])
        self.assertEqual(set(status["files"]), {"cases", "checks", "products", "monthly"})

    def test_audit_blocks_when_the_snapshot_is_structurally_broken(self):
        result = self.audit_with_case_source(lambda snapshot: (snapshot / "products.ndjson").unlink())
        self.assertFalse(result["ok"])
        self.assertFalse(result["data_sources"]["case_snapshot"]["ok"])
        self.assertTrue(any("飞书统计快照结构校验失败" in b["message"] for b in result["blockers"]))


if __name__ == "__main__":
    unittest.main()

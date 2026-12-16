import json
import sys
import unittest
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import monthly_workflow as workflow


REQUIRED_OBJECT_HEADINGS = [
    "## 数据源解析",
    "## 生成规则",
    "## 不写入内容",
    "## Warning/Blocker",
    "## 验收点",
]

REQUIRED_MAINTENANCE_HEADINGS = [
    "## 变更分级",
    "## 渐进加载",
    "## 修改边界",
    "## 验证矩阵",
    "## 提交同步",
    "## 停止条件",
]

REQUIRED_ANNUAL_OBJECT_DOCS = [
    "source_product_register.md",
    "output_annual_problem_summary.md",
    "validation_and_audit.md",
]


class MonthlyReferenceDocsTests(unittest.TestCase):
    def setUp(self):
        self.config = workflow.load_config()
        self.docs = workflow.reference_docs(self.config)

    def assert_doc_exists(self, value):
        path = workflow.reference_doc_path(value)
        self.assertTrue(path.exists(), f"reference doc missing: {value}")
        return path

    def test_review_from_originals_routes(self):
        root = SCRIPT_DIR.parent
        monthly = root / "references" / "monthly"
        for path in [root / "SKILL.md", *(monthly / (s + ".md") for s in (
            "00_workflow_router", "runbook", "source_product_register",
            "validation_and_audit", "common_case_scoring",
        ))]:
            with self.subTest(path=path):
                text = path.read_text(encoding="utf-8")
                self.assertIn("case-review-wording.md#从原卷评审", text)
        register = (monthly / "source_product_register.md").read_text(encoding="utf-8")
        for phrase in ("照册登记", "独立查原卷", "仅查漏", "保留现分"):
            self.assertIn(phrase, register)
        scoring = (monthly / "common_case_scoring.md").read_text(encoding="utf-8")
        for phrase in ("主承办人", "最后有效审批人", "不能跨批套用"):
            self.assertIn(phrase, scoring)

    def test_gap_reporting_rule_is_reachable_and_names_the_checks(self):
        root = Path(__file__).resolve().parents[1]
        monthly = root / "references" / "monthly"
        gap = (monthly / "gap_reporting.md").read_text(encoding="utf-8")
        for phrase in ("当场", "不能代替向用户汇报", "承办的", "联系的", "check_report_attribution.py", "过渡阶段口径"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, gap)
        self.assertIn("gap_reporting.md", (root / "SKILL.md").read_text(encoding="utf-8"))
        for name in ("00_workflow_router", "runbook", "output_G05_monthly_report", "output_G03_personal_stats", "validation_and_audit"):
            with self.subTest(name=name):
                self.assertIn("gap_reporting.md", (monthly / (name + ".md")).read_text(encoding="utf-8"))

    def test_reference_docs_cover_config_objects(self):
        for key in ["overview", "router", "directory_model", "template_strategy", "validation_and_audit"]:
            with self.subTest(section=key):
                self.assert_doc_exists(self.docs[key])

        for key in self.config["data_sources"]:
            with self.subTest(data_source=key):
                self.assertIn(key, self.docs["data_sources"])
                self.assert_doc_exists(self.docs["data_sources"][key])

        for item in self.config["templates"]:
            with self.subTest(template=item["id"]):
                self.assertIn(item["id"], self.docs["templates"])
                self.assert_doc_exists(self.docs["templates"][item["id"]])

        for item in self.config.get("excluded_templates", []):
            with self.subTest(excluded_template=item["id"]):
                self.assertIn(item["id"], self.docs["templates"])
                self.assert_doc_exists(self.docs["templates"][item["id"]])

        for item in self.config["bulletin_root_files"]:
            with self.subTest(root_file=item["id"]):
                self.assertIn(item["id"], self.docs["bulletin_root_files"])
                self.assert_doc_exists(self.docs["bulletin_root_files"][item["id"]])

        for item in self.config["grade_outputs"]:
            with self.subTest(grade_output=item["id"]):
                self.assertIn(item["id"], self.docs["grade_outputs"])
                self.assert_doc_exists(self.docs["grade_outputs"][item["id"]])

    def test_object_docs_have_required_structure(self):
        monthly_dir = workflow.SKILL_DIR / "references" / "monthly"
        object_docs = sorted(monthly_dir.glob("source_*.md")) + sorted(monthly_dir.glob("output_*.md"))
        self.assertGreaterEqual(len(object_docs), 10)
        for path in object_docs:
            text = path.read_text(encoding="utf-8")
            with self.subTest(doc=path.name):
                for heading in REQUIRED_OBJECT_HEADINGS:
                    self.assertIn(heading, text)

    def test_skill_entry_points_to_router_not_long_rule_dump(self):
        skill_text = (workflow.SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("references/monthly_workflow.md", skill_text)
        self.assertIn("references/monthly/00_workflow_router.md", skill_text)
        self.assertIn("references/annual_problem_summary/00_workflow_router.md", skill_text)
        self.assertIn("references/skill_maintenance.md", skill_text)
        self.assertIn("渐进加载规则", skill_text)

    def test_skill_maintenance_doc_is_the_self_update_entry(self):
        maintenance_path = workflow.SKILL_DIR / "references" / "skill_maintenance.md"
        self.assertTrue(maintenance_path.exists())
        maintenance_text = maintenance_path.read_text(encoding="utf-8")
        for heading in REQUIRED_MAINTENANCE_HEADINGS:
            with self.subTest(heading=heading):
                self.assertIn(heading, maintenance_text)
        self.assertIn("新增业务条线类", maintenance_text)

        router_text = (workflow.SKILL_DIR / "references" / "monthly" / "00_workflow_router.md").read_text(encoding="utf-8")
        self.assertIn("../skill_maintenance.md", router_text)
        self.assertIn("规则变更或小改动", router_text)

    def test_annual_problem_summary_docs_are_routed_and_structured(self):
        config_path = workflow.SKILL_DIR / "resources" / "annual_problem_summary.json"
        self.assertTrue(config_path.exists())
        config = json.loads(config_path.read_text(encoding="utf-8"))
        annual_docs = config["reference_docs"]
        for key in ["router", "source_product_register", "output_summary", "validation_and_audit"]:
            with self.subTest(annual_doc=key):
                self.assert_doc_exists(annual_docs[key])

        annual_dir = workflow.SKILL_DIR / "references" / "annual_problem_summary"
        for name in REQUIRED_ANNUAL_OBJECT_DOCS:
            text = (annual_dir / name).read_text(encoding="utf-8")
            with self.subTest(doc=name):
                for heading in REQUIRED_OBJECT_HEADINGS:
                    self.assertIn(heading, text)

    def test_visual_qa_contract_is_shared_and_artifact_specific(self):
        qa_path = workflow.SKILL_DIR / "references" / "artifact-visual-qa.md"
        self.assertTrue(qa_path.exists())
        self.assertTrue((workflow.SKILL_DIR / "scripts" / "artifact_visual_qa.py").exists())
        qa_text = qa_path.read_text(encoding="utf-8")
        for marker in [
            "visual_qa_receipt",
            "sources_unchanged",
            "## Word 成品",
            "## Excel 成品",
            "outcome=passed|blocked|qa_pending",
        ]:
            self.assertIn(marker, qa_text)

        monthly_text = (workflow.SKILL_DIR / "references" / "monthly" / "validation_and_audit.md").read_text(encoding="utf-8")
        annual_text = (workflow.SKILL_DIR / "references" / "annual_problem_summary" / "validation_and_audit.md").read_text(encoding="utf-8")
        self.assertIn("../artifact-visual-qa.md", monthly_text)
        self.assertIn("`.doc/.docx`", monthly_text)
        self.assertIn("`.xls/.xlsx`", monthly_text)
        self.assertIn("../artifact-visual-qa.md", annual_text)
        self.assertIn("review JSON 继续只承担内容审计", annual_text)


if __name__ == "__main__":
    unittest.main()

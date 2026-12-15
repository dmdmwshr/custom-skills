"""Synthetic review logs only. No local case material."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import case_review_check as check


class ReviewLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "test.zip"
        self.make(9)
        self.mock = patch.object(check, "pdf_pages", return_value=2)
        self.mock.start()
        self.addCleanup(self.mock.stop)
        self.source = check.inventory(self.path, {})
        self.log = copy.deepcopy(self.source)
        for x in self.log["members"]:
            x["pages"] = ["公文首页，已核文号", "附件已比对印章"]
        self.log["members"][0]["pages"][0] = "[函] 生产函原页"
        self.log["checks"] = dict.fromkeys(check.SECTIONS, "附件中已定位相应记录")
        self.log["letters"] = [dict(page="1-1", kind="生产", form="盖章原件",
                                   title="划掉销售", body="保留销售",
                                   approval="第2页只批生产", receipt="第3件对应生产")]

    def make(self, count):
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr("关于通报涉嫌违法生产的函.pdf", b"letter")
            for i in range(1, count):
                z.writestr(f"{i}.pdf", str(i).encode())

    def test_complete_records_are_not_a_score(self):
        self.assertEqual(check.issues(self.source, self.log), [])

    def test_new_package(self):
        self.make(23)
        self.assertIn("摘要", check.issues(check.inventory(self.path, {}), self.log)[0])

    def test_member_or_page_omitted(self):
        for key in ("sha256", "number", "name", "pages"):
            bad = copy.deepcopy(self.log)
            del bad["members"][-1][key]
            self.assertTrue(check.issues(self.source, bad))
        self.log["members"][-1]["pages"][-1] = "已看"
        self.assertIn("9-2", str(check.issues(self.source, self.log)))

    def test_each_letter_field_and_location(self):
        for key in ("page", *check.FIELDS):
            bad = copy.deepcopy(self.log)
            bad["letters"][0][key] = ""
            self.assertTrue(check.issues(self.source, bad), key)
        self.log["letters"].clear()
        self.assertIn("逐函", str(check.issues(self.source, self.log)))

    def test_second_letter_and_batch_comparison(self):
        self.log["letters"].append(dict(self.log["letters"][0], page="1-2", kind="销售", body=""))
        self.log["checks"]["底册差异与同类反查"] = ""
        errors = str(check.issues(self.source, self.log))
        self.assertIn("1-2", errors)
        self.assertIn("反查", errors)

    def test_combined_document(self):
        self.log["members"][0]["pages"][1] = "[函] 第二页另有销售函"
        self.assertIn("1-2", str(check.issues(self.source, self.log)))
        self.log["letters"].append(dict(self.log["letters"][0], page="1-2", kind="销售"))
        self.assertEqual(check.issues(self.source, self.log), [])

    def test_letter_with_approval_or_receipt(self):
        names = ["关于通报涉嫌违法生产消防产品案件的函及审批表.PDF", "通报函、审批表及送达回证.pdf",
                 "关于通报涉嫌违法生产消防产品案件的函及送达回证.pdf", "通报函审批表.pdf",
                 "关于通报涉嫌违法生产消防产品案件的函的送达回证.pdf", "呈请审批（通报函）.pdf"]
        data = {"members": [dict(number=i, name=name) for i, name in enumerate(names, 1)]}
        self.assertEqual({1, 2, 3}, check.letter_members(data))

    def test_render_binding(self):
        with zipfile.ZipFile(self.path, "w") as z:
            z.writestr("office.doc", b"word")
        with self.assertRaises(ValueError):
            check.inventory(self.path, {})
        render = self.path.with_suffix(".pdf")
        render.write_bytes(b"first")
        log = check.inventory(self.path, {1: render})
        render.write_bytes(b"second")
        self.assertIn("来源", str(check.issues(check.inventory(self.path, {1: render}), log)))


if __name__ == "__main__":
    unittest.main()

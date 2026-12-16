import tempfile
import unittest
from pathlib import Path

import check_report_attribution as check


class CheckReportAttributionTests(unittest.TestCase):
    def run_text(self, body):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "通报.txt"
            path.write_text(body, encoding="utf-8")
            return check.main([str(path)])

    def test_complete_names_pass(self):
        body = ("二、网上监测基本情况\n（四）消防产品\n江阴大队陆凯锐承办的甲公司存在问题甲。\n"
                "（五）联网监测\n宜兴大队王伟平联系的丙公司存在缺人员信息。\n三、下一步工作要求\n")
        self.assertEqual(self.run_text(body), 0)

    def test_missing_names_exit_with_gap_code(self):
        body = ("（四）消防产品\n江阴大队的甲公司案卷，问题甲。\n"
                "（五）联网监测\n锡山大队的丁公司存在缺人员信息。\n三、下一步工作要求\n")
        self.assertEqual(self.run_text(body), 3)

    def test_missing_section_is_reported(self):
        self.assertEqual(self.run_text("没有任何章节"), 3)


if __name__ == "__main__":
    unittest.main()

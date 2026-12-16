"""检查成品通报正文：每个产品案子要有承办人，每个联网案子要有联系人。

用法：python scripts/check_report_attribution.py <通报.txt|通报.docx|通报.doc>
退出码 0 表示都有人；3 表示有缺口，缺口清单是必须向用户汇报的内容。
.doc 通过本机 Word 只读读取，只在 Windows 可用。手写、改写或用临时脚本生成过通报时，必须对最终文件运行本检查。
"""
import json
import re
import sys
from pathlib import Path

import monthly_grade_register as grade


def read_text(path):
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".txt":
        return path.read_text(encoding="utf-8-sig")
    if suffix == ".docx":
        from docx import Document
        return "\n".join(p.text for p in Document(str(path)).paragraphs)
    if suffix == ".doc":
        import win32com.client
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        try:
            doc = word.Documents.Open(str(path.resolve()), ReadOnly=True, AddToRecentFiles=False)
            try:
                return doc.Content.Text.replace("\r", "\n")
            finally:
                doc.Close(False)
        finally:
            word.Quit()
    raise SystemExit(f"不支持的文件类型：{suffix}")


def split_sections(text):
    product = re.search(r"（四）消防产品\s*(.*?)(?=（五）联网监测|三、下一步工作要求|$)", text, re.S)
    monitor = re.search(r"（五）联网监测\s*(.*?)(?=三、下一步工作要求|$)", text, re.S)
    return (product.group(1).strip() if product else ""), (monitor.group(1).strip() if monitor else "")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        raise SystemExit(__doc__)
    product, monitor = split_sections(read_text(argv[0]))
    missing_sections = [name for name, body in (("（四）消防产品", product), ("（五）联网监测", monitor)) if not body]
    gaps = grade.report_text_attribution_gaps(product, monitor.replace("\n", ""))
    result = {"file": argv[0], "missing_sections": missing_sections, "gaps_to_report": gaps}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 3 if gaps or missing_sections else 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Check a local review log against an original ZIP. No OCR, legal findings or scores."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import zipfile

SECTIONS = ("身份与目录", "检查与产品", "判定限改与保全", "通报与审批", "送达与照片",
            "人员与流程", "底册差异与同类反查", "缺口与计分处理")
FIELDS = ("kind", "form", "title", "body", "approval", "receipt")
LETTER = re.compile(r"产函字|通报.*函")
SKIP = re.compile(r"审批|回证|送达|邮寄")
COMBINED = re.compile(r"函[、，,及与和+]")
IMAGES = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}


def digest(path):
    with path.open("rb") as f:
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
        return h.hexdigest()


def pdf_pages(data):
    import fitz
    with fitz.open(stream=data, filetype="pdf") as doc:
        if doc.needs_pass or doc.page_count < 1:
            raise ValueError("PDF 需解锁或无可读页")
        return doc.page_count


def inventory(source, renders):
    original = digest(source)
    members = []
    unused = set(renders)
    with zipfile.ZipFile(source) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            number = len(members) + 1
            suffix = Path(info.filename).suffix.lower()
            data = archive.read(info)
            item = dict(number=number, name=info.filename, sha256=hashlib.sha256(data).hexdigest())
            if suffix == ".pdf":
                size = pdf_pages(data)
            elif suffix in IMAGES:
                import io
                from PIL import Image
                with Image.open(io.BytesIO(data)) as im:
                    size = getattr(im, "n_frames", 1)
                    im.verify()
            elif number in renders:
                pdf = renders[number].read_bytes()
                item["render_sha256"] = hashlib.sha256(pdf).hexdigest()
                size = pdf_pages(pdf)
                unused.remove(number)
            else:
                raise ValueError(f"第 {number} 件需本地渲染件 --render {number}=转出.pdf")
            item["pages"] = [""] * size
            members.append(item)
    if not members or unused or original != digest(source):
        raise ValueError("空包、渲染序号不匹配或核查中原包改变")
    return {"zip_sha256": original, "members": members, "checks": dict.fromkeys(SECTIONS, ""),
            "letters": []}


def letter_members(log):
    result = set()
    for item in log["members"]:
        # A letter bundled with its approval or receipt still requires review.
        name = item["name"]
        match = COMBINED.search(name)
        target = name[:match.end() - 1] if match else name
        if LETTER.search(target) and not SKIP.search(target):
            result.add(item["number"])
    return result


def filled(s):
    return isinstance(s, str) and s.strip().lower() not in {
        "", "-", "/", "待查", "待核", "待核对", "未核", "未查", "未审", "已查", "已看", "已审",
        "无", "正常", "通过", "不适用", "ok", "todo", "n/a"}


def issues(expected, log):
    if not isinstance(log, dict) or log.get("zip_sha256") != expected["zip_sha256"]:
        return ["原包摘要不符，请按当前包重新清点"]
    errors = []
    rows = log.get("members")
    if not isinstance(rows, list) or len(rows) != len(expected["members"]):
        return ["文件数不符"]
    valid = set()
    marked = set()
    for x, y in zip(expected["members"], rows):
        n = x["number"]
        if not isinstance(y, dict) or any(x.get(k) != y.get(k) for k in
                                         ("number", "name", "sha256", "render_sha256")):
            errors.append(f"第 {n} 件来源或顺序不符")
            continue
        pages = y.get("pages")
        if not isinstance(pages, list) or len(pages) != len(x["pages"]):
            errors.append(f"第 {n} 件页数不符")
            continue
        for p, value in enumerate(pages, 1):
            valid.add(f"{n}-{p}")
            if isinstance(value, str) and value.lstrip().startswith("[函]"):
                marked.add(f"{n}-{p}")
            if not filled(value) or (isinstance(value, str) and value.strip() == "[函]"):
                errors.append(f"{n}-{p} 缺逐页事实")
    checks = log.get("checks")
    for name in SECTIONS:
        if not isinstance(checks, dict) or not filled(checks.get(name)):
            errors.append(f"缺核查记录 {name}")
    letters = log.get("letters")
    if not isinstance(letters, list):
        return errors + ["缺逐函记录"]
    pending = letter_members(expected)
    seen = set()
    recorded = set()
    for i, row in enumerate(letters, 1):
        if not isinstance(row, dict) or not isinstance(row.get("page"), str) or row["page"] not in valid:
            errors.append(f"函 {i} 缺有效原页")
            continue
        page = row["page"]
        if page not in marked:
            errors.append(f"{page} 请核实原页并在记录开头标 [函]")
        recorded.add(page)
        pending.discard(int(page.split("-")[0]))
        key = (page, str(row.get("kind")))
        if key in seen:
            errors.append(f"{page} 重复记录同一函")
        seen.add(key)
        for k in FIELDS:
            if not filled(row.get(k)):
                errors.append(f"{page} 缺 {k}")
    errors.extend(f"{page} 已标记函件但缺逐函记录" for page in sorted(marked - recorded))
    errors.extend(f"第 {n} 件缺逐函记录" for n in sorted(pending))
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip", type=Path)
    parser.add_argument("--render", action="append", default=[], metavar="N=PDF")
    out = parser.add_mutually_exclusive_group(required=True)
    out.add_argument("--prepare", type=Path)
    out.add_argument("--check", type=Path)
    args = parser.parse_args()
    renders = {}
    for arg in args.render:
        n, path = arg.split("=", 1)
        if int(n) in renders:
            raise ValueError(f"渲染序号重复 {n}")
        renders[int(n)] = Path(path)
    expected = inventory(args.zip, renders)
    if args.prepare:
        expected["letters"] = [dict(page=f"{n}-1", **dict.fromkeys(FIELDS, ""))
                               for n in sorted(letter_members(expected))]
        with args.prepare.open("x", encoding="utf-8") as f:
            json.dump(expected, f, ensure_ascii=False, indent=2)
        print("已建空表，请逐页核查并按实补全合订件内的函")
        return 0
    log = json.loads(args.check.read_text(encoding="utf-8-sig"))
    errors = issues(expected, log)
    print(json.dumps(dict(files=len(expected["members"]),
                          pages=sum(len(x["pages"]) for x in expected["members"]),
                          errors=errors, scope="核对原包和记录覆盖，未判断事实或分值"), ensure_ascii=False))
    return int(bool(errors))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, ImportError) as exc:
        sys.exit(f"未完成核查 {exc}")

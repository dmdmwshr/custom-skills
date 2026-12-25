from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib
import json
import mimetypes
import os
import re
import shutil
import sys
import time
from datetime import UTC, date, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker
from pypdf import PdfReader, PdfWriter

if __package__:
    from . import image_pdf, initial_scope, ledger_views, normalized_sources, office_normalized, recheck_rounds
    from .ocr_runtime import OcrError, adopt_existing_results, run_ocr
    from .workflow_reporting import ReportingError, record_timing, render_report, write_report
else:
    import image_pdf
    import initial_scope
    import ledger_views
    import normalized_sources
    import office_normalized
    import recheck_rounds
    from ocr_runtime import OcrError, adopt_existing_results, run_ocr
    from workflow_reporting import ReportingError, record_timing, render_report, write_report

VERSION = "2.1.0"
SKILL_ROOT = Path(__file__).resolve().parents[1]


class RegistryError(RuntimeError):
    pass


# MinerU 包装脚本是无 BOM 的 UTF-8。Windows PowerShell 5.1 会按本机 ANSI
# 代码页误读其中的中文，因此必须使用能原生解析 UTF-8 的 PowerShell 7。
SYSTEM_POWERSHELL = Path(shutil.which("pwsh.exe") or "__missing_pwsh__")
MINERU_SCRIPT = Path(r"D:\Program_Files\MinerU-Docker\run-mineru-docker.ps1")
SCHEMA_PATH = SKILL_ROOT / "references" / "CaseImportManifestV2.schema.json"
PROJECT_NO = re.compile(r"^\d{8}[A-Z]\d{9}$")
UUID = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-8][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$"
)
SHA256 = re.compile(r"^sha256:[a-f0-9]{64}$")
CLIENT_REF = re.compile(r"^[a-z][a-z0-9:_-]{0,159}$")
BRIGADES = {"JIANGYIN", "YIXING", "LIANGXI", "XISHAN", "HUISHAN", "BINHU", "XINWU", "JINGKAI"}
# Local business entities beyond the eight cloud brigades; they never widen cloud reporting scopes.
LOCAL_ONLY_BRIGADES = {"SHUISHANG": "水上大队"}
LOCAL_BRIGADES = BRIGADES | set(LOCAL_ONLY_BRIGADES)
FORMS = {"ROUTINE", "SPECIAL", "COMPLAINT", "OTHER", "UNKNOWN"}
METHODS, RESULTS, TRI = (
    {"ONSITE", "SAMPLING"},
    {"QUALIFIED", "UNQUALIFIED", "PENDING", "UNKNOWN"},
    {"YES", "NO", "UNKNOWN"},
)
ACCESS = {"CCC", "TECHNICAL_APPRAISAL", "NOT_APPLICABLE", "UNKNOWN"}
VERSIONS = {"ELECTRONIC", "SCANNED"}

# Explicit production fixed-slot map: code -> (multiplicity, stage).
SLOT_META: dict[str, tuple[str, str | None]] = {
    "OTHER_ATTACHMENT": ("OTHER", None),
    "AUTHORIZATION_LETTER": ("CASE", None),
    "BUSINESS_LICENSE": ("CASE", None),
    "INITIAL_INSPECTION_RECORD": ("INSPECTION", "INITIAL_CHECK"),
    "INITIAL_ONSITE_PHOTO": ("INSPECTION", "INITIAL_CHECK"),
    "INITIAL_CCC_CERTIFICATE": ("PRODUCT", "INITIAL_CHECK"),
    "INITIAL_TECHNICAL_APPRAISAL_CERTIFICATE": ("PRODUCT", "INITIAL_CHECK"),
    "INITIAL_TYPE_TEST_REPORT": ("PRODUCT", "INITIAL_CHECK"),
    "INITIAL_PURCHASE_RECORD_INVOICE": ("PRODUCT", "INITIAL_CHECK"),
    "INITIAL_MAINTENANCE_RECORD": ("PRODUCT", "INITIAL_CHECK"),
    "INITIAL_SAMPLING_FORM": ("PRODUCT", "INITIAL_CHECK"),
    "INITIAL_SAMPLING_TEST_REPORT": ("PRODUCT", "INITIAL_CHECK"),
    "INITIAL_QUALITY_RESULT_APPROVAL": ("INSPECTION", "INITIAL_CHECK"),
    "INITIAL_QUALITY_RESULT_NOTICE": ("INSPECTION", "INITIAL_CHECK"),
    "INITIAL_QUALITY_RESULT_RECEIPT": ("INSPECTION", "INITIAL_CHECK"),
    "INITIAL_REINSPECTION_APPLICATION": ("PRODUCT", "INITIAL_CHECK"),
    "INITIAL_REINSPECTION_ACCEPTANCE": ("PRODUCT", "INITIAL_CHECK"),
    "INITIAL_REINSPECTION_REPORT": ("PRODUCT", "INITIAL_CHECK"),
    "INITIAL_REINSPECTION_QUALITY_RESULT_APPROVAL": ("INSPECTION", "INITIAL_CHECK"),
    "INITIAL_REINSPECTION_QUALITY_RESULT_NOTICE": ("INSPECTION", "INITIAL_CHECK"),
    "INITIAL_REINSPECTION_QUALITY_RESULT_RECEIPT": ("INSPECTION", "INITIAL_CHECK"),
    "ONSITE_UNQUALIFIED_APPROVAL": ("INSPECTION", "INITIAL_CHECK"),
    "ONSITE_UNQUALIFIED_NOTICE": ("INSPECTION", "INITIAL_CHECK"),
    "ONSITE_UNQUALIFIED_RECEIPT": ("INSPECTION", "INITIAL_CHECK"),
    "RECTIFICATION_APPROVAL": ("INSPECTION", "INITIAL_CHECK"),
    "RECTIFICATION_ORDER": ("INSPECTION", "INITIAL_CHECK"),
    "RECTIFICATION_RECEIPT": ("INSPECTION", "INITIAL_CHECK"),
    "EVIDENCE_PRESERVATION_APPROVAL": ("INSPECTION", "INITIAL_CHECK"),
    "EVIDENCE_PRESERVATION_DECISION": ("INSPECTION", "INITIAL_CHECK"),
    "EVIDENCE_PRESERVATION_INVENTORY": ("INSPECTION", "INITIAL_CHECK"),
    "ILLEGAL_PRODUCT_NOTIFICATION_APPROVAL": ("NOTIFICATION_TARGET", "INITIAL_CHECK"),
    "ILLEGAL_PRODUCT_NOTIFICATION_LETTER": ("NOTIFICATION_TARGET", "INITIAL_CHECK"),
    "ILLEGAL_PRODUCT_NOTIFICATION_RECEIPT": ("NOTIFICATION_TARGET", "INITIAL_CHECK"),
    "RECHECK_INSPECTION_RECORD": ("INSPECTION", "RECHECK"),
    "RECHECK_ONSITE_PHOTO": ("INSPECTION", "RECHECK"),
    "RECHECK_CCC_CERTIFICATE": ("PRODUCT", "RECHECK"),
    "RECHECK_TECHNICAL_APPRAISAL_CERTIFICATE": ("PRODUCT", "RECHECK"),
    "RECHECK_TYPE_TEST_REPORT": ("PRODUCT", "RECHECK"),
    "RECHECK_PURCHASE_RECORD_INVOICE": ("PRODUCT", "RECHECK"),
    "RECHECK_MAINTENANCE_RECORD": ("PRODUCT", "RECHECK"),
    "RECHECK_SAMPLING_FORM": ("PRODUCT", "RECHECK"),
    "RECHECK_SAMPLING_TEST_REPORT": ("PRODUCT", "RECHECK"),
    "RECHECK_QUALITY_RESULT_APPROVAL": ("INSPECTION", "RECHECK"),
    "RECHECK_QUALITY_RESULT_NOTICE": ("INSPECTION", "RECHECK"),
    "RECHECK_QUALITY_RESULT_RECEIPT": ("INSPECTION", "RECHECK"),
    "RECHECK_REINSPECTION_APPLICATION": ("PRODUCT", "RECHECK"),
    "RECHECK_REINSPECTION_ACCEPTANCE": ("PRODUCT", "RECHECK"),
    "RECHECK_REINSPECTION_REPORT": ("PRODUCT", "RECHECK"),
    "RECHECK_REINSPECTION_QUALITY_RESULT_APPROVAL": ("INSPECTION", "RECHECK"),
    "RECHECK_REINSPECTION_QUALITY_RESULT_NOTICE": ("INSPECTION", "RECHECK"),
    "RECHECK_REINSPECTION_QUALITY_RESULT_RECEIPT": ("INSPECTION", "RECHECK"),
}
PHOTO_SLOTS = {"INITIAL_ONSITE_PHOTO", "RECHECK_ONSITE_PHOTO"}


def utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as error:
        raise RegistryError(f"文件不存在：{path}") from error
    except json.JSONDecodeError as error:
        raise RegistryError(f"JSON 格式错误：{path}") from error
    if not isinstance(value, dict):
        raise RegistryError(f"JSON 顶层必须是对象：{path}")
    return value


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    temporary.replace(path)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def safe_relative(value: str) -> str:
    normalized = value.replace("\\", "/")
    parts = PurePosixPath(normalized).parts
    if (
        not normalized
        or normalized.startswith("/")
        or re.match(r"^[A-Za-z]:/", normalized)
        or "." in parts
        or ".." in parts
        or "\0" in normalized
    ):
        raise RegistryError(f"不安全的相对路径：{value}")
    return PurePosixPath(normalized).as_posix()


def inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def pdf_info(path: Path) -> tuple[str, int]:
    if not path.is_file() or not path.read_bytes()[:5].startswith(b"%PDF-"):
        raise RegistryError(f"不是 PDF：{path}")
    try:
        pages = len(PdfReader(str(path), strict=False).pages)
    except Exception as error:
        raise RegistryError(f"PDF 无法读取：{path}") from error
    if pages < 1:
        raise RegistryError(f"PDF 没有页面：{path}")
    return file_sha256(path), pages


def sniff_mime(path: Path) -> str:
    head = path.read_bytes()[:8]
    if head.startswith(b"%PDF-"):
        return "application/pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"PK\x03\x04"):
        return "application/zip"
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def directory_hash(files: list[dict[str, Any]]) -> str:
    digest = hashlib.sha256()
    for item in sorted(files, key=lambda value: value["relativePath"]):
        digest.update(item["relativePath"].encode())
        digest.update(b"\0")
        digest.update(item["sha256"].encode())
        digest.update(b"\n")
    return "sha256:" + digest.hexdigest()


def safe_extract_zip(archive: Path, destination: Path) -> None:
    if destination.exists() and any(destination.iterdir()):
        raise RegistryError("ZIP 解压目标非空")
    if destination.exists():
        destination.rmdir()
    intake = source_intake_api()
    try:
        intake.safe_extract_package(archive, destination)
    except intake.SourceIntakeError as error:
        raise RegistryError(str(error)) from error


def inventory_command(args: argparse.Namespace) -> None:
    source, work = Path(args.input).resolve(), Path(args.work_dir).resolve()
    enforce_local_workspace_preflight(args, work, source_path=source)
    if source.is_file() and source.suffix.lower() == ".zip":
        root = work / "source"
        safe_extract_zip(source, root)
        package_sha, container = file_sha256(source), "ARCHIVE"
    elif source.is_dir():
        if inside(source, work) or inside(work, source):
            raise RegistryError("目录输入与 work-dir 不得重叠或互为父子目录")
        root, container, package_sha = source, "DIRECTORY", ""
    else:
        raise RegistryError("输入必须是目录或 ZIP")
    files = []
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        mime = sniff_mime(path)
        record: dict[str, Any] = {
            "relativePath": path.relative_to(root).as_posix(),
            "absolutePath": str(path),
            "sha256": file_sha256(path),
            "sizeBytes": path.stat().st_size,
            "mimeType": mime,
        }
        if mime == "application/pdf":
            try:
                record["pageCount"] = pdf_info(path)[1]
            except RegistryError:
                # a %PDF- file the reader cannot parse is kept as a flagged member: it can only be
                # used through normalize-office (verified external rendering); compose refuses it
                # otherwise. Zero-page or non-PDF files still stop the inventory.
                if not office_normalized.is_unparseable_pdf(path.read_bytes()):
                    raise
                record["unparseablePdf"] = True
        files.append(record)
    if container == "DIRECTORY":
        package_sha = directory_hash(files)
    write_json(
        work / "inventory.json",
        {
            "inventoryVersion": 3,
            "generatedAt": utc_now(),
            "sourceInput": str(source),
            "sourceRoot": str(root),
            "containerKind": container,
            "packageSha256": package_sha,
            "files": files,
        },
    )
    update_local_case_waterline(
        args,
        work,
        state="PENDING_ORGANIZATION",
        local_status="INVENTORIED",
    )


def pdf_parts(item: dict[str, Any]) -> list[dict[str, Any]]:
    """Explicit ordered source ranges; never mix legacy and multipart syntax."""
    if "parts" in item:
        if any(key in item for key in ("sourceRelativePath", "pageStart", "pageEnd")):
            raise RegistryError("parts 不得与单段来源混用")
        parts = item["parts"]
        if not isinstance(parts, list) or not parts:
            raise RegistryError("parts 必须是非空数组")
    else:
        parts = [item]
    result = []
    for part in parts:
        if not isinstance(part, dict):
            raise RegistryError("PDF 来源分段必须是对象")
        start, end = part.get("pageStart"), part.get("pageEnd")
        if type(start) is not int or type(end) is not int or not 1 <= start <= end:
            raise RegistryError("页码范围不合法")
        if not isinstance(part.get("sourceRelativePath"), str):
            raise RegistryError("PDF 来源相对路径不合法")
        result.append(
            {
                "sourceRelativePath": safe_relative(part.get("sourceRelativePath")),
                "pageStart": start,
                "pageEnd": end,
            }
        )
    return result


def local_layout(args: argparse.Namespace, work: Path) -> tuple[Any, str] | None:
    resolved = resolve_local_case_workspace(args, work)
    return (resolved[1], resolved[2]) if resolved else None


def supplement_entries(args: argparse.Namespace, work: Path) -> list[dict[str, Any]]:
    """Verified real external supplements (own source kind, never ZIP members)."""
    located = local_layout(args, work)
    if located is None:
        return []
    layout, project = located
    module = importlib.import_module(f"{__package__}.supplements" if __package__ else "supplements")
    try:
        return module.entries(layout, project)
    except workspace_api().WorkspaceStateError as error:
        raise RegistryError(str(error)) from error


def image_source_bytes(work: Path, entries: dict[str, dict[str, Any]]) -> Any:
    def read(item: dict[str, Any]) -> bytes:
        entry = entries.get(item["sourceRelativePath"])
        if entry is None or entry.get("sha256") != item.get("sourceSha256"):
            raise OSError("source image not in verified material")
        return Path(entry["absolutePath"]).read_bytes()

    return read


SPLIT_INTENT = "split-incremental-intent.json"


def load_incremental_baseline(work: Path) -> tuple[dict[str, Any], dict[Path, dict[str, Any]]]:
    """增量拆分基线：旧索引必须存在且无未收尾的增量意图，旧条目保持原样。"""
    if (work / SPLIT_INTENT).exists():
        raise RegistryError(
            f"存在未收尾的增量拆分记录 {SPLIT_INTENT}，必须先核对目标实际摘要，不得盲重跑"
        )
    path = work / "split-index.json"
    if not path.is_file():
        raise RegistryError("增量拆分需要已存在的 split-index.json；首次拆分不带 --incremental")
    old = read_json(path)
    items = old.get("items")
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise RegistryError("旧 split-index.items 必须是对象数组")
    by_target: dict[Path, dict[str, Any]] = {}
    for item in items:
        relative = item.get("relativePath")
        if not isinstance(relative, str):
            raise RegistryError("旧 split-index 条目缺少 relativePath")
        target = (work / safe_relative(relative)).resolve()
        if target in by_target:
            raise RegistryError(f"旧 split-index 含重复目标：{relative}")
        by_target[target] = item
    return old, by_target


def check_incremental_reuse(
    item: dict[str, Any], parts: list[dict[str, Any]], target: Path, old: dict[str, Any]
) -> None:
    """同一目标已在旧索引：来源分段与计划元数据必须一致，输出字节必须仍等于旧摘要。"""
    if pdf_parts(old) != parts:
        raise RegistryError(f"旧条目来源分段与本次计划冲突，拒绝改写：{old.get('relativePath')}")
    for key, value in item.items():
        if key in {"relativePath", "parts", "sourceRelativePath", "pageStart", "pageEnd"}:
            continue
        if old.get(key) != value:
            raise RegistryError(
                f"旧条目元数据与本次计划冲突（{key}），拒绝改写：{old.get('relativePath')}"
            )
    if not target.is_file():
        raise RegistryError(f"旧条目输出已缺失，需人工对账：{old.get('relativePath')}")
    sha, pages = pdf_info(target)
    if sha != old.get("sha256") or pages != old.get("pageCount"):
        raise RegistryError(f"旧条目输出字节已变化，拒绝复用：{old.get('relativePath')}")


def commit_incremental_split(
    args: argparse.Namespace,
    work: Path,
    plan: dict[str, Any],
    by_rel: dict[str, dict[str, Any]],
    planned: list[tuple[dict[str, Any], Path, list[dict[str, Any]]]],
    old_index: dict[str, Any],
    reused: list[str],
) -> None:
    """新输出先在批次临时目录完成并核验，再逐个独占写入并追加索引；失败保留意图记录。"""
    if not planned:
        return  # 全部复用：不改索引、不动水位
    intent_path = work / SPLIT_INTENT
    token = f"{int(time.time() * 1000)}"
    stage = work / f".split-incremental-{token}"
    old_sha = file_sha256(work / "split-index.json")
    intent = {
        "phase": "STAGING",
        "startedAt": utc_now(),
        "oldIndexSha256": old_sha,
        "stageDir": stage.name,
        "newTargets": [target.relative_to(work).as_posix() for _, target, _ in planned],
        "reused": reused,
    }
    try:
        with intent_path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(intent, ensure_ascii=False, indent=2) + "\n")
    except FileExistsError as error:
        raise RegistryError(f"另一增量拆分仍在进行或未收尾：{SPLIT_INTENT}") from error
    stage.mkdir()
    staged = []
    for index, (item, target, parts) in enumerate(planned):
        writer = PdfWriter()
        for part in parts:
            reader = PdfReader(str(by_rel[part["sourceRelativePath"]]["absolutePath"]))
            for page in reader.pages[part["pageStart"] - 1 : part["pageEnd"]]:
                writer.add_page(page)
        temporary = stage / f"{index:03d}.pdf"
        with temporary.open("xb") as stream:
            writer.write(stream)
        sha, pages = pdf_info(temporary)
        staged.append((item, target, parts, temporary, sha, pages))
    new_items = [
        {
            **item,
            "sourceKinds": sorted(
                {by_rel[p["sourceRelativePath"]].get("sourceKind", "ZIP_MEMBER") for p in parts}
            ),
            "relativePath": target.relative_to(work).as_posix(),
            "absolutePath": str(target),
            "sha256": sha,
            "mimeType": "application/pdf",
            "pageCount": pages,
        }
        for item, target, parts, _, sha, pages in staged
    ]
    merged = {
        **old_index,
        "splitIndexVersion": max(
            old_index.get("splitIndexVersion") or 0,
            5 if any("parts" in item for item in plan["items"]) else 4,
        ),
        "lastIncrementalAt": utc_now(),
        "items": [*old_index["items"], *new_items],
    }
    intent["phase"] = "COMMITTING"
    intent["expectedNewSha256"] = {entry["relativePath"]: entry["sha256"] for entry in new_items}
    write_json(intent_path, intent)
    for _, target, _, temporary, sha, _ in staged:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:  # 目标被并发占用时在此失败，意图记录保留
            stream.write(temporary.read_bytes())
        if pdf_info(target)[0] != sha:
            raise RegistryError(f"新输出写入后摘要不符：{target}")
    write_json(work / "split-index.json", merged)
    written = read_json(work / "split-index.json")["items"][-len(new_items) :]
    if [item["sha256"] for item in written] != [entry["sha256"] for entry in new_items]:
        raise RegistryError("split-index 回读与预期不符，保留增量意图记录")
    shutil.rmtree(stage)
    intent_path.unlink()
    update_local_case_waterline(args, work, state="ORGANIZING", local_status="ORGANIZING")


def split_command(args: argparse.Namespace) -> None:
    work, plan = Path(args.work_dir).resolve(), read_json(Path(args.plan).resolve())
    enforce_local_workspace_preflight(args, work)
    inventory = project_local_path_fields(read_json(work / "inventory.json"), work, args)
    by_rel = {
        item["relativePath"]: item for item in inventory.get("files", []) if isinstance(item, dict)
    }
    for entry in supplement_entries(args, work):
        if entry["relativePath"] in by_rel:
            raise RegistryError(f"补采文件名与 ZIP 成员冲突：{entry['relativePath']}")
        by_rel[entry["relativePath"]] = entry
    planned: list[tuple[dict[str, Any], Path, list[dict[str, Any]]]] = []
    seen: set[Path] = set()
    normalized = (work / "normalized").resolve()
    if not isinstance(plan.get("items"), list):
        raise RegistryError("split-plan.items 必须是数组")
    incremental = bool(getattr(args, "incremental", False))
    old_index: dict[str, Any] = {}
    old_by_target: dict[Path, dict[str, Any]] = {}
    reused: list[str] = []
    if incremental:
        old_index, old_by_target = load_incremental_baseline(work)
    for index, item in enumerate(plan["items"], 1):
        if not isinstance(item, dict):
            raise RegistryError("split-plan 每项必须是对象")
        parts = pdf_parts(item)
        source_paths = []
        for part in parts:
            source = by_rel.get(part["sourceRelativePath"])
            if not source or source.get("mimeType") != "application/pdf":
                raise RegistryError("拆分来源必须是 inventory 中的 PDF")
            source_path = Path(source["absolutePath"]).resolve()
            if source.get("sourceKind") != "EXTERNAL_SUPPLEMENT" and not inside(
                source_path, Path(inventory["sourceRoot"]).resolve()
            ):
                raise RegistryError("PDF 拆分来源路径越界")
            sha, pages = pdf_info(source_path)
            if sha != source.get("sha256"):
                raise RegistryError("PDF 拆分来源哈希已变化")
            if part["pageEnd"] > pages:
                raise RegistryError("页码超出来源 PDF")
            source_paths.append(source_path)
        relative = safe_relative(str(item.get("relativePath") or f"normalized/{index:03d}.pdf"))
        target = (work / relative).resolve()
        if (
            not relative.startswith("normalized/")
            or target.suffix.lower() != ".pdf"
            or not inside(target, normalized)
        ):
            raise RegistryError("拆分输出只能位于 normalized/ 且必须为 PDF")
        if incremental and target in old_by_target and target not in seen:
            check_incremental_reuse(item, parts, target, old_by_target[target])
            reused.append(relative)
            seen.add(target)
            continue
        if (
            target in seen
            or target.exists()
            or target in source_paths
            or any(inside(source_path, normalized) for source_path in source_paths)
        ):
            raise RegistryError("拆分目标重复、已存在或与源重叠")
        seen.add(target)
        planned.append((item, target, parts))
    if incremental:
        commit_incremental_split(args, work, plan, by_rel, planned, old_index, reused)
        return
    result = []
    for item, target, parts in planned:
        writer = PdfWriter()
        for part in parts:
            reader = PdfReader(str(by_rel[part["sourceRelativePath"]]["absolutePath"]))
            for page in reader.pages[part["pageStart"] - 1 : part["pageEnd"]]:
                writer.add_page(page)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            writer.write(stream)
        sha, pages = pdf_info(target)
        result.append(
            {
                **item,
                "sourceKinds": sorted(
                    {by_rel[p["sourceRelativePath"]].get("sourceKind", "ZIP_MEMBER") for p in parts}
                ),
                "relativePath": target.relative_to(work).as_posix(),
                "absolutePath": str(target),
                "sha256": sha,
                "mimeType": "application/pdf",
                "pageCount": pages,
            }
        )
    write_json(
        work / "split-index.json",
        {
            "splitIndexVersion": 5 if any("parts" in item for item in plan["items"]) else 4,
            "generatedAt": utc_now(),
            "items": result,
        },
    )
    update_local_case_waterline(
        args,
        work,
        state="ORGANIZING",
        local_status="ORGANIZING",
    )


def normalize_images_command(args: argparse.Namespace) -> None:
    """Faithfully convert selected PNG/JPEG originals to single-page PDFs with a source mapping."""
    work = Path(args.work_dir).resolve()
    enforce_local_workspace_preflight(args, work)
    inventory = project_local_path_fields(read_json(work / "inventory.json"), work, args)
    sources = {
        item["relativePath"]: item for item in inventory.get("files", []) if isinstance(item, dict)
    }
    for entry in supplement_entries(args, work):
        sources.setdefault(entry["relativePath"], entry)
    try:
        index = normalized_sources.load(work)
    except (ValueError, KeyError, OSError) as error:
        raise RegistryError(f"image-normalization.json 无法读取：{error}") from error
    if not args.relative_path:
        raise RegistryError("必须用 --relative-path 明确选择要转换的图片，不批量猜测")
    produced = []
    for requested in args.relative_path:
        relative = safe_relative(requested)
        entry = sources.get(relative)
        if not entry or entry.get("mimeType") not in {"image/png", "image/jpeg"}:
            raise RegistryError(f"只能转换 inventory 或补采材料中的 PNG/JPEG：{relative}")
        path = Path(entry["absolutePath"]).resolve()
        if entry.get("sourceKind") != "EXTERNAL_SUPPLEMENT" and not inside(
            path, Path(inventory["sourceRoot"]).resolve()
        ):
            raise RegistryError("图片来源路径越界")
        data = path.read_bytes()
        if image_pdf.sha256(data) != entry.get("sha256"):
            raise RegistryError(f"源图片哈希已变化：{relative}")
        try:
            pdf, mapping = image_pdf.build_pdf(data)
        except image_pdf.ImageNormalizationError as error:
            raise RegistryError(f"{relative} 无法忠实转换：{error}") from error
        stem = re.sub(r"[^\w.\-]+", "_", PurePosixPath(relative).stem, flags=re.UNICODE)[:60]
        output = f"normalized/image_{mapping['sourceSha256'][7:19]}_{stem}.pdf"
        target = (work / output).resolve()
        if not inside(target, (work / "normalized").resolve()):
            raise RegistryError("图片规范化输出越界")
        if target.exists():
            problems = image_pdf.verify_pdf(target.read_bytes(), data, mapping)
            if problems:
                raise RegistryError(f"规范化目标已存在且与源图片不符，拒绝覆盖：{output}")
            status = "REUSED"
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(pdf)
            status = "CREATED"
        sha, pages = pdf_info(target)
        item = {
            **mapping,
            "sourceRelativePath": relative,
            "sourceKind": entry.get("sourceKind", "ZIP_MEMBER"),
            "outputRelativePath": output,
            "outputSha256": sha,
            "outputPageCount": pages,
            "normalizedAt": utc_now(),
        }
        previous = index.get(output)
        if previous and previous.get("outputSha256") == sha:
            item["normalizedAt"] = previous.get("normalizedAt", item["normalizedAt"])
        index[output] = item
        produced.append({"status": status, "source": relative, "output": output, "sha256": sha})
    normalized_sources.save(work, index, utc_now())
    update_local_case_waterline(args, work, state="ORGANIZING", local_status="ORGANIZING")
    print(json.dumps({"status": "NORMALIZED", "items": produced}, ensure_ascii=False))


def normalize_office_command(args: argparse.Namespace) -> None:
    """Bind one operator-rendered PDF to its Word (.docx/.doc) original with a verifiable record."""
    work = Path(args.work_dir).resolve()
    enforce_local_workspace_preflight(args, work)
    inventory = project_local_path_fields(read_json(work / "inventory.json"), work, args)
    sources = {
        item["relativePath"]: item for item in inventory.get("files", []) if isinstance(item, dict)
    }
    try:
        index = office_normalized.load(work)
    except (ValueError, KeyError, OSError) as error:
        raise RegistryError(f"office-normalization.json 无法读取：{error}") from error
    relative = safe_relative(args.relative_path)
    entry = sources.get(relative)
    if not entry:
        raise RegistryError(f"只能转换 inventory 中的 Word 或无法解析的 PDF 原件：{relative}")
    path = Path(entry["absolutePath"]).resolve()
    if not inside(path, Path(inventory["sourceRoot"]).resolve()):
        raise RegistryError("Word 原件路径越界")
    data = path.read_bytes()
    if office_normalized.sha256(data) != entry.get("sha256"):
        raise RegistryError(f"Word 原件哈希已变化：{relative}")
    converted = Path(args.converted_pdf).resolve()
    if inside(converted, work):
        raise RegistryError("转换结果必须是工作区之外的文件，由本命令复制入 normalized/")
    if not converted.is_file():
        raise RegistryError(f"转换结果不存在：{converted}")
    pdf = converted.read_bytes()
    try:
        mapping = office_normalized.build_mapping(
            data,
            relative,
            pdf,
            converter_name=args.converter_name,
            converter_version=args.converter_version,
            rendering_check=args.rendering_check,
        )
    except office_normalized.OfficeNormalizationError as error:
        raise RegistryError(f"{relative} 无法绑定：{error}") from error
    stem = re.sub(r"[^\w.\-]+", "_", PurePosixPath(relative).stem, flags=re.UNICODE)[:60]
    output = f"normalized/office_{mapping['sourceSha256'][7:19]}_{stem}.pdf"
    target = (work / output).resolve()
    if not inside(target, (work / "normalized").resolve()):
        raise RegistryError("Word 规范化输出越界")
    if target.exists():
        if target.read_bytes() != pdf:
            raise RegistryError(f"规范化目标已存在且与本次转换结果不符，拒绝覆盖：{output}")
        status = "REUSED"
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(pdf)
        status = "CREATED"
    sha, pages = pdf_info(target)
    item = {
        **mapping,
        "sourceRelativePath": relative,
        "sourceKind": entry.get("sourceKind", "ZIP_MEMBER"),
        "outputRelativePath": output,
        "normalizedAt": utc_now(),
    }
    previous = index.get(output)
    if previous and previous.get("outputSha256") == sha:
        item["normalizedAt"] = previous.get("normalizedAt", item["normalizedAt"])
    index[output] = item
    office_normalized.save(work, index, utc_now())
    update_local_case_waterline(args, work, state="ORGANIZING", local_status="ORGANIZING")
    print(
        json.dumps(
            {
                "status": "NORMALIZED",
                "items": [
                    {
                        "status": status,
                        "source": relative,
                        "output": output,
                        "sha256": sha,
                        "pageCount": pages,
                    }
                ],
            },
            ensure_ascii=False,
        )
    )


def ocr_command(args: argparse.Namespace) -> None:
    work, inventory = (
        Path(args.work_dir).resolve(),
        read_json(Path(args.work_dir).resolve() / "inventory.json"),
    )
    enforce_local_workspace_preflight(args, work)
    allowed_roots = None
    path_transform = None
    project_no = None
    if getattr(args, "workspace_required", False):
        resolved = resolve_local_case_workspace(args, work)
        assert resolved is not None
        _workspace, layout, project = resolved
        project_no = project
        allowed_roots = [work / "source", layout.pending_case_dir(project)]
        path_transform = layout.project_recorded_paths
        inventory = path_transform(inventory)
    if getattr(args, "adopt_existing", None):
        # Explicit reuse of finished results: verifies recorded digests, never starts an
        # engine and never sends a request.
        try:
            result = adopt_existing_results(
                work=work,
                inventory=inventory,
                output=Path(args.output_dir),
                receipts=read_json(Path(args.adopt_existing)),
                allowed_roots=allowed_roots,
                project=project_no,
                path_transform=path_transform,
            )
        except OcrError as error:
            raise RegistryError(str(error)) from error
        update_local_case_waterline(args, work, state="ORGANIZING", local_status="ORGANIZING")
        print(json.dumps(result, ensure_ascii=False))
        return
    try:
        result = run_ocr(
            work=work,
            inventory=inventory,
            output=Path(args.output_dir),
            selected=args.relative_path or [],
            wrapper=MINERU_SCRIPT,
            powershell=SYSTEM_POWERSHELL,
            timeout=args.timeout,
            batch=getattr(args, "batch", False),
            allowed_roots=allowed_roots,
            path_transform=path_transform,
        )
    except OcrError as error:
        raise RegistryError(str(error)) from error
    if (
        result.get("status") != "COMPLETED"
        or result.get("engineInvocations")
        or result.get("adoptedFiles")
        or result.get("cachedFiles") != result.get("selectedFiles")
    ):
        # A run answered entirely from valid cached results changes nothing about the case, so it
        # must not push an already verified or ready case back to ORGANIZING.
        update_local_case_waterline(
            args,
            work,
            state="ORGANIZING",
            local_status="ORGANIZING",
        )
    print(json.dumps(result, ensure_ascii=False))


def only_keys(value: Any, allowed: set[str], path: str, errors: list[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        errors.append(f"{path} 必须是对象")
        return {}
    errors.extend(f"{path} 不允许未知字段 {key}" for key in value if key not in allowed)
    return value


def date_only(value: Any) -> bool:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return False
    try:
        return datetime.fromisoformat(value).date().isoformat() == value
    except ValueError:
        return False


def text(value: Any) -> bool:
    return isinstance(value, str)


def ref(value: Any) -> bool:
    return isinstance(value, str) and bool(CLIENT_REF.fullmatch(value))


def validate_manifest(
    manifest: dict[str, Any], upload_map: dict[str, Any] | None = None
) -> list[str]:
    errors: list[str] = []
    try:
        schema = read_json(SCHEMA_PATH)
        validator = Draft202012Validator(schema, format_checker=FormatChecker())
        for error in sorted(validator.iter_errors(manifest), key=lambda item: list(item.path)):
            location = ".".join(str(part) for part in error.absolute_path) or "manifest"
            errors.append(f"Schema {location}：{error.message}")
    except RegistryError as error:
        errors.append(f"无法读取生产 Schema：{error}")
    root = only_keys(
        manifest,
        {
            "schemaVersion",
            "packageSha256",
            "createdAt",
            "extractor",
            "case",
            "initialInspection",
            "recheckInspection",
            "laterRecheckInspections",
            "files",
            "documentSlots",
            "otherAttachments",
        },
        "manifest",
        errors,
    )
    if root.get("schemaVersion") != "CaseImportManifestV2":
        errors.append("schemaVersion 必须为 CaseImportManifestV2")
    if not isinstance(root.get("packageSha256"), str) or not SHA256.fullmatch(
        root["packageSha256"]
    ):
        errors.append("packageSha256 不合法")
    try:
        datetime.fromisoformat(str(root.get("createdAt")).replace("Z", "+00:00"))
    except ValueError:
        errors.append("createdAt 必须为 ISO 时间")
    if "extractor" in root:
        extractor = only_keys(root["extractor"], {"name", "version"}, "extractor", errors)
        if (
            not text(extractor.get("name"))
            or not extractor["name"].strip()
            or not text(extractor.get("version"))
            or not extractor["version"].strip()
        ):
            errors.append("extractor.name/version 必须为非空文本")
    case = only_keys(
        root.get("case"),
        {
            "projectNo",
            "brigadeCode",
            "unitName",
            "unitAddress",
            "inspectionForm",
            "handler",
            "inspector",
            "legalRepresentative",
            "documentRecipient",
            "criminalCaseOverride",
            "notificationTarget",
            "brigadeName",
        },
        "case",
        errors,
    )
    if not isinstance(case.get("projectNo"), str) or not PROJECT_NO.fullmatch(case["projectNo"]):
        errors.append("case.projectNo 不合法")
    if case.get("brigadeCode") not in LOCAL_BRIGADES:
        errors.append("case.brigadeCode 不合法")
    elif case["brigadeCode"] in LOCAL_ONLY_BRIGADES:
        if case.get("brigadeName") != LOCAL_ONLY_BRIGADES[case["brigadeCode"]]:
            errors.append("本地大队案卷必须填写与来源一致的 brigadeName")
    elif "brigadeName" in case:
        errors.append("八个云端大队不得填写 brigadeName")
    if not text(case.get("unitName")) or not case["unitName"].strip():
        errors.append("case.unitName 不能为空")
    for key in ("unitAddress", "handler", "inspector", "legalRepresentative", "documentRecipient"):
        if key in case and not text(case[key]):
            errors.append(f"case.{key} 必须为文本")
    if "inspectionForm" in case and case["inspectionForm"] not in FORMS:
        errors.append("case.inspectionForm 不合法")
    if "notificationTarget" in case and case["notificationTarget"] not in {
        "PRODUCTION",
        "SALES",
        "BOTH",
        "UNKNOWN",
    }:
        errors.append("case.notificationTarget 不合法")
    if "criminalCaseOverride" in case and not isinstance(case["criminalCaseOverride"], bool):
        errors.append("case.criminalCaseOverride 必须为布尔值")
    inspections: dict[str, str] = {}
    products: dict[str, tuple[str, dict[str, Any]]] = {}

    def inspect(value: Any, stage: str, label: str) -> None:
        item = only_keys(
            value,
            {"clientRef", "stage", "inspectionDate", "products"}
            | ({"round"} if label.startswith("laterRecheckInspections") else set()),
            label,
            errors,
        )
        item_ref = item.get("clientRef")
        if not ref(item_ref) or item_ref in inspections:
            errors.append(f"{label}.clientRef 重复或不合法")
        else:
            inspections[item_ref] = stage
        if item.get("stage") != stage:
            errors.append(f"{label}.stage 不匹配")
        if "inspectionDate" in item and not date_only(item["inspectionDate"]):
            errors.append(f"{label}.inspectionDate 不合法")
        if not isinstance(item.get("products"), list):
            errors.append(f"{label}.products 必须是数组")
            return
        for index, value in enumerate(item["products"]):
            product = only_keys(
                value,
                {
                    "clientRef",
                    "name",
                    "modelSpec",
                    "nominalProducer",
                    "location",
                    "method",
                    "result",
                    "onlineSale",
                    "maintenance",
                    "repairSiteId",
                    "marketAccessMode",
                    "marketAccessRaw",
                    "certificateNumberRaw",
                    "qualityCheckRaw",
                    "qualityCheckPerformed",
                    "problemDescription",
                    "reinspectionApplied",
                    "reinspectionResult",
                    "initialProductRef",
                },
                f"{label}.products[{index}]",
                errors,
            )
            product_ref = product.get("clientRef")
            if not ref(product_ref) or product_ref in products:
                errors.append("产品 clientRef 重复或不合法")
            else:
                products[product_ref] = (stage, product)
            field_limits = {
                "name": 300,
                "modelSpec": 300,
                "nominalProducer": 300,
                "location": 300,
                "problemDescription": 2000,
                "marketAccessRaw": 5000,
                "certificateNumberRaw": 300,
                "qualityCheckRaw": 5000,
            }
            for key, limit in field_limits.items():
                if key not in product:
                    continue
                value = product[key]
                if not isinstance(value, str) or value != value.strip() or not value:
                    errors.append(f"产品 {key} 必须是已 trim 且非空的文本")
                elif len(value) > limit:
                    errors.append(f"产品 {key} 长度不得超过 {limit} 个字符")
            if not isinstance(product.get("name"), str) or not product["name"].strip():
                errors.append("产品名称不能为空")
            if "initialProductRef" in product:
                if stage != "RECHECK":
                    errors.append("initialProductRef 只适用于 RECHECK 产品")
                elif not ref(product["initialProductRef"]):
                    errors.append("initialProductRef 不合法")
            if "method" in product and product["method"] not in METHODS:
                errors.append("产品 method 不合法")
            if "result" in product and product["result"] not in RESULTS:
                errors.append("产品 result 不合法")
            if "result" in product and "method" not in product:
                errors.append("产品 result 必须同时声明 method")
            if product.get("qualityCheckPerformed") == "NO" and "result" in product:
                # 检查方式(现场判定/抽样送检)是产品如何被判定，与“是否开展产品质量现场检查”是两件事：
                # 未开展质量检查时仍可有来源确证的检查方式，但不得声明质量检查结果。
                errors.append("未开展质量检查时不得声明质量检查 result")
            for key in ("onlineSale", "maintenance", "reinspectionApplied", "qualityCheckPerformed"):
                if key in product and product[key] not in TRI:
                    errors.append(f"产品 {key} 不合法")
            if "marketAccessMode" in product and product["marketAccessMode"] not in ACCESS:
                errors.append("产品 marketAccessMode 不合法")
            if "repairSiteId" in product:
                repair_site_id = product["repairSiteId"]
                if repair_site_id is not None and (
                    not isinstance(repair_site_id, str)
                    or not UUID.fullmatch(repair_site_id)
                    or repair_site_id != repair_site_id.lower()
                ):
                    errors.append("产品 repairSiteId 必须为规范小写 UUID 或 null")
                if repair_site_id is not None and product.get("maintenance") != "YES":
                    errors.append("填写 repairSiteId 时 maintenance 必须为 YES")
            if (
                product.get("result") == "UNQUALIFIED"
                and not str(product.get("problemDescription", "")).strip()
            ):
                errors.append("不合格产品必须填写问题描述")
            if product.get("method") == "ONSITE" and product.get("result") == "PENDING":
                errors.append("现场判定不能为 PENDING")
            if (
                any(key in product for key in ("reinspectionApplied", "reinspectionResult"))
                and product.get("method") != "SAMPLING"
            ):
                errors.append("复检字段只适用于抽样送检")
            if "reinspectionResult" in product and (
                product["reinspectionResult"] not in RESULTS
                or product.get("reinspectionApplied") != "YES"
            ):
                errors.append("reinspectionResult 不合法或未申请复检")

    inspect(root.get("initialInspection"), "INITIAL_CHECK", "initialInspection")
    if "recheckInspection" in root:
        inspect(root["recheckInspection"], "RECHECK", "recheckInspection")
    errors.extend(recheck_rounds.check(root))
    for index, later in enumerate(root.get("laterRecheckInspections") or []):
        inspect(later, "RECHECK", f"laterRecheckInspections[{index}]")
    for product_ref, (product_stage, product) in products.items():
        target = product.get("initialProductRef")
        if target is None:
            continue
        if target == product_ref or target not in products or products[target][0] != "INITIAL_CHECK":
            errors.append(f"产品 {product_ref} 的 initialProductRef 必须指向本案 INITIAL_CHECK 产品")
    refs: set[str] = set()
    paths: set[str] = set()
    files = root.get("files") if isinstance(root.get("files"), list) else []
    if not isinstance(root.get("files"), list):
        errors.append("files 必须是数组")
    for item in files:
        file = only_keys(
            item, {"clientRef", "relativePath", "sha256", "mimeType", "pageCount"}, "file", errors
        )
        file_ref, path = file.get("clientRef"), file.get("relativePath")
        if not ref(file_ref) or file_ref in refs:
            errors.append("文件 clientRef 重复或不合法")
        else:
            refs.add(file_ref)
        try:
            if text(path) and ("\\" in path or "//" in path):
                raise RegistryError("路径包含不允许的分隔符")
            path = safe_relative(path) if text(path) else ""
        except RegistryError:
            path = ""
        if not path or not path.lower().endswith(".pdf") or path in paths:
            errors.append("文件 relativePath 必须唯一安全 PDF")
        else:
            paths.add(path)
        if not isinstance(file.get("sha256"), str) or not SHA256.fullmatch(file["sha256"]):
            errors.append("文件 sha256 不合法")
        if file.get("mimeType") != "application/pdf":
            errors.append("文件 mimeType 必须为 application/pdf")
        if "pageCount" in file and (
            not isinstance(file["pageCount"], int) or file["pageCount"] < 1
        ):
            errors.append("文件 pageCount 不合法")
        if upload_map is not None and isinstance(file_ref, str):
            local = upload_map.get(file_ref)
            try:
                sha, pages = pdf_info(Path(local)) if text(local) else ("", 0)
            except RegistryError:
                sha, pages = "", 0
            if sha != file.get("sha256") or ("pageCount" in file and pages != file["pageCount"]):
                errors.append(f"{file_ref} 本地 PDF/哈希/页数不匹配")
    used: set[str] = set()
    identities: set[str] = set()
    slot_refs: set[str] = set()
    slots = root.get("documentSlots") if isinstance(root.get("documentSlots"), list) else []
    if not isinstance(root.get("documentSlots"), list):
        errors.append("documentSlots 必须是数组")
    for slot in slots:
        slot = only_keys(
            slot,
            {
                "clientRef",
                "slotCode",
                "inspectionRef",
                "productRef",
                "notificationTarget",
                "documentNo",
                "documentDate",
                "versions",
            },
            "documentSlot",
            errors,
        )
        code, slot_ref = slot.get("slotCode"), slot.get("clientRef")
        if not ref(slot_ref) or slot_ref in slot_refs:
            errors.append("槽位 clientRef 重复或不合法")
        else:
            slot_refs.add(slot_ref)
        if code not in SLOT_META or code == "OTHER_ATTACHMENT":
            errors.append("slotCode 不在固定文书槽位中")
            continue
        multiplicity, stage = SLOT_META[code]
        inspection_ref, product_ref, target = (
            slot.get("inspectionRef"),
            slot.get("productRef"),
            slot.get("notificationTarget"),
        )
        if multiplicity == "CASE" and any(
            value is not None for value in (inspection_ref, product_ref, target)
        ):
            errors.append("案卷级槽位不得指定 owner")
        if multiplicity == "INSPECTION" and (
            inspections.get(inspection_ref) != stage
            or product_ref is not None
            or target is not None
        ):
            errors.append("检查级槽位 owner 不匹配")
        if multiplicity == "PRODUCT" and (
            product_ref not in products
            or products[product_ref][0] != stage
            or inspection_ref is not None
            or target is not None
        ):
            errors.append("产品级槽位必须只填写同阶段 productRef")
        if multiplicity == "NOTIFICATION_TARGET":
            permitted = (
                {"PRODUCTION", "SALES"}
                if case.get("notificationTarget") == "BOTH"
                else {case.get("notificationTarget")}
            )
            if (
                target not in {"PRODUCTION", "SALES"}
                or target not in permitted
                or inspection_ref is not None
                or product_ref is not None
            ):
                errors.append("通报槽位 target/owner 不匹配")
        if "documentNo" in slot and not text(slot["documentNo"]):
            errors.append("documentNo 必须为文本")
        if "documentDate" in slot and not date_only(slot["documentDate"]):
            errors.append("documentDate 不合法")
        identity = f"{code}:{target or product_ref or inspection_ref or 'case'}"
        if identity in identities:
            errors.append("同一逻辑槽位重复")
        identities.add(identity)
        versions = slot.get("versions")
        if not isinstance(versions, list) or not 1 <= len(versions) <= 2:
            errors.append("槽位 versions 必须有 1 至 2 项")
            continue
        kinds: set[str] = set()
        for version in versions:
            version = only_keys(version, {"kind", "fileRef"}, "version", errors)
            kind, file_ref = version.get("kind"), version.get("fileRef")
            if kind not in VERSIONS or kind in kinds:
                errors.append("文件版本重复或不合法")
            kinds.add(kind)
            if file_ref not in refs:
                errors.append("版本引用未知文件")
            elif file_ref in used:
                errors.append("同一 fileRef 不得复用")
            else:
                used.add(file_ref)
        if code in PHOTO_SLOTS and kinds != {"SCANNED"}:
            errors.append("现场照片仅允许一个 SCANNED 版本")
    attachments = (
        root.get("otherAttachments", [])
        if isinstance(root.get("otherAttachments", []), list)
        else []
    )
    if not isinstance(root.get("otherAttachments", []), list):
        errors.append("otherAttachments 必须是数组")
    attachment_refs: set[str] = set()
    attachment_titles: set[str] = set()
    missing_attachment_titles = 0
    for attachment in attachments:
        attachment = only_keys(
            attachment, {"clientRef", "slotCode", "title", "fileRef"}, "otherAttachment", errors
        )
        file_ref = attachment.get("fileRef")
        attachment_ref = attachment.get("clientRef")
        if (
            not ref(attachment_ref)
            or attachment_ref in attachment_refs
            or attachment.get("slotCode") != "OTHER_ATTACHMENT"
        ):
            errors.append("其他附件不合法")
        else:
            attachment_refs.add(attachment_ref)
        title = attachment.get("title")
        normalized_title = title.strip() if isinstance(title, str) else None
        if "title" in attachment and (
            not isinstance(title, str) or title != normalized_title or not 1 <= len(title) <= 300
        ):
            errors.append("其他附件 title 必须是已 trim 且长度为 1 至 300 的文本")
        if not normalized_title:
            missing_attachment_titles += 1
        elif normalized_title in attachment_titles:
            errors.append("其他附件 title 不能重复，避免核验歧义")
        else:
            attachment_titles.add(normalized_title)
        if file_ref not in refs:
            errors.append("其他附件引用未知文件")
        elif file_ref in used:
            errors.append("同一 fileRef 不得复用")
        else:
            used.add(file_ref)
    if missing_attachment_titles > 1:
        errors.append("多个无 title 的其他附件会导致核验歧义")
    errors.extend(f"文件 {item} 未被引用" for item in refs - used)
    return errors


def compose_command(args: argparse.Namespace) -> None:
    work, data, inventory = (
        Path(args.work_dir).resolve(),
        read_json(Path(args.case_data).resolve()),
        read_json(Path(args.work_dir).resolve() / "inventory.json"),
    )
    project_no = (
        data.get("case", {}).get("projectNo") if isinstance(data.get("case"), dict) else None
    )
    enforce_local_workspace_preflight(args, work, project_no)
    inventory = project_local_path_fields(inventory, work, args)
    inventory_hash = inventory.get("packageSha256")
    if not isinstance(inventory_hash, str) or not SHA256.fullmatch(inventory_hash):
        raise RegistryError("inventory.packageSha256 不合法")
    if "packageSha256" in data and data["packageSha256"] != inventory_hash:
        raise RegistryError("case-data.packageSha256 必须与 inventory 精确一致")
    sources = {
        item["relativePath"]: item for item in inventory.get("files", []) if isinstance(item, dict)
    }
    split_path = work / "split-index.json"
    if split_path.exists():
        sources.update(
            {
                item["relativePath"]: item
                for item in project_local_path_fields(read_json(split_path), work, args).get(
                    "items", []
                )
                if isinstance(item, dict)
            }
        )
    for entry in supplement_entries(args, work):
        if entry["relativePath"] in sources:
            raise RegistryError(f"补采文件名与 ZIP 成员冲突：{entry['relativePath']}")
        sources[entry["relativePath"]] = entry
    try:
        image_items = normalized_sources.load(work)
    except (ValueError, KeyError, OSError) as error:
        raise RegistryError(f"image-normalization.json 无法读取：{error}") from error
    for relative, item in image_items.items():
        reasons = normalized_sources.verify_item(work, item, image_source_bytes(work, sources))
        if reasons:
            raise RegistryError("图片规范化校验失败：\n- " + "\n- ".join(reasons))
        sources[relative] = {
            "relativePath": relative,
            "absolutePath": str((work / relative).resolve()),
            "sha256": item["outputSha256"],
            "mimeType": "application/pdf",
            "pageCount": 1,
            "sourceKind": "IMAGE_NORMALIZED",
        }
    try:
        office_items = office_normalized.load(work)
    except (ValueError, KeyError, OSError) as error:
        raise RegistryError(f"office-normalization.json 无法读取：{error}") from error
    for relative, item in office_items.items():
        reasons = office_normalized.verify_item(work, item, image_source_bytes(work, sources))
        if reasons:
            raise RegistryError("Word 规范化校验失败：\n- " + "\n- ".join(reasons))
        sources[relative] = {
            "relativePath": relative,
            "absolutePath": str((work / relative).resolve()),
            "sha256": item["outputSha256"],
            "mimeType": "application/pdf",
            "pageCount": item["outputPageCount"],
            "sourceKind": "OFFICE_NORMALIZED",
        }
    bound_sources = {item["sourceRelativePath"] for item in office_items.values()}
    loose = sorted(
        relative
        for relative, entry in sources.items()
        if entry.get("unparseablePdf") and relative not in bound_sources
    )
    if loose:
        raise RegistryError(
            "来源 PDF 无法解析且未经 normalize-office 绑定规范 PDF，不能组装："
            + "、".join(loose)
        )
    manifest = {key: value for key, value in data.items() if key != "packageSha256"}
    manifest.update(
        {
            "schemaVersion": "CaseImportManifestV2",
            "packageSha256": inventory_hash,
            "createdAt": data.get("createdAt", utc_now()),
        }
    )
    upload: dict[str, str] = {}
    normalized_files = []
    source_refs: set[str] = set()
    if not isinstance(manifest.get("files"), list):
        raise RegistryError("case-data.files 必须是数组")
    for item in manifest["files"]:
        if (
            not isinstance(item, dict)
            or not text(item.get("sourceRelativePath"))
            or not text(item.get("relativePath"))
            or not ref(item.get("clientRef"))
        ):
            raise RegistryError(
                "每个 case-data.files 必须提供 clientRef/sourceRelativePath/relativePath"
            )
        source_rel, output_rel = (
            safe_relative(item["sourceRelativePath"]),
            safe_relative(item["relativePath"]),
        )
        if source_rel in source_refs:
            raise RegistryError(
                f"同一 sourceRelativePath 不得供多个 fileRef 复用：{source_rel}；"
                "请先生成独立规范 PDF"
            )
        source_refs.add(source_rel)
        source = sources.get(source_rel)
        if source and source.get("sourceKind") == "EXTERNAL_SUPPLEMENT":
            raise RegistryError(f"补采文件必须先经 split 生成规范化 PDF 后再引用：{source_rel}")
        if not source or source.get("mimeType") != "application/pdf":
            raise RegistryError(f"sourceRelativePath 必须指向 inventory/split 中 PDF：{source_rel}")
        sha, pages = pdf_info(Path(source["absolutePath"]))
        if sha != source.get("sha256") or pages != source.get("pageCount"):
            raise RegistryError(f"源 PDF 哈希或页数已变化：{source_rel}")
        normalized_files.append(
            {
                "clientRef": item["clientRef"],
                "relativePath": output_rel,
                "sha256": sha,
                "mimeType": "application/pdf",
                "pageCount": pages,
            }
        )
        upload[item["clientRef"]] = source["absolutePath"]
    manifest["files"] = normalized_files
    manifest.setdefault("documentSlots", [])
    manifest.setdefault("otherAttachments", [])
    errors = validate_manifest(manifest, upload)
    if errors:
        raise RegistryError("compose 校验失败：\n- " + "\n- ".join(errors))
    located = local_layout(args, work)
    if located is not None:
        brigade = importlib.import_module(
            f"{__package__}.local_brigade" if __package__ else "local_brigade"
        )
        try:
            brigade.check_case(located[0], manifest["case"]["projectNo"], manifest["case"])
        except workspace_api().WorkspaceStateError as error:
            raise RegistryError(str(error)) from error
    write_json(work / "manifest.json", manifest)
    write_json(work / "upload-map.json", {"files": upload})
    update_local_case_waterline(
        args,
        work,
        state="PENDING_LOCAL_VERIFY",
        local_status="READY_FOR_LOCAL_VERIFY",
        project_no=manifest["case"]["projectNo"],
    )


def load_inputs(
    manifest_path: str, map_path: str, args: argparse.Namespace | None = None
) -> tuple[Path, dict[str, Any], dict[str, Any]]:
    path, manifest, upload = (
        Path(manifest_path).resolve(),
        read_json(Path(manifest_path).resolve()),
        read_json(Path(map_path).resolve()).get("files"),
    )
    if not isinstance(upload, dict):
        raise RegistryError("upload-map.files 必须是对象")
    upload = project_upload_paths(upload, path, args)
    errors = validate_manifest(manifest, upload)
    if errors:
        raise RegistryError("本地校验失败：\n- " + "\n- ".join(errors))
    return path, manifest, upload


def resolve_local_case_workspace(
    args: argparse.Namespace,
    work_dir: Path,
    project_no: str | None = None,
) -> tuple[Any, Any, str] | None:
    workspace = workspace_api()
    work_root = getattr(args, "work_root", None)
    config_path = getattr(args, "workspace_config", None)
    if (
        work_root is None
        and config_path is None
        and not workspace.default_workspace_config_path().exists()
    ):
        return None
    try:
        _config, layout = workspace.resolve_workspace(
            work_root=work_root,
            config_path=config_path,
            create_layout=False,
        )
    except workspace.WorkspaceStateError as error:
        raise RegistryError(f"无法安全解析本地整理工作根：{error}") from error
    candidate = project_no or work_dir.name
    if not isinstance(candidate, str) or not PROJECT_NO.fullmatch(candidate):
        return None
    expected = layout.work_case_dir(candidate)
    if work_dir.resolve() != expected.resolve():
        return None
    return workspace, layout, candidate


def update_local_case_waterline(
    args: argparse.Namespace,
    work_dir: Path,
    *,
    state: str,
    local_status: str,
    project_no: str | None = None,
) -> None:
    resolved = resolve_local_case_workspace(args, work_dir, project_no)
    if resolved is None:
        return
    workspace, layout, project = resolved
    try:
        workspace.upsert_case(
            layout,
            project,
            state=state,
            local={"status": local_status},
            errorSummary=None,
        )
    except workspace.WorkspaceStateError as error:
        raise RegistryError(f"本地处理已完成，但案卷水位更新失败：{error}") from error


def enforce_local_workspace_preflight(
    args: argparse.Namespace,
    work_dir: Path,
    project_no: str | None = None,
    source_path: Path | None = None,
) -> None:
    """Require real CLI organization writes to stay in the configured case workspace."""

    if not getattr(args, "workspace_required", False):
        return
    resolved = resolve_local_case_workspace(args, work_dir, project_no)
    if resolved is None:
        raise RegistryError(
            "本地处理前必须先配置工作根，且 --work-dir 必须精确指向当前工作根的工作区/<项目编号>"
        )
    _workspace, layout, project = resolved
    if source_path is not None and not inside(source_path, layout.pending_case_dir(project)):
        raise RegistryError("inventory 原始输入必须位于当前工作根的原始案卷/待处理案卷/<项目编号>")


def validate_command(args: argparse.Namespace) -> None:
    _path, _manifest, _upload = (
        load_inputs(args.manifest, args.upload_map, args)
        if args.upload_map
        else (Path(args.manifest), read_json(Path(args.manifest)), {})
    )
    if not args.upload_map:
        errors = validate_manifest(_manifest)
        if errors:
            raise RegistryError("\n- ".join(errors))
    print(json.dumps({"status": "valid"}, ensure_ascii=False))


def workspace_api() -> Any:
    module_name = f"{__package__}.workspace_state" if __package__ else "workspace_state"
    return importlib.import_module(module_name)


def configured_layout_for_path(path: Path, args: argparse.Namespace | None = None) -> Any:
    workspace = workspace_api()
    options = workspace_kwargs(args) if args is not None else {}
    if (
        not options.get("work_root")
        and not options.get("config_path")
        and not workspace.default_workspace_config_path().exists()
    ):
        return None
    try:
        _config, layout = workspace.resolve_workspace(**options)
    except workspace.WorkspaceStateError as error:
        raise RegistryError(str(error)) from error
    return layout if inside(path.resolve(), layout.root) else None


def project_local_path_fields(
    value: Any, path: Path, args: argparse.Namespace | None = None
) -> Any:
    layout = configured_layout_for_path(path, args)
    return layout.project_recorded_paths(value) if layout else value


def project_upload_paths(
    upload: dict[str, Any], manifest_path: Path, args: argparse.Namespace | None = None
) -> dict[str, Any]:
    layout = configured_layout_for_path(manifest_path, args)
    if layout is None:
        return upload
    result = {}
    for key, value in upload.items():
        try:
            result[key] = (
                str(layout.resolve_recorded_path(value)) if isinstance(value, str) else value
            )
        except workspace_api().WorkspaceStateError:
            result[key] = value
    return result


def source_intake_api() -> Any:
    module_name = f"{__package__}.source_intake" if __package__ else "source_intake"
    return importlib.import_module(module_name)


def workspace_kwargs(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "work_root": getattr(args, "work_root", None),
        "config_path": getattr(args, "workspace_config", None),
    }


def workspace_configure_command(args: argparse.Namespace) -> None:
    workspace = workspace_api()
    try:
        config = workspace.configure_workspace(
            work_root=args.work_root,
            download_dir=getattr(args, "download_dir", None),
            config_path=getattr(args, "workspace_config", None),
        )
    except workspace.WorkspaceStateError as error:
        raise RegistryError(str(error)) from error
    print(
        json.dumps(
            {
                "status": "configured",
                "workRoot": str(config.work_root),
                "downloadDir": str(config.download_dir) if config.download_dir else None,
                "configPath": str(
                    Path(args.workspace_config).resolve()
                    if getattr(args, "workspace_config", None)
                    else workspace.default_workspace_config_path()
                ),
            },
            ensure_ascii=False,
        )
    )


def workspace_switch_mirror_command(args: argparse.Namespace) -> None:
    workspace = workspace_api()
    try:
        result = workspace.switch_mirror_access(
            work_root=args.work_root, config_path=getattr(args, "workspace_config", None)
        )
    except workspace.WorkspaceStateError as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def workspace_doctor_command(args: argparse.Namespace) -> None:
    workspace = workspace_api()
    try:
        result = workspace.doctor_workspace(**workspace_kwargs(args))
    except workspace.WorkspaceStateError as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def ledger_export_command(args: argparse.Namespace) -> None:
    workspace = workspace_api()
    try:
        _config, layout = workspace.resolve_workspace(
            **workspace_kwargs(args), create_layout=False, require_download_dir=False
        )
        output = workspace.export_waterline_xlsx(layout)
    except workspace.WorkspaceStateError as error:
        raise RegistryError(str(error)) from error
    print(json.dumps({"status": "exported", "path": str(output)}, ensure_ascii=False))


def ledger_status_command(args: argparse.Namespace) -> None:
    workspace = workspace_api()
    source_year = ledger_source_year(args)
    try:
        _config, layout = workspace.resolve_workspace(
            **workspace_kwargs(args), create_layout=False, require_download_dir=False
        )
        result = (
            workspace.workspace_progress(layout, batch_id=args.batch_id)
            if getattr(args, "scope", "batch") == "batch"
            else ledger_views.ledger_view(
                layout,
                view=getattr(args, "view", "all"),
                batch_id=args.batch_id,
                source_year=source_year,
            )
        )
    except workspace.WorkspaceStateError as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def ledger_lifecycle_command(args: argparse.Namespace) -> None:
    workspace = workspace_api()
    today = None
    if args.today:
        try:
            today = date.fromisoformat(args.today)
        except ValueError as error:
            raise RegistryError("--today 必须是 YYYY-MM-DD") from error
    try:
        _config, layout = workspace.resolve_workspace(
            **workspace_kwargs(args), create_layout=False, require_download_dir=False
        )
        from_date = None
        if args.from_date:
            try:
                from_date = date.fromisoformat(args.from_date)
            except ValueError as error:
                raise RegistryError("--from-date 必须是 YYYY-MM-DD") from error
        result = ledger_views.lifecycle_view(layout, from_date=from_date, today=today)
    except workspace.WorkspaceStateError as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def ledger_scope_reconcile_command(args: argparse.Namespace) -> None:
    workspace = workspace_api()
    try:
        _config, layout = workspace.resolve_workspace(
            **workspace_kwargs(args), create_layout=False, require_download_dir=False
        )
        result = initial_scope.reconcile_listing(layout, initial_scope.load_listing(args.listing))
    except (workspace.WorkspaceStateError, initial_scope.ScopeError) as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def ledger_scope_exclude_command(args: argparse.Namespace) -> None:
    workspace = workspace_api()
    try:
        _config, layout = workspace.resolve_workspace(
            **workspace_kwargs(args), create_layout=False, require_download_dir=False
        )
        result = initial_scope.exclude_out_of_scope(layout, args.plan, apply=args.apply)
    except (workspace.WorkspaceStateError, initial_scope.ScopeError) as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def ledger_scope_restore_command(args: argparse.Namespace) -> None:
    workspace = workspace_api()
    try:
        _config, layout = workspace.resolve_workspace(
            **workspace_kwargs(args), create_layout=False, require_download_dir=False
        )
        result = initial_scope.restore_excluded(layout, args.plan_id, args.project)
    except (workspace.WorkspaceStateError, initial_scope.ScopeError) as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def ledger_source_year(args: argparse.Namespace) -> int | None:
    scope = getattr(args, "scope", "all")
    year = getattr(args, "year", None)
    if year is not None and scope != "source-year":
        raise RegistryError("--year 仅用于 --scope source-year")
    if scope == "source-year":
        if getattr(args, "batch_id", None):
            raise RegistryError("来源年度查询不能同时限定批次")
        return year if year is not None else ledger_views.coverage_api.execution_year()
    return None


def ledger_index_history_command(args: argparse.Namespace) -> None:
    _config, layout = workspace_api().resolve_workspace(
        **workspace_kwargs(args), create_layout=False, require_download_dir=False
    )
    print(json.dumps(ledger_views.index_history(layout, apply=args.apply), ensure_ascii=False))


def ledger_report_command(args: argparse.Namespace) -> None:
    workspace = workspace_api()
    source_year = ledger_source_year(args)
    try:
        _config, layout = workspace.resolve_workspace(
            **workspace_kwargs(args), create_layout=False, require_download_dir=False
        )
        if getattr(args, "scope", "batch") == "batch":
            progress = workspace.workspace_progress(layout, batch_id=args.batch_id)
            markdown = render_report(progress)
            case_count = progress["waterline"]["caseCount"]
        else:
            progress = ledger_views.ledger_view(
                layout,
                view=getattr(args, "view", "all"),
                batch_id=args.batch_id,
                source_year=source_year,
            )
            markdown = ledger_views.render_ledger_report(
                progress, include_all=getattr(args, "all_cases", False)
            )
            case_count = progress["counts"]["cases"]
        if args.output:
            target = write_report(Path(args.output), layout, markdown)
            result = {
                "status": "exported",
                "reportPath": str(target),
                "caseCount": case_count,
            }
        else:
            result = {"status": "read_only", "markdown": markdown}
    except (workspace.WorkspaceStateError, ReportingError) as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def source_scan_plan_command(args: argparse.Namespace) -> None:
    workspace = workspace_api()
    try:
        layout = resolve_source_layout(args)
        result = ledger_views.scan_plan(
            layout,
            getattr(args, "batch_id", None),
            mode=args.mode,
            year=args.year,
            limit=args.limit,
            package_months=args.package_window_months,
            package_refresh_days=args.package_refresh_days,
        )
    except workspace.WorkspaceStateError as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def source_coverage_command(args: argparse.Namespace) -> None:
    try:
        result = ledger_views.coverage_api.annual_coverage(
            resolve_source_layout(args), args.year, details=args.details
        )
    except workspace_api().WorkspaceStateError as error:
        raise RegistryError(str(error)) from error
    if not args.details:
        result = ledger_views.coverage_api.summary(result)
    print(json.dumps(result, ensure_ascii=False))


def source_result_summary(result: dict[str, Any]) -> dict[str, Any]:
    keys = {
        "schemaVersion",
        "batchId",
        "status",
        "currentRound",
        "stableRounds",
        "listResult",
        "progress",
        "conflicts",
        "scope",
        "listContract",
        "updatesGlobalWaterline",
    }
    return {key: result[key] for key in keys if key in result}


def resolve_source_layout(args: argparse.Namespace) -> Any:
    workspace = workspace_api()
    try:
        _config, layout = workspace.resolve_workspace(**workspace_kwargs(args), create_layout=False)
        return layout
    except workspace.WorkspaceStateError as error:
        raise RegistryError(str(error)) from error


def run_source_action(args: argparse.Namespace, action: str, **kwargs: Any) -> None:
    source = source_intake_api()
    workspace = workspace_api()
    try:
        result = getattr(source, action)(resolve_source_layout(args), **kwargs)
    except (source.SourceIntakeError, workspace.WorkspaceStateError) as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(source_result_summary(result), ensure_ascii=False))


def source_begin_command(args: argparse.Namespace) -> None:
    if not getattr(args, "filter_json", None) and not getattr(args, "acceptance_sample", False):
        raise RegistryError(
            "正式采集必须提供实际查询筛选；先完成年度案卷基线，"
            "再按 source scan-plan 使用近三个月窗口，页面回读后保存"
        )
    source = source_intake_api()
    workspace = workspace_api()
    try:
        _, layout = workspace.resolve_workspace(**workspace_kwargs(args), create_layout=False)
        if getattr(args, "filter_json", None):
            requested_filters = source._json_input(Path(args.filter_json), "筛选条件")
            if requested_filters.get("selectionMode") == "RECENT_DOCUMENT_ACTIVITY":
                coverage = ledger_views.coverage_api.annual_coverage(layout)
                if not coverage["complete"]:
                    raise RegistryError(
                        "年度来源总水位尚未对齐，请先完成年度基线；既有批次仍可续跑"
                    )
        result = source.begin_capture(
            layout,
            filter_json=Path(args.filter_json) if getattr(args, "filter_json", None) else None,
            batch_id=getattr(args, "batch_id", None),
            origin=args.origin,
            scope="acceptance" if getattr(args, "acceptance_sample", False) else "all",
        )
        args.batch_id = result["batchId"]
    except (source.SourceIntakeError, workspace.WorkspaceStateError) as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(source_result_summary(result), ensure_ascii=False))


def source_add_page_command(args: argparse.Namespace) -> None:
    run_source_action(
        args,
        "add_page",
        batch_id=args.batch_id,
        page=Path(args.page_json),
        screenshot=Path(args.screenshot) if getattr(args, "screenshot", None) else None,
        round_no=getattr(args, "round_no", None),
    )


def source_add_detail_command(args: argparse.Namespace) -> None:
    if not str(args.source_url).strip():
        raise RegistryError("详情来源地址不能为空")
    run_source_action(
        args,
        "add_detail",
        batch_id=args.batch_id,
        rwid=args.rwid,
        detail=Path(args.detail_json),
        source_url=getattr(args, "source_url", None),
        screenshot=Path(args.screenshot) if getattr(args, "screenshot", None) else None,
        supersede_carried=bool(getattr(args, "supersede_carried", False)),
        supersede_expected_fingerprint=getattr(args, "supersede_expected_fingerprint", None),
    )


def source_add_observation_command(args: argparse.Namespace) -> None:
    if not str(args.source_url).strip():
        raise RegistryError("详情来源地址不能为空")
    run_source_action(
        args,
        "add_followup_observation",
        batch_id=args.batch_id,
        rwid=args.rwid,
        detail=Path(args.detail_json),
        source_url=args.source_url,
        screenshot=[Path(item) for item in args.screenshot],
        observed_at=args.observed_at,
        coverage_index=Path(args.coverage_index) if getattr(args, "coverage_index", None) else None,
    )


def source_admit_observed_case_command(args: argparse.Namespace) -> None:
    run_source_action(
        args,
        "admit_observed_material_case",
        batch_id=args.batch_id,
        observation=Path(args.detail_json),
    )


def source_attach_detail_segments_command(args: argparse.Namespace) -> None:
    source = source_intake_api()
    try:
        result = source.attach_detail_segments(
            resolve_source_layout(args), batch_id=args.batch_id, index_path=Path(args.index_json)
        )
    except (source.SourceIntakeError, workspace_api().WorkspaceStateError) as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def source_accept_manual_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(
        f"{__package__}.manual_intake" if __package__ else "manual_intake"
    )
    try:
        result = module.accept(resolve_source_layout(args), read_json(Path(args.review_json)))
    except (workspace_api().WorkspaceStateError, source_intake_api().SourceIntakeError) as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def source_resolve_manual_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(
        f"{__package__}.manual_intake" if __package__ else "manual_intake"
    )
    try:
        result = module.resolve_pending(
            resolve_source_layout(args), args.project, getattr(args, "intake_id", None)
        )
    except (workspace_api().WorkspaceStateError, source_intake_api().SourceIntakeError) as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def source_acknowledge_gaps_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(
        f"{__package__}.manual_intake" if __package__ else "manual_intake"
    )
    try:
        result = module.acknowledge_gaps(resolve_source_layout(args), args.project, args.reason)
    except workspace_api().WorkspaceStateError as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def _source_module(name: str) -> Any:
    return importlib.import_module(f"{__package__}.{name}" if __package__ else name)


def _run_source_module(args: argparse.Namespace, module: str, function: str, *call: Any) -> None:
    workspace = workspace_api()
    try:
        result = getattr(_source_module(module), function)(resolve_source_layout(args), *call)
    except (workspace.WorkspaceStateError, source_intake_api().SourceIntakeError) as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def source_amend_archived_command(args: argparse.Namespace) -> None:
    _run_source_module(args, "amendment", "amend", args.project, args.reason)


def source_abandon_amendment_command(args: argparse.Namespace) -> None:
    _run_source_module(args, "amendment", "abandon", args.project, args.reason)


def source_attach_supplement_command(args: argparse.Namespace) -> None:
    _run_source_module(args, "supplements", "attach", args.project, args.file, args.receipt)


def source_link_products_command(args: argparse.Namespace) -> None:
    _run_source_module(args, "product_links", "attach", args.project, args.links_file)


def source_rebind_evidence_command(args: argparse.Namespace) -> None:
    _run_source_module(
        args,
        "manual_intake",
        "rebind_classification_evidence",
        args.project,
        args.intake_id,
        args.reason,
    )


def source_rebind_retained_command(args: argparse.Namespace) -> None:
    _run_source_module(args, "classification_rebind", "rebind", args.project, args.reason)


def source_snapshot_downloads_command(args: argparse.Namespace) -> None:
    source = source_intake_api()
    workspace = workspace_api()
    try:
        config, layout = workspace.resolve_workspace(**workspace_kwargs(args), create_layout=False)
        refresh: dict[str, Any] = {}
        if getattr(args, "refresh_reason", None):
            refresh = explicit_refresh(source, layout, args.batch_id, args.rwid, args.refresh_reason)
        result = source.record_download_baseline(
            layout,
            args.batch_id,
            args.rwid,
            config.download_dir,
            refresh_of_sha=refresh.get("ofSha"),
            refresh_reason=refresh.get("reason"),
        )
    except (source.SourceIntakeError, workspace.WorkspaceStateError) as error:
        raise RegistryError(str(error)) from error
    relative = result.get("relativePath")
    output = (layout.root / relative).resolve() if isinstance(relative, str) else None
    print(
        json.dumps(
            {
                "status": "captured",
                "path": str(output) if output is not None else None,
                "fileCount": len(result.get("files", [])),
                "fingerprint": result.get("fingerprint"),
                "rwid": result.get("rwid"),
                "projectNo": result.get("projectNo"),
            },
            ensure_ascii=False,
        )
    )


def source_tail_cursor_command(args: argparse.Namespace) -> None:
    source = source_intake_api()
    try:
        result = source.plan_tail_first_cursor(
            args.total_count,
            args.page_size,
            args.page_number,
            args.visible_row_count,
            args.row_number,
        )
    except source.SourceIntakeError as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def explicit_refresh(
    source: Any, layout: Any, batch_id: str, rwid: str, reason: str
) -> dict[str, Any]:
    """Explicit audited refresh of the current package: same gate as the packaging adapter."""

    module_name = f"{__package__}.package_source_case" if __package__ else "package_source_case"
    packager = importlib.import_module(module_name)
    _, state = source._load_capture(layout, batch_id)
    record = (state.get("records") or {}).get(str(rwid)) or {}
    project = record.get("projectNo") or (record.get("detail") or {}).get("projectNo")
    if not project:
        raise RegistryError("显式更新找不到该 RWID 在批次内的项目编号")
    try:
        return packager._validated_refresh(layout, str(project).strip().upper(), reason, None,
                                           batch_id=batch_id, rwid=str(rwid))
    except source.SourceIntakeError as error:
        raise RegistryError(str(error)) from error


def source_resolve_package_conflict_command(args: argparse.Namespace) -> None:
    source = source_intake_api()
    workspace = workspace_api()
    try:
        _, layout = workspace.resolve_workspace(**workspace_kwargs(args), create_layout=False)
        result = source.resolve_refreshed_package_conflicts(layout, args.batch_id, args.rwid)
    except (source.SourceIntakeError, workspace.WorkspaceStateError) as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def source_close_refresh_command(args: argparse.Namespace) -> None:
    source = source_intake_api()
    workspace = workspace_api()
    try:
        _, layout = workspace.resolve_workspace(**workspace_kwargs(args), create_layout=False)
        result = source.close_refresh(layout, args.batch_id, args.rwid, reason=args.reason, outcome=args.outcome)
    except (source.SourceIntakeError, workspace.WorkspaceStateError) as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def source_catalog_review_command(args: argparse.Namespace) -> None:
    source = source_intake_api()
    workspace = workspace_api()
    try:
        _, layout = workspace.resolve_workspace(**workspace_kwargs(args), create_layout=False)
        result = source.record_catalog_review(
            layout, args.project, Path(args.detail), observed_at=args.observed_at, source_url=args.source_url
        )
    except (source.SourceIntakeError, workspace.WorkspaceStateError) as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def source_note_new_documents_command(args: argparse.Namespace) -> None:
    source = source_intake_api()
    workspace = workspace_api()
    try:
        _, layout = workspace.resolve_workspace(**workspace_kwargs(args), create_layout=False)
        result = source.note_new_documents(layout, args.project, Path(args.documents), listed_at=args.listed_at)
    except (source.SourceIntakeError, workspace.WorkspaceStateError) as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def source_await_download_command(args: argparse.Namespace) -> None:
    source = source_intake_api()
    workspace = workspace_api()
    try:
        config, layout = workspace.resolve_workspace(**workspace_kwargs(args), create_layout=False)
        refresh: dict[str, Any] = {}
        if args.refresh_reason:
            if not args.attach:
                raise RegistryError("显式更新必须同时使用 --attach")
            refresh = explicit_refresh(source, layout, args.batch_id, args.rwid, args.refresh_reason)
        result = source.await_download(
            layout,
            batch_id=args.batch_id,
            rwid=args.rwid,
            download_baseline=Path(args.download_baseline),
            download_dir=config.download_dir,
            allowed_download_dir=config.download_dir,
            timeout_seconds=args.timeout_seconds,
            poll_seconds=args.poll_seconds,
            stalled_after_seconds=args.stalled_after_seconds,
            attach=args.attach,
            refresh_of_sha=refresh.get("ofSha"),
            refresh_reason=refresh.get("reason"),
        )
    except (source.SourceIntakeError, workspace.WorkspaceStateError) as error:
        raise RegistryError(str(error)) from error
    keys = {
        "schemaVersion",
        "status",
        "batchId",
        "rwid",
        "projectNo",
        "reason",
        "elapsedSeconds",
        "partialCandidates",
        "zipCandidates",
        "originalSuggestedName",
        "zipInspection",
    }
    summary = {key: result[key] for key in keys if key in result}
    if isinstance(result.get("capture"), dict):
        summary["capture"] = source_result_summary(result["capture"])
    print(json.dumps(summary, ensure_ascii=False))


def source_attach_package_command(args: argparse.Namespace) -> None:
    source = source_intake_api()
    workspace = workspace_api()
    try:
        config, layout = workspace.resolve_workspace(**workspace_kwargs(args), create_layout=False)
        result = source.attach_package(
            layout,
            batch_id=args.batch_id,
            rwid=args.rwid,
            download_path=Path(args.download),
            original_name=getattr(args, "original_name", None),
            project_no=getattr(args, "project_no", None),
            download_baseline=Path(args.download_baseline),
            allowed_download_dir=config.download_dir,
        )
    except (source.SourceIntakeError, workspace.WorkspaceStateError) as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(source_result_summary(result), ensure_ascii=False))


def source_finalize_command(args: argparse.Namespace) -> None:
    run_source_action(args, "finalize_capture", batch_id=args.batch_id)


def add_workspace_resolution_options(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--work-root",
        help="本次使用的业务工作根；优先于本地 workspace.toml 配置",
    )
    command.add_argument(
        "--workspace-config",
        help=(
            "workspace.toml 路径；默认使用 %%LOCALAPPDATA%%/xf-product-case-registry/workspace.toml"
        ),
    )


MAINTENANCE_OPTION_HELP = ("r8 人工维护授权：对业务根真实写入的命令，若不是受管执行（--run-key），须出示宿主（网关）出具的 HostAuthority 授权记录号（r9：终端键入确认语的自签已关闭）；"
                           "没有授权的人工写入一律拒绝，无论当时有无在途执行")


def _add_maintenance_option(parser: argparse.ArgumentParser) -> None:
    """r8: every leaf command accepts ``--maintenance-authorization`` (read-only commands ignore it); the write guard decides whether a write needs it."""
    actions = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    if not actions:
        if parser.prog.split()[-1:] and not any("--maintenance-authorization" in a.option_strings for a in parser._actions):
            parser.add_argument("--maintenance-authorization", default=None, metavar="ID", help=MAINTENANCE_OPTION_HELP)
        return
    for action in actions:
        for child in dict.fromkeys(action.choices.values()):
            _add_maintenance_option(child)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="消防产品案卷 CaseImportManifestV2 工具")
    parser.add_argument("--version", action="version", version=VERSION)
    sub = parser.add_subparsers(dest="command", required=True)
    inventory = sub.add_parser("inventory")
    inventory.add_argument("input")
    inventory.add_argument("--work-dir", required=True)
    add_workspace_resolution_options(inventory)
    inventory.set_defaults(func=inventory_command, workspace_required=True)
    ocr = sub.add_parser("ocr")
    ocr.add_argument("--work-dir", required=True)
    ocr.add_argument("--output-dir", required=True)
    ocr.add_argument("--relative-path", action="append")
    ocr.add_argument("--timeout", type=int, default=3600)
    ocr.add_argument(
        "--batch",
        action="store_true",
        help="同案所选文件共用一次 MinerU；总期限为单文件期限乘待处理文件数",
    )
    ocr.add_argument(
        "--adopt-existing",
        metavar="RECEIPTS_JSON",
        help="OcrAdoptionReceiptsV1：校验摘要后采纳本案既有识别结果；不启动引擎、不发请求",
    )
    add_workspace_resolution_options(ocr)
    ocr.set_defaults(func=ocr_command, workspace_required=True)
    split = sub.add_parser("split")
    split.add_argument("--work-dir", required=True)
    split.add_argument("--plan", required=True)
    split.add_argument(
        "--incremental",
        action="store_true",
        help="在既有 split-index 之后追加新条目；相同条目复用，冲突或未收尾记录拒绝",
    )
    add_workspace_resolution_options(split)
    split.set_defaults(func=split_command, workspace_required=True)
    normalize = sub.add_parser(
        "normalize-images", help="把选定的 PNG/JPEG 原图忠实转换为单页 PDF 并保存源映射"
    )
    normalize.add_argument("--work-dir", required=True)
    normalize.add_argument("--relative-path", action="append")
    add_workspace_resolution_options(normalize)
    normalize.set_defaults(func=normalize_images_command, workspace_required=True)
    normalize_office = sub.add_parser(
        "normalize-office",
        help="绑定操作者转换并目视核对的规范 PDF（来源为 Word 或无法结构解析的 PDF）",
    )
    normalize_office.add_argument("--work-dir", required=True)
    normalize_office.add_argument("--relative-path", required=True)
    normalize_office.add_argument("--converted-pdf", required=True)
    normalize_office.add_argument("--converter-name", required=True)
    normalize_office.add_argument("--converter-version", required=True)
    normalize_office.add_argument("--rendering-check", required=True)
    add_workspace_resolution_options(normalize_office)
    normalize_office.set_defaults(func=normalize_office_command, workspace_required=True)
    compose = sub.add_parser("compose")
    compose.add_argument("--work-dir", required=True)
    compose.add_argument("--case-data", required=True)
    add_workspace_resolution_options(compose)
    compose.set_defaults(func=compose_command, workspace_required=True)
    validate = sub.add_parser("validate")
    validate.add_argument("--manifest", required=True)
    validate.add_argument("--upload-map")
    validate.set_defaults(func=validate_command)

    workspace = sub.add_parser("workspace", help="配置或检查业务工作根")
    workspace_sub = workspace.add_subparsers(dest="workspace_command", required=True)
    workspace_configure = workspace_sub.add_parser("configure", help="写入稳定的本地工作根配置")
    workspace_configure.add_argument("--work-root", required=True)
    workspace_configure.add_argument("--download-dir")
    workspace_configure.add_argument("--workspace-config")
    workspace_configure.set_defaults(func=workspace_configure_command)
    workspace_mirror = workspace_sub.add_parser(
        "switch-mirror", help="核对两端完整文件树后仅切换主操作入口，保留原业务身份与证据"
    )
    workspace_mirror.add_argument("--work-root", required=True)
    workspace_mirror.add_argument("--workspace-config")
    workspace_mirror.set_defaults(func=workspace_switch_mirror_command)
    workspace_doctor = workspace_sub.add_parser("doctor", help="只读检查工作根与布局")
    add_workspace_resolution_options(workspace_doctor)
    workspace_doctor.set_defaults(func=workspace_doctor_command)

    source = sub.add_parser("source", help="接收已登录浏览器生成的本地采集物")
    source_sub = source.add_subparsers(dest="source_command", required=True)

    source_facts = source_sub.add_parser(
        "facts-validate", help="只读核验分层来源原文与本地证据绑定；不裁定源事实、不写云端"
    )
    source_facts.add_argument("snapshot", help="SourceFactsSnapshotV1 JSON")
    source_facts.add_argument("--evidence-root", help="可选：核验本地证据路径和摘要")
    source_facts.set_defaults(func=source_facts_validate_command)

    source_ingest = source_sub.add_parser(
        "facts-ingest",
        help="把已核验的来源观察追加写入本案 source-facts.json 源事实层；不改人工层、不写云端",
    )
    source_ingest.add_argument("snapshot", help="SourceFactsSnapshotV1 JSON")
    source_ingest.add_argument("--work-dir", required=True)
    source_ingest.add_argument("--evidence-root", required=True, help="本地证据根；路径和摘要必须可核验")
    add_workspace_resolution_options(source_ingest)
    source_ingest.set_defaults(func=source_facts_ingest_command, workspace_required=True)

    source_plan = source_sub.add_parser(
        "scan-plan", help="只读规划年度基线或近三个月增量及未完成断点"
    )
    add_workspace_resolution_options(source_plan)
    source_plan.add_argument("--batch-id", help="可选：对账已稳定的增量清单")
    source_plan.add_argument(
        "--mode", choices=("auto", "annual-baseline", "recent"), default="auto"
    )
    source_plan.add_argument("--year", type=int, help="来源年度；默认上海执行年")
    source_plan.add_argument(
        "--limit", type=int, default=10, help="最多展开多少项来源动作；默认 10"
    )
    source_plan.add_argument(
        "--package-window-months", type=int, default=ledger_views.PACKAGE_WINDOW_MONTHS_DEFAULT,
        help="只读列出近期不合格未结案包更新候选的滚动自然月窗口；默认 2",
    )
    source_plan.add_argument(
        "--package-refresh-days", type=int, default=ledger_views.PACKAGE_REFRESH_DAYS_DEFAULT,
        help="候选的最小更新间隔天数；默认 7（可配置，不建调度）",
    )
    source_plan.set_defaults(func=source_scan_plan_command)
    source_coverage = source_sub.add_parser(
        "coverage", help="只读逐项核对年度来源覆盖，不把文书数当案卷数"
    )
    add_workspace_resolution_options(source_coverage)
    source_coverage.add_argument("--year", type=int)
    source_coverage.add_argument(
        "--details", action="store_true", help="展开全部来源身份及未关联项"
    )
    source_coverage.set_defaults(func=source_coverage_command)

    source_begin = source_sub.add_parser("begin", help="创建 BrowserCaptureV1 采集批次")
    add_workspace_resolution_options(source_begin)
    source_begin.add_argument(
        "--filter-json",
        help="正式批次必填；保存来源页面实际回读的筛选条件",
    )
    source_begin.add_argument("--origin", required=True)
    source_begin.add_argument("--batch-id")
    source_begin.add_argument(
        "--acceptance-sample",
        action="store_true",
        help="仅做真实单案下载验收；证据留在批次目录，不进入正式水位或待处理案卷",
    )
    source_begin.set_defaults(func=source_begin_command)

    source_tail_cursor = source_sub.add_parser(
        "tail-cursor",
        help="按页面实时总数和可见行数计算尾页优先的当前与下一案卷位置",
    )
    source_tail_cursor.add_argument("--total-count", type=int, required=True)
    source_tail_cursor.add_argument("--page-size", type=int, required=True)
    source_tail_cursor.add_argument("--page-number", type=int, required=True)
    source_tail_cursor.add_argument("--visible-row-count", type=int, required=True)
    source_tail_cursor.add_argument(
        "--row-number",
        type=int,
        help="当前处理的行；省略时取当前页最后一个可见行",
    )
    source_tail_cursor.set_defaults(func=source_tail_cursor_command)

    source_page = source_sub.add_parser("add-page", help="接收一页列表清单")
    add_workspace_resolution_options(source_page)
    source_page.add_argument("--batch-id", required=True)
    source_page.add_argument("--page-json", required=True)
    source_page.add_argument("--screenshot", required=True)
    source_page.add_argument("--round", dest="round_no", type=int, choices=(1, 2, 3))
    source_page.set_defaults(func=source_add_page_command)

    source_detail = source_sub.add_parser("add-detail", help="接收案卷详情与本地核查截图")
    add_workspace_resolution_options(source_detail)
    source_detail.add_argument("--batch-id", required=True)
    source_detail.add_argument("--rwid", "--record-key", dest="rwid", required=True)
    source_detail.add_argument("--detail-json", required=True)
    source_detail.add_argument("--source-url", required=True)
    source_detail.add_argument("--screenshot", required=True)
    source_detail.add_argument(
        "--supersede-carried",
        action="store_true",
        help="仅在旧详情经来源批次证明为继承且现场新观察通过全部校验时，移为前代并解除对应冲突；须同时给 --supersede-expected-fingerprint",
    )
    source_detail.add_argument("--supersede-expected-fingerprint", help="被移走的旧详情指纹（须与记录里的旧指纹一致）；--supersede-carried 必须带它")
    source_detail.set_defaults(func=source_add_detail_command)

    source_observation = source_sub.add_parser(
        "add-observation",
        help="已绑包案卷的后续真实观察：另存可信观察证据，不改已绑详情、案卷包、完成凭证和归档代际",
    )
    add_workspace_resolution_options(source_observation)
    source_observation.add_argument("--batch-id", required=True)
    source_observation.add_argument("--rwid", required=True)
    source_observation.add_argument("--detail-json", required=True)
    source_observation.add_argument("--source-url", required=True)
    source_observation.add_argument(
        "--screenshot", action="append", required=True, help="完整详情截图；长页分段时重复传入同一次观察的全部分段"
    )
    source_observation.add_argument(
        "--coverage-index",
        help="长页分段覆盖索引(可选)：须证明同案连续覆盖到页面末端且末行完整可见、其下有余白，截图恰为其全部分段",
    )
    source_observation.add_argument(
        "--observed-at", required=True, help="真实回源观察时间(ISO 8601，必须带时区偏移，原值保留；业务观察日按上海时区解释)"
    )
    source_observation.set_defaults(func=source_add_observation_command)

    source_admit = source_sub.add_parser(
        "admit-observed-case", help="已证单案材料准入：现场详情原文证明本案四身份与 [产] 产品根，不计年度清单"
    )
    add_workspace_resolution_options(source_admit)
    source_admit.add_argument("--batch-id", required=True)
    source_admit.add_argument("--detail-json", required=True)
    source_admit.set_defaults(func=source_admit_observed_case_command)

    source_segments = source_sub.add_parser(
        "attach-detail-segments",
        help="把一案已有的多段详情截图按覆盖索引绑定为永久 D 引用(首段须为已登记截图；只增叶，同索引重入 0 写)",
    )
    add_workspace_resolution_options(source_segments)
    source_segments.add_argument("--batch-id", required=True)
    source_segments.add_argument("--index-json", required=True)
    source_segments.set_defaults(func=source_attach_detail_segments_command)

    manual_intake = source_sub.add_parser(
        "accept-manual", help="接收已逐图核清的手动原始 ZIP 和详情截图"
    )
    add_workspace_resolution_options(manual_intake)
    manual_intake.add_argument("--review-json", required=True)
    manual_intake.set_defaults(func=source_accept_manual_command)

    resolve_manual = source_sub.add_parser(
        "resolve-manual",
        help="比对待比对的手动追加材料与既有代际：相同则收口，不同则开新代际并可续接",
    )
    add_workspace_resolution_options(resolve_manual)
    resolve_manual.add_argument("--project", required=True)
    resolve_manual.add_argument("--intake-id")
    resolve_manual.set_defaults(func=source_resolve_manual_command)

    acknowledge = source_sub.add_parser(
        "acknowledge-gaps", help="按当前用户口径保留来源缺件并收口现有材料"
    )
    add_workspace_resolution_options(acknowledge)
    acknowledge.add_argument("--project", required=True)
    acknowledge.add_argument("--reason", required=True)
    acknowledge.set_defaults(func=source_acknowledge_gaps_command)

    amend_archived = source_sub.add_parser(
        "amend-archived",
        help="对已归档案卷（同一 ZIP）显式开启字段/分类修订：保留父代并建立独立新代际工作材料",
    )
    add_workspace_resolution_options(amend_archived)
    amend_archived.add_argument("--project", required=True)
    amend_archived.add_argument("--reason", required=True, help="修订原因（写入总账与回执）")
    amend_archived.set_defaults(func=source_amend_archived_command)

    abandon_amendment = source_sub.add_parser(
        "abandon-amendment",
        help="放弃未完成的修订：恢复父代完成记录，修订副本移入保留目录而不删除",
    )
    add_workspace_resolution_options(abandon_amendment)
    abandon_amendment.add_argument("--project", required=True)
    abandon_amendment.add_argument("--reason", required=True)
    abandon_amendment.set_defaults(func=source_abandon_amendment_command)

    attach_supplement = source_sub.add_parser(
        "attach-supplement",
        help="绑定真实外加补采文件及其来源回执（不属于 ZIP 成员），供拆分/组装/核验使用",
    )
    add_workspace_resolution_options(attach_supplement)
    attach_supplement.add_argument("--project", required=True)
    attach_supplement.add_argument("--file", required=True, help="补采文件绝对路径")
    attach_supplement.add_argument(
        "--receipt", required=True, help="SourceDocumentRecoveryV1 回执绝对路径"
    )
    attach_supplement.set_defaults(func=source_attach_supplement_command)

    link_products = source_sub.add_parser(
        "link-products",
        help="已归档案卷：登记经文书核对的复查产品→初查产品对应(ProductLinkReviewV1)，不改归档清单",
    )
    add_workspace_resolution_options(link_products)
    link_products.add_argument("--project", required=True)
    link_products.add_argument(
        "--links-file",
        required=True,
        help="含 reviewer 与 links 的 JSON 绝对路径（字段见 manual-intake.md）",
    )
    link_products.set_defaults(func=source_link_products_command)

    rebind_evidence = source_sub.add_parser(
        "rebind-evidence",
        help="分类证据文件已丢失时，以本案真实手动交件回执显式新绑定；不改旧摘要、不构造旧证据",
    )
    add_workspace_resolution_options(rebind_evidence)
    rebind_evidence.add_argument("--project", required=True)
    rebind_evidence.add_argument("--intake-id", required=True)
    rebind_evidence.add_argument("--reason", required=True)
    rebind_evidence.set_defaults(func=source_rebind_evidence_command)

    rebind_retained = source_sub.add_parser(
        "rebind-retained-observation",
        help="分类证据文件被同案后续采集追加改写（摘要变化）时，凭保留的早期观察与变更轨迹显式新绑定；不改旧摘要",
    )
    add_workspace_resolution_options(rebind_retained)
    rebind_retained.add_argument("--project", required=True)
    rebind_retained.add_argument("--reason", required=True)
    rebind_retained.set_defaults(func=source_rebind_retained_command)

    source_snapshot = source_sub.add_parser(
        "snapshot-downloads",
        help="在每个案卷点击打包前保存本次下载基线",
    )
    add_workspace_resolution_options(source_snapshot)
    source_snapshot.add_argument("--batch-id", required=True)
    source_snapshot.add_argument("--rwid", "--record-key", dest="rwid", required=True)
    source_snapshot.add_argument(
        "--refresh-reason",
        choices=("RECENT_UNQUALIFIED", "BAD_LOCAL", "SPECIAL_ISSUE", "USER_REQUEST", "CATALOG_CHANGED"),
        help="受审计换代：已完成并归档的案按此理由建基线，被替换件须是本案已核实的当前代",
    )
    source_snapshot.set_defaults(func=source_snapshot_downloads_command)

    source_await = source_sub.add_parser(
        "await-download",
        help="等待来源系统异步生成 ZIP；完成后可自动校验、规范命名并绑定",
    )
    add_workspace_resolution_options(source_await)
    source_await.add_argument("--batch-id", required=True)
    source_await.add_argument("--rwid", "--record-key", dest="rwid", required=True)
    source_await.add_argument(
        "--download-baseline",
        required=True,
        help="本案点击打包前由 source snapshot-downloads 生成的下载基线 JSON",
    )
    source_await.add_argument(
        "--timeout-seconds",
        type=float,
        default=30 * 60,
        help="最长等待秒数，默认 1800 秒",
    )
    source_await.add_argument(
        "--poll-seconds",
        type=float,
        default=5.0,
        help="下载目录轮询间隔秒数，默认 5 秒",
    )
    source_await.add_argument(
        "--stalled-after-seconds",
        type=float,
        default=5 * 60,
        help="临时下载文件持续无变化后判定停滞的秒数，默认 300 秒",
    )
    source_await.add_argument(
        "--attach",
        action="store_true",
        help="唯一完整 ZIP 稳定并通过检查后自动绑定到当前案卷",
    )
    source_await.add_argument(
        "--refresh-reason",
        choices=("RECENT_UNQUALIFIED", "BAD_LOCAL", "SPECIAL_ISSUE", "USER_REQUEST", "CATALOG_CHANGED"),
        help="受审计的显式更新：新包作为新一代接入，旧代原件保留；须同时 --attach",
    )
    source_await.set_defaults(func=source_await_download_command)

    source_resolve_conflict = source_sub.add_parser(
        "resolve-package-conflict",
        help="显式更新成功后，把该 RWID 此前的 PACKAGE_CONFLICT 标为已过期（须当前包带 supersedes）",
    )
    add_workspace_resolution_options(source_resolve_conflict)
    source_resolve_conflict.add_argument("--batch-id", required=True)
    source_resolve_conflict.add_argument("--rwid", "--record-key", dest="rwid", required=True)
    source_resolve_conflict.set_defaults(func=source_resolve_package_conflict_command)

    source_close_refresh = source_sub.add_parser(
        "close-refresh",
        help="显式收口本批一次停在中途的换代（没接成新一代）：登记结果与原因，本批不再续办，未接件的下载请求不再挡后续批次；"
        "已完成案只含这次换代证据的待处理目录整体移到本批 material-capture 下",
    )
    add_workspace_resolution_options(source_close_refresh)
    source_close_refresh.add_argument("--batch-id", required=True)
    source_close_refresh.add_argument("--rwid", "--record-key", dest="rwid", required=True)
    source_close_refresh.add_argument("--outcome", choices=("UNCHANGED_SAME_BYTES", "NO_NEW_PACKAGE", "ABANDONED"), required=True)
    source_close_refresh.add_argument("--reason", required=True)
    source_close_refresh.set_defaults(func=source_close_refresh_command)

    source_catalog = source_sub.add_parser(
        "catalog-review",
        help="登记一次目录回看（事项179）：只读详情目录与当前代包取包时的目录比，记没变/有变化/没看成/只存底/要人核；"
        "不点打包、不下载，不改分类、包、完成核验和归档；有变化是 CATALOG_CHANGED 换包的唯一依据",
    )
    add_workspace_resolution_options(source_catalog)
    source_catalog.add_argument("--project", required=True)
    source_catalog.add_argument("--detail", required=True, help="详情读数 JSON（fields 含 项目编号、文书目录、文书目录完整性、检查情况）")
    source_catalog.add_argument("--observed-at", required=True, help="读取时间（ISO 8601，带时区；无时区按北京时间）")
    source_catalog.add_argument("--source-url")
    source_catalog.set_defaults(func=source_catalog_review_command)

    source_notes = source_sub.add_parser(
        "note-new-documents",
        help="登记法律文书清单里对到本案的文书（事项179）：包里已有的不算新；有新文书时该案列为目录回看到期（合格案也看）",
    )
    add_workspace_resolution_options(source_notes)
    source_notes.add_argument("--project", required=True)
    source_notes.add_argument("--documents", required=True, help="JSON：{documents:[{documentName, createdAt, status}], query:{...}} 或条目列表")
    source_notes.add_argument("--listed-at", required=True, help="清单读取时间（ISO 8601）")
    source_notes.set_defaults(func=source_note_new_documents_command)

    source_package = source_sub.add_parser("attach-package", help="校验、规范命名并绑定已下载 ZIP")
    add_workspace_resolution_options(source_package)
    source_package.add_argument("--batch-id", required=True)
    source_package.add_argument("--rwid", "--record-key", dest="rwid", required=True)
    source_package.add_argument("--download", required=True)
    source_package.add_argument("--original-name")
    source_package.add_argument("--project-no")
    source_package.add_argument(
        "--download-baseline",
        required=True,
        help="本案点击打包前由 source snapshot-downloads 生成的下载基线 JSON",
    )
    source_package.set_defaults(func=source_attach_package_command)

    source_finalize = source_sub.add_parser("finalize", help="收口当前清单扫描轮次或批次进度")
    add_workspace_resolution_options(source_finalize)
    source_finalize.add_argument("--batch-id", required=True)
    source_finalize.set_defaults(func=source_finalize_command)

    ledger = sub.add_parser("ledger", help="管理全局案卷水位表")
    ledger_sub = ledger.add_subparsers(dest="ledger_command", required=True)
    ledger_export = ledger_sub.add_parser("export", help="从 JSON 事实源重建 Excel 水位表")
    add_workspace_resolution_options(ledger_export)
    ledger_export.set_defaults(func=ledger_export_command)
    ledger_status = ledger_sub.add_parser(
        "status",
        help="只读汇总当前正式批次的查询、存储、整理、上传与飞牛核验进度",
    )
    add_workspace_resolution_options(ledger_status)
    ledger_status.add_argument(
        "--batch-id",
        help="显式限定正式批次；scope=all 不指定时包含所有已知历史案卷",
    )
    ledger_status.add_argument("--scope", choices=("all", "batch", "source-year"), default="all")
    ledger_status.add_argument(
        "--year", type=int, help="来源年度范围，默认执行年；不是初查统计年份"
    )
    ledger_status.add_argument(
        "--view", choices=("all", "unqualified", "unknown", "unfinished"), default="all"
    )
    ledger_status.set_defaults(func=ledger_status_command)
    ledger_lifecycle = ledger_sub.add_parser(
        "lifecycle",
        help="只读：2026+ 产品案按生命周期规则分为可直接复用/仅本地可补/必须核源，并列出具体原因",
    )
    add_workspace_resolution_options(ledger_lifecycle)
    ledger_lifecycle.add_argument(
        "--from-date", help="范围起始日（YYYY-MM-DD）；默认 2026-01-01，按真实初查日期而非项目编号年份"
    )
    ledger_lifecycle.add_argument("--today", help="固定判断日（YYYY-MM-DD，上海日历日）；默认今天")
    ledger_lifecycle.set_defaults(func=ledger_lifecycle_command)
    ledger_scope_reconcile = ledger_sub.add_parser(
        "scope-reconcile",
        help="只读：用“检查日期”筛选保存的来源清单与总账按单位和数量对账，列出范围外候选与新增来源任务",
    )
    add_workspace_resolution_options(ledger_scope_reconcile)
    ledger_scope_reconcile.add_argument("--listing", required=True, help="InitialDateScopeListingV1 JSON")
    ledger_scope_reconcile.set_defaults(func=ledger_scope_reconcile_command)
    ledger_scope_exclude = ledger_sub.add_parser(
        "scope-exclude",
        help="把已逐案证实初查日期早于范围起始日的案卷移出活动集合(字节级可恢复)；默认只校验，--apply 才执行",
    )
    add_workspace_resolution_options(ledger_scope_exclude)
    ledger_scope_exclude.add_argument("--plan", required=True, help="InitialDateScopeExclusionPlanV1 JSON")
    ledger_scope_exclude.add_argument("--apply", action="store_true")
    ledger_scope_exclude.set_defaults(func=ledger_scope_exclude_command)
    ledger_scope_restore = ledger_sub.add_parser(
        "scope-restore", help="把一个已剔除案卷的文件与总账记录原样恢复"
    )
    add_workspace_resolution_options(ledger_scope_restore)
    ledger_scope_restore.add_argument("--plan-id", required=True)
    ledger_scope_restore.add_argument("--project", required=True)
    ledger_scope_restore.set_defaults(func=ledger_scope_restore_command)
    ledger_index = ledger_sub.add_parser(
        "index-history", help="复用本地正式批次清单补充总账索引，不扫描来源网页"
    )
    add_workspace_resolution_options(ledger_index)
    ledger_index.add_argument("--apply", action="store_true")
    ledger_index.set_defaults(func=ledger_index_history_command)
    ledger_report = ledger_sub.add_parser(
        "report",
        help="只读汇总事实源；可显式输出 Markdown 核验摘要",
    )
    add_workspace_resolution_options(ledger_report)
    ledger_report.add_argument("--batch-id")
    ledger_report.add_argument("--scope", choices=("all", "batch", "source-year"), default="all")
    ledger_report.add_argument("--year", type=int)
    ledger_report.add_argument(
        "--view", choices=("all", "unqualified", "unknown", "unfinished"), default="all"
    )
    ledger_report.add_argument("--output", help="核验记录目录内的新 .md 文件；省略时只返回摘要")
    ledger_report.add_argument(
        "--all-cases", action="store_true", help="显式展开所有案卷明细；默认只列活动待办及异常"
    )
    ledger_report.set_defaults(func=ledger_report_command)

    fields = sub.add_parser("fields", help="案卷字段抽取结果的只读校验（原 filler 规则）")
    fields_sub = fields.add_subparsers(dest="fields_command", required=True)
    fields_validate = fields_sub.add_parser(
        "validate", help="校验抽取 JSON；不改输入、不写表、不改名或删除任何图片"
    )
    fields_validate.add_argument("extractions", help="抽取结果 JSON（数组或含 cases 的对象）")
    fields_validate.add_argument("--image-dir", help="核对 source_files 存在性的截图目录")
    fields_validate.set_defaults(func=fields_validate_command)

    feishu_sync = sub.add_parser(
        "feishu-source-sync",
        help="按 fieldId/record_id 白名单把来源字段增量写入飞书（官方 lark-cli；缺省只计划，不写云）",
    )
    feishu_sync.add_argument("--spec", required=True, help="FeishuSourceSyncSpecV1 JSON")
    feishu_sync.add_argument(
        "--execute", action="store_true", help="真实云写；spec.mode 也必须为 execute，缺一不可"
    )
    feishu_sync.add_argument(
        "--reconcile", action="store_true", help="只读云回读，对账早先未决写入；spec.mode 须为 reconcile"
    )
    feishu_sync.add_argument("--cli", help="官方 lark-cli 路径；省略用模块默认")
    feishu_sync.add_argument(
        "--ledger-dir", help="追加式账本目录；按精确目标建档，与 spec.logDir 无关；省略用模块默认"
    )
    feishu_sync.add_argument(
        "--user-risk-acceptance",
        help="UserRiskAcceptanceV1：用户亲自对精确意图接受迟到写风险的记录；spec 含 humanRelease 时必填，助手不得自署",
    )
    feishu_sync.set_defaults(func=feishu_source_sync_command)
    feishu_build = sub.add_parser(
        "feishu-source-build",
        help="由权威已存详情(采集批次)+fresh云全页/八队/schema 生成带字段依据的基础字段 V3 创建说明与 V2 补空说明；只读云，不写",
    )
    for flag in ("--capture", "--capture-sha", "--waterline", "--contract-v3", "--contract-v3-sha", "--contract-v9", "--contract-v9-sha",
                 "--routes", "--routes-sha", "--base-token", "--profile", "--out-dir", "--log-root"):
        feishu_build.add_argument(flag, required=True)
    feishu_build.add_argument("--identity", default="user", choices=["user", "bot"])
    feishu_build.add_argument("--ledger-dir", required=True, help="唯一既有 P18 账本(必填)：未决 UNKNOWN 与未获用户接受的 human_release 的目标保留未决，不生成说明")
    feishu_build.add_argument("--user-accepted-releases", help="UserRiskAcceptanceV1：用户亲自接受的精确意图清单")
    feishu_build.add_argument("--record-dates", help="整理前从原包读出的电子记录日期证据（record_dates.py scan 的输出）；不给就没有任何案能用受理日期后备")
    feishu_build.add_argument("--record-dates-sha", help="电子记录日期证据摘要（与 --record-dates 成对）")
    feishu_build.add_argument("--batch-size", type=int, default=20)
    feishu_build.add_argument("--cli", help="官方 lark-cli 路径；省略用模块默认")
    feishu_build.set_defaults(func=feishu_source_build_command)
    date_fix = sub.add_parser(
        "feishu-date-correct-build",
        help="云端初查日期有据更正：按计划逐项核对本案已核验清单日期与云端旧值，生成带旧值门禁的 V2 说明；只读云，不写",
    )
    for flag in ("--plan", "--plan-sha", "--waterline", "--contract-v3", "--contract-v3-sha", "--contract-v9", "--contract-v9-sha",
                 "--base-token", "--profile", "--out-dir", "--log-root"):
        date_fix.add_argument(flag, required=True)
    date_fix.add_argument("--identity", default="user", choices=["user", "bot"])
    date_fix.add_argument("--batch-size", type=int, default=20)
    date_fix.add_argument("--ledger-dir", help="唯一正式 P18 账本；给出时有未获用户接受的 human_release 历史的目标整条拒绝")
    date_fix.add_argument("--cli", help="官方 lark-cli 路径；省略用模块默认")
    date_fix.set_defaults(func=feishu_date_correct_build_command)
    field_plan = sub.add_parser(
        "feishu-field-plan-build",
        help="云端自动来源字段有据维护(如统计归类)：按逐条字段计划核对证据文件摘要、fresh 稳定键与旧值，生成带旧值门禁的 V2 说明；只读云，不写",
    )
    for flag in ("--plan", "--plan-sha", "--waterline", "--contract", "--contract-sha", "--base-token", "--profile", "--out-dir", "--log-root"):
        field_plan.add_argument(flag, required=True)
    field_plan.add_argument("--identity", default="user", choices=["user", "bot"])
    field_plan.add_argument("--ledger-dir", help="唯一正式 P18 账本；给出时账本仍未决的目标整条拒绝")
    field_plan.add_argument("--batch-size", type=int, default=20)
    field_plan.add_argument("--cli", help="官方 lark-cli 路径；省略用模块默认")
    field_plan.set_defaults(func=feishu_field_plan_build_command)
    child_build = sub.add_parser(
        "feishu-child-build",
        help="由本案已核验清单生成 V3 创建说明；只读云，不写；按稳定键补缺，已有行保留",
    )
    for flag in ("--waterline", "--contract-v3", "--contract-v3-sha", "--base-token", "--profile", "--out-dir", "--log-root", "--ledger-dir"):
        child_build.add_argument(flag, required=True)
    child_build.add_argument("--identity", default="user", choices=["user", "bot"])
    child_build.add_argument("--batch-size", type=int, default=20)
    child_build.add_argument("--only-project", action="append", help="只处理这些项目编号(可重复；用于小批试跑)")
    child_build.add_argument("--cli", help="官方 lark-cli 路径；省略用模块默认")
    child_build.set_defaults(func=feishu_child_build_command)
    nightly = sub.add_parser("nightly", help="夜间运行记录与检查点、观察队列（定时与人工触发共用；只写业务根“运行记录”，不联网）")
    nightly.add_argument("action", choices=["begin", "checkpoint", "finish", "status", "progress", "observe", "due", "coverage", "bind", "bind-end", "executions", "timeline", "delay-cause", "discover-window", "report"])
    nightly.add_argument("--date", help="运行日期 YYYY-MM-DD；begin 取当前上海日期")
    nightly.add_argument("--trigger", default="manual", choices=["scheduled", "manual"])
    nightly.add_argument("--actor", default="")
    nightly.add_argument("--authorization", default="", help="begin（人工触发或手工运行）、bind-end（不是该执行自己的运行键时）、finish --refresh-stats（修订已收尾运行的统计）：宿主（网关）出具的人工授权记录号（r9：终端自签已关闭）；触发标签 manual 本身不授予任何写权限")
    nightly.add_argument("--stage")
    nightly.add_argument("--status")
    nightly.add_argument("--case")
    nightly.add_argument("--detail", default="")
    nightly.add_argument("--ref", default="")
    nightly.add_argument("--changed", type=int, default=0)
    nightly.add_argument("--summary", default="")
    nightly.add_argument("--items", help="observe：本次来源观察到的任务 JSON 文件")
    nightly.add_argument("--window", nargs=2, metavar=("START", "END"), help="checkpoint（discover 入口）：本次实际读取的日期窗口；入口水位只按完整成功（done）且连续的窗口推进")
    nightly.add_argument("--entry", help="checkpoint：同一阶段内的入口（如“日常监督任务/创建时间”）；observe：来源入口名称")
    nightly.add_argument("--runner-alive", choices=["yes", "no"], help="progress：监督者在 WSL 里看到的派发进程是否存活（Windows 副本读不到 /proc 时必传）")
    nightly.add_argument("--manual-run", help="同日额外一轮的手工运行编号（1–12 位字母数字）：begin/checkpoint/bind/finish… 都落在 夜间运行/手工/<日>@<编号>，不改当天常规运行；--date 也可直接写 YYYY-MM-DD@编号")
    nightly.add_argument("--refresh-stats", action="store_true", help="finish：已收尾的运行按证据重算变更数与分项并留下修订记录（状态、收尾时间、检查点不变）")
    nightly.add_argument("--issue", action="store_true", help="checkpoint：该项记为显式保留事项（已证实的来源问题），随 finish 带出")
    nightly.add_argument("--evidence-dir", default="", help="begin/finish/status：当晚回执目录（缺省取环境变量 NIGHT_RUN）")
    nightly.add_argument("--report", help="coverage：全范围检查日期核对的结果 JSON 文件")
    nightly.add_argument("--session-id", help="bind：执行本轮的模型会话标识")
    nightly.add_argument("--receipt", help="bind/bind-end：派发入口为这次执行写的回执路径")
    nightly.add_argument("--runner-pid", type=int, help="bind：派发入口进程号")
    nightly.add_argument("--runner-start", default="", help="bind：该进程的创建时间标记（Windows 为 win-ms:<毫秒>，Linux 为 /proc 起始计数），供判断进程号被别的进程复用；取不到可省略，按原判定（拒绝方向）；与 --runner-pid 一样由绑定者给出、不核验，损坏的值按没有处理")
    nightly.add_argument("--runner", default="claude-exec")
    nightly.add_argument("--run-key", default="", help="写入类动作（checkpoint/finish/observe/coverage/delay-cause…）：本会话 bind 返回的执行运行键；运行通道有未结束的绑定执行时，匿名写入被拒绝。bind-end：被结束的那次执行自己的运行键（与 --authorization 二选一，匿名结束一律拒绝）；飞书云写入同样必须带")
    nightly.add_argument("--note", default="")
    nightly.add_argument("--state", help="bind-end：ENDED/ENDED_ERROR/LOST")
    add_workspace_resolution_options(nightly)
    nightly.set_defaults(func=nightly_command)
    label_initial = sub.add_parser(
        "feishu-label-initial-build",
        help="标签初值：把一张表里空白或“待核实”的业务标签(business-label)生成“否”的 V2 说明并先存旧值；已有是/否不动；只读云，不写",
    )
    for flag in ("--contract", "--contract-sha", "--table", "--base-token", "--profile", "--out-dir", "--log-root", "--ledger-dir", "--source-ref"):
        label_initial.add_argument(flag, required=True)
    label_initial.add_argument("--section", help="合同子库，如 maintenanceBase")
    label_initial.add_argument("--identity", default="user", choices=["user", "bot"])
    label_initial.add_argument("--batch-size", type=int, default=20)
    label_initial.add_argument("--only-key", action="append", help="只处理这些稳定键(可重复；用于小批试跑)")
    label_initial.add_argument("--fresh-field", action="append", help="本次新建且所有行都为空的标签字段名(可重复)：不读修订历史；字段已有值则拒绝")
    label_initial.add_argument("--cli", help="官方 lark-cli 路径；省略用模块默认")
    label_initial.set_defaults(func=feishu_label_initial_build_command)
    delegated = sub.add_parser(
        "feishu-delegated-build",
        help="用户授权代录：按 FeishuDelegatedPlanV1(用户原话、稳定键、字段新值)生成带旧值门禁的 V2 说明；当前值与计划旧值不同只报冲突不覆盖；只读云，不写",
    )
    for flag in ("--plan", "--plan-sha", "--contract", "--contract-sha", "--base-token", "--profile", "--out-dir", "--log-root", "--ledger-dir"):
        delegated.add_argument(flag, required=True)
    delegated.add_argument("--identity", default="user", choices=["user", "bot"])
    delegated.add_argument("--batch-size", type=int, default=20)
    delegated.add_argument("--authorization", help="UserLabelAuthorizationV1：用户答复逐目标授权(项目编号/recordId/字段/旧值/新值)，只放行所列目标的人工/修订未知保护")
    delegated.add_argument("--authorization-sha", help="授权文件 sha256")
    delegated.add_argument("--cli", help="官方 lark-cli 路径；省略用模块默认")
    delegated.set_defaults(func=feishu_delegated_build_command)
    evidence = sub.add_parser(
        "feishu-label-evidence-build",
        help="证据确定标签：按 FeishuLabelEvidencePlanV1(稳定键、标签、是/否、证据引用与摘要)生成说明；只补空白/待核实或替换助手自己上次写入的值，大队改过的值只列差异；只读云，不写",
    )
    for flag in ("--plan", "--plan-sha", "--contract", "--contract-sha", "--base-token", "--profile", "--out-dir", "--log-root", "--ledger-dir"):
        evidence.add_argument(flag, required=True)
    evidence.add_argument("--identity", default="user", choices=["user", "bot"])
    evidence.add_argument("--batch-size", type=int, default=20)
    evidence.add_argument("--cli", help="官方 lark-cli 路径；省略用模块默认")
    evidence.set_defaults(func=feishu_label_evidence_build_command)
    ledger_migrate = sub.add_parser(
        "feishu-ledger-migrate",
        help="把旧账根逐字节迁到业务根固定运行位置并核对摘要与封锁集合；缺省只预演/核对，--apply 才复制；不清锁、不建空账",
    )
    ledger_migrate.add_argument("--source", required=True, help="迁移前的旧账根(须是源码登记的旧根)")
    ledger_migrate.add_argument("--apply", action="store_true")
    ledger_migrate.set_defaults(func=feishu_ledger_migrate_command)
    feishu_retire = sub.add_parser(
        "feishu-scope-retire",
        help="删除云端范围外案卷及其自有检查/产品子行（先子后主）；计划绑定全字段快照，缺省只核对不删，--execute 才删，落账读回",
    )
    feishu_retire.add_argument("--plan", required=True, help="FeishuScopeRetirePlanV1 JSON")
    feishu_retire.add_argument("--execute", action="store_true", help="真实云删除；缺省只做 fresh 全页核对")
    feishu_retire.add_argument("--ledger-dir", help="唯一正式 P18 账本；execute 必填")
    feishu_retire.add_argument("--log-dir", help="新建日志目录：before/requests/after/report")
    feishu_retire.add_argument("--cli", help="官方 lark-cli 路径；省略用模块默认")
    feishu_retire.set_defaults(func=feishu_scope_retire_command)
    mirror = sub.add_parser(
        "feishu-mirror",
        help="飞书→本地镜像：把大队维护字段的当前值与变化记到业务根“运行记录/飞书镜像”，并核对来源事实是否被改动；只读云，无变化不产生新文件",
    )
    for flag in ("--contract", "--contract-sha", "--base-token", "--profile", "--business-root", "--ledger-dir"):
        mirror.add_argument(flag, required=True)
    mirror.add_argument("--maintenance-base-token", help="维修企业台账 Base；给出时一并镜像合同 maintenanceBase 子库")
    mirror.add_argument("--identity", default="user", choices=["user", "bot"])
    mirror.add_argument("--date", help="运行日期 YYYY-MM-DD；省略取当前上海日期")
    mirror.add_argument("--tag", default="day", choices=["day", "pre", "post"],
                        help="day=当日快照(原行为)；pre/post=本次执行独立的写前/写后快照，不覆盖、同键复用，需 --run-key；post 以本次写前快照为基线")
    mirror.add_argument("--run-key", default="", help="pre/post 的运行键（本次执行的稳定标识，如 a27-20261117）")
    mirror.add_argument("--manual-run", help="同日手工运行编号：前后快照记入该手工运行的 run.json，不写当天常规运行")
    mirror.add_argument("--cli", help="官方 lark-cli 路径；省略用模块默认")
    mirror.set_defaults(func=feishu_mirror_command)
    gate = sub.add_parser(
        "feishu-pre-gate",
        help="写入前检查（只读本地）：本次执行在运行记录里登记了完整、已确认、合同身份一致的写前快照；不满足退出 2，任何飞书变更入口都在其前",
    )
    for flag in ("--contract", "--contract-sha", "--base-token", "--business-root", "--run-key"):
        gate.add_argument(flag, required=True)
    gate.add_argument("--maintenance-base-token", help="维修企业台账 Base；与 feishu-mirror 同一组目标")
    gate.add_argument("--date", help="运行日期 YYYY-MM-DD；省略取当前上海日期")
    gate.add_argument("--manual-run", help="同日手工运行编号")
    gate.add_argument("--execution-only", action="store_true", help="发出真实写入之前的轻量复核：只核真实资料根与同一执行仍是本通道最近未结的执行，不重读快照")
    gate.add_argument("--stamp-recount", help="本晚运行目录；另核最近一次复算对本次执行/合同零差异，且其后没有任何云端写入（期行、异常登记、普通写入，含结果不明）")
    gate.set_defaults(func=feishu_pre_gate_command)
    recount = sub.add_parser(
        "feishu-recount",
        help="统计对账：由检查明细/产品明细/案卷主表独立重算月度各列，与飞书公式列逐格比较；只读云；有差异退出码 4",
    )
    for flag in ("--contract", "--contract-sha", "--base-token", "--profile"):
        recount.add_argument(flag, required=True)
    recount.add_argument("--identity", default="user", choices=["user", "bot"])
    recount.add_argument("--out", help="把完整结果写到该文件")
    recount.add_argument("--cli", help="官方 lark-cli 路径；省略用模块默认")
    recount.set_defaults(func=feishu_recount_command)
    period = sub.add_parser(
        "feishu-period",
        help="月度统计行：九队月行与九队加全市年行幂等存在、26 日结前一统计月、补建漏触发、结期后数字变化记回算更新时间；缺省只读出计划，--execute 才写（写入留 运行记录/月度统计账）",
    )
    for flag in ("--contract", "--contract-sha", "--base-token", "--profile", "--business-root"):
        period.add_argument(flag, required=True)
    period.add_argument("--identity", default="user", choices=["user", "bot"])
    period.add_argument("--date", help="运行日期 YYYY-MM-DD；省略取当前上海日期")
    period.add_argument("--execute", action="store_true", help="按计划写入；省略只出计划")
    period.add_argument("--stamp", action="store_true", help="对账一致后登记结期行的回算更新时间（需先通过 feishu-recount）")
    period.add_argument("--first-month", default="2026-01", help="最早统计月，缺省 2026-01")
    period.add_argument("--reconcile", action="store_true", help="对账一个未决写入意图并在满足严格条件时解封（需 --intent-id）；不创建、不更新任何行")
    period.add_argument("--intent-id", help="--reconcile 的精确意图（月度统计账里的 intentId，旧事件用 feishu-period 报告里的 legacy-… 编号）")
    period.add_argument("--min-quiet-seconds", type=int, default=3600, help="--reconcile 的静默期，不得少于 3600")
    period.add_argument("--out", help="把完整结果写到该文件")
    period.add_argument("--cli", help="官方 lark-cli 路径；省略用模块默认")
    period.set_defaults(func=feishu_period_command)
    exceptions = sub.add_parser(
        "feishu-exception-register",
        help="异常登记：把异常清单(ExceptionEntriesV1)幂等登记到案卷 Base 现有“数据核对”表（稳定键 X-<项目编号>-<类型>，一个对象一条当前记录，旧C开头行不动）；缺省只出计划，--execute 才写（写入留 运行记录/异常登记账）",
    )
    for flag in ("--registry", "--registry-sha", "--base-token", "--profile", "--business-root"):
        exceptions.add_argument(flag, required=True)
    exceptions.add_argument("--entries", help="异常清单 ExceptionEntriesV1（登记时必需；--reconcile 不需要）")
    exceptions.add_argument("--identity", default="user", choices=["user", "bot"])
    exceptions.add_argument("--execute", action="store_true", help="按计划写入；省略只出计划")
    exceptions.add_argument("--reconcile", action="store_true", help="对账一个未决写入意图（需 --intent-id）：只读，只往写入账追加 reconciled，不写表")
    exceptions.add_argument("--intent-id", help="--reconcile 的精确意图（异常登记账里的 intentId）")
    exceptions.add_argument("--min-quiet-seconds", type=int, default=3600, help="--reconcile 的静默期")
    exceptions.add_argument("--out", help="把完整结果写到该文件")
    exceptions.add_argument("--cli", help="官方 lark-cli 路径；省略用模块默认")
    exceptions.set_defaults(func=feishu_exception_register_command)
    case_find = sub.add_parser(
        "feishu-case-find",
        help="按单位名称或项目编号找案卷：忽略空格和全半角差异，结果给出系统原文(含空格)；规范化后同名的并列列出、不合并；只读云",
    )
    for flag in ("--contract", "--contract-sha", "--base-token", "--profile", "--name"):
        case_find.add_argument(flag, required=True)
    case_find.add_argument("--identity", default="user", choices=["user", "bot"])
    case_find.add_argument("--cli", help="官方 lark-cli 路径；省略用模块默认")
    case_find.set_defaults(func=feishu_case_find_command)
    register = sub.add_parser(
        "feishu-register",
        help="主动登记：企业清单(enterprises)或网售清单(online-sales)或任意案卷业务标签清单(labels，清单内写 label/value)与飞书现有记录匹配，结果与代录/证据计划写到业务根；"
             "只读云。企业清单加 --create-batch 才逐条创建新企业(先回读，不重放)",
    )
    register.add_argument("kind", choices=["enterprises", "online-sales", "labels"])
    for flag in ("--contract", "--contract-sha", "--base-token", "--profile", "--business-root"):
        register.add_argument(flag, required=True)
    register.add_argument("--list", help="清单 JSON")
    register.add_argument("--list-sha", help="清单 sha256")
    register.add_argument("--create-batch", help="enterprises：已生成的批次目录；逐条创建其中的新企业")
    register.add_argument("--retry-not-found", action="store_true", help="创建结果未知且回读确认不存在的条目，允许再建一次")
    register.add_argument("--identity", default="user", choices=["user", "bot"])
    register.add_argument("--date", help="运行日期 YYYY-MM-DD；省略取当前上海日期")
    register.add_argument("--cli", help="官方 lark-cli 路径；省略用模块默认")
    register.set_defaults(func=feishu_register_command)
    report_cmd = sub.add_parser("register-report", help="把 RegisterReportV1 规格导出为 Excel（不覆盖已有文件，保存后重新打开逐格核对）；不碰云端")
    report_cmd.add_argument("--spec", required=True)
    report_cmd.add_argument("--out", required=True)
    report_cmd.set_defaults(func=register_report_command)
    quantity = sub.add_parser(
        "feishu-quantity-plan",
        help="产品数量补空：按数量证据(record_quantities.py scan 的结果)对照产品明细 fresh 行，给仍为空的数量格生成字段计划并列出缺项；"
             "只读云，不写；计划再交 feishu-field-plan-build",
    )
    for flag in ("--evidence", "--evidence-sha", "--base-token", "--profile", "--table-id", "--out-dir"):
        quantity.add_argument(flag, required=True)
    quantity.add_argument("--identity", default="user", choices=["user", "bot"])
    quantity.add_argument("--cli", help="官方 lark-cli 路径；省略用模块默认")
    quantity.set_defaults(func=feishu_quantity_plan_command)
    chain = sub.add_parser(
        "feishu-chain-plan",
        help="同产品链：按本地已归档清单里的 initialProductRef（含已审核的产品对应）给产品明细的“对应初查产品键”补空生成字段计划；只读，不写；计划再交 feishu-field-plan-build",
    )
    for flag in ("--waterline", "--contract", "--contract-sha", "--base-token", "--profile", "--out-dir"):
        chain.add_argument(flag, required=True)
    chain.add_argument("--identity", default="user", choices=["user", "bot"])
    chain.add_argument("--cli", help="官方 lark-cli 路径；省略用模块默认")
    chain.set_defaults(func=feishu_chain_plan_command)
    calibrate = sub.add_parser(
        "feishu-calibrate-plan",
        help="监督事实校准：本地已核证据(代表监督系统)对照三表 fresh 行，给可补空/可推进的格生成字段计划，云端与证据不同的列为待核对差异；"
             "只读云，不写；计划再交 feishu-field-plan-build",
    )
    for flag in ("--waterline", "--contract", "--contract-sha", "--base-token", "--profile", "--out-dir", "--ledger-dir"):
        calibrate.add_argument(flag, required=True)
    calibrate.add_argument("--identity", default="user", choices=["user", "bot"])
    calibrate.add_argument("--scope-from", default="2026-01-01")
    calibrate.add_argument("--project", action="append", help="只核这些项目编号(可重复)；省略为全部")
    calibrate.add_argument("--resolutions", help="校准裁决文件(CalibrationResolutionsV1)：已按原包文书核过的差异逐条采用哪一方；省略则差异只报告")
    calibrate.add_argument("--correct-facts", action="store_true",
                           help="更正模式：云端已有明确值而可信清单证据给出另一个明确值时，带证据和精确旧值更正(管理员误改、早期写错)；默认只列差异")
    calibrate.add_argument("--max-corrections", type=int, default=25, help="单次更正处数上限，超过整批不写、全部列出(默认 25)")
    calibrate.add_argument("--form-evidence", help="RecordFormEvidenceV1：record_forms.py scan 产出的检查形式证据(初查电子记录勾选框)；省略则不处理检查形式")
    calibrate.add_argument("--visual-evidence", help="VisualDetailEvidenceV1：手动交件没有结构化详情时，逐图人工视觉确认的单位类别(带截图路径与摘要)；只补云端空格，不更正已有值")
    calibrate.add_argument("--cli", help="官方 lark-cli 路径；省略用模块默认")
    calibrate.set_defaults(func=feishu_calibrate_plan_command)

    local_verify = sub.add_parser(
        "local-verify",
        help="本地核验清单、文件与原包并归档；不访问服务器、飞牛或任何认证",
    )
    local_verify.add_argument("--project", required=True, help="项目编号；对应工作区/<项目编号>")
    local_verify.add_argument(
        "--check-only",
        action="store_true",
        help="只在内存中核验并输出摘要，不写凭证、不归档、不改总账",
    )
    local_verify.add_argument(
        "--no-archive", action="store_true", help="只形成本地核验凭证，暂不归档"
    )
    add_workspace_resolution_options(local_verify)
    local_verify.set_defaults(func=local_verify_command)

    scan_candidates = sub.add_parser(
        "scan-candidates",
        help="只读：初查记录(扫描件/文字层)的识别候选 RecognitionCandidatesV1，带页码/表格行列/bbox 引用，摘要+解析器版本缓存；候选须人工确认，不写飞书、不改清单",
    )
    scan_candidates.add_argument("--pdf", action="append", help="PDF 路径(可重复)")
    scan_candidates.add_argument("--project", help="项目编号：取该案最新归档代际清单里的初查记录")
    scan_candidates.add_argument("--cache-dir", required=True, help="缓存目录：<摘要前16位>-<解析器版本>.json")
    scan_candidates.add_argument("--work-dir", required=True, help="渲染/裁剪等中间图目录(可再生，可清理)")
    scan_candidates.add_argument("--out", help="完整结果 JSON 输出路径；省略则只在标准输出打印摘要")
    add_workspace_resolution_options(scan_candidates)
    scan_candidates.set_defaults(func=scan_candidates_command)

    confirm_docs = sub.add_parser(
        "confirm-documents",
        help="由 split-index 与确认依据形成已确认文书子集清单；不等于全案核验或归档",
    )
    confirm_docs.add_argument("--project", required=True)
    confirm_docs.add_argument("--confirmation", required=True, help="确认清单 JSON（projectNo/items/held；依据为现有证据文件及摘要）")
    confirm_docs.add_argument("--check-only", action="store_true", help="只核验并输出摘要，不写文件")
    add_workspace_resolution_options(confirm_docs)
    confirm_docs.set_defaults(func=confirm_documents_command)

    archive_subset = sub.add_parser(
        "archive-document-subset",
        help="把已确认文书子集只复制到已处理案卷/<项目>/文书子集/<内容清单SHA>；不移动原包/工作区，不冒全案完成",
    )
    archive_subset.add_argument("--project", required=True)
    archive_subset.add_argument("--check-only", action="store_true", help="只核验源与目标，不复制、不写总账")
    add_workspace_resolution_options(archive_subset)
    archive_subset.set_defaults(func=archive_document_subset_command)

    for name, replacement in RETIRED_COMMANDS.items():
        retired = sub.add_parser(name, help=f"已退役：{replacement}")
        retired.add_argument("legacy_args", nargs=argparse.REMAINDER)
        retired.set_defaults(func=retired_command, retired=True, retired_name=name)
    ledger_retired = ledger_sub.add_parser("reconcile", help="已退役：旧服务器对账")
    ledger_retired.add_argument("legacy_args", nargs=argparse.REMAINDER)
    ledger_retired.set_defaults(func=retired_command, retired=True, retired_name="ledger reconcile")
    # cloud-writing commands: the writing execution presents its generation (the key ``nightly bind`` returned) to the same-target guard
    for name in CLOUD_WRITE_COMMANDS:
        command = sub.choices[name]
        if not any("--run-key" in action.option_strings for action in command._actions):
            command.add_argument("--run-key", default="", help="写入类调用：本会话 bind 返回的执行运行键；带上则在真实写点核当前代次，旧执行/他人接管后被拒绝")
        if not any("--manual-run" in action.option_strings for action in command._actions):
            command.add_argument("--manual-run", help="同日手工运行编号（与 --run-key、--date 一起确定运行通道）")
        if not any("--date" in action.option_strings for action in command._actions):
            command.add_argument("--date", help="运行日期 YYYY-MM-DD（与 --run-key 一起确定运行通道）；省略取当前上海日期")
    guard = sub.add_parser("write-guard", help="同目标写保护：只读查看目标的待核原动作，或在证明原写入方停写后只读回读对账（不发业务写入）")
    guard.add_argument("action", choices=["status", "reconcile", "release-hold", "authorize-manual", "revoke-manual", "show-manual", "project-status"])
    guard.add_argument("--lane", help="authorize-manual：被授权的运行通道（YYYY-MM-DD 或 YYYY-MM-DD@编号）")
    guard.add_argument("--operator", help="authorize-manual：实际操作者姓名")
    guard.add_argument("--reason", help="authorize-manual：原因")
    guard.add_argument("--ttl-minutes", type=int, default=480, help="authorize-manual：有效分钟数（1–1440）")
    guard.add_argument("--allow-action", action="append", default=None, help="authorize-manual：允许的动作（可重复；默认全部）")
    guard.add_argument("--allow-target", action="append", default=None, help="authorize-manual：允许的目标键模式（可重复；默认全部）")
    guard.add_argument("--authorization", help="revoke-manual / show-manual：授权标识")
    guard.add_argument("--business-root", required=True, help="业务根（其下 运行记录/写入保护 存放锁与意图日志）")
    guard.add_argument("--target", action="append", default=[], help="目标键，如 waterline:case-waterline；status 可重复，reconcile 需要恰好一个")
    guard.add_argument("--intent", help="reconcile：待核原动作的意图标识（status 输出中的 action）")
    guard.add_argument("--original-writer", help="reconcile：被证明已停写的原写入方（status 输出中的 writer）；须同时 --parent-stopped 与 --children-stopped")
    guard.add_argument("--parent-stopped", action="store_true", help="已核实原写入进程已停止")
    guard.add_argument("--children-stopped", action="store_true", help="已核实原写入进程的子进程也已停止")
    guard.set_defaults(func=write_guard_command)
    _add_maintenance_option(parser)
    return parser


RETIRED_REPLACEMENT = (
    "案卷不再上传到服务器或飞牛，只保留本地原件与记录；统计数据由飞书维护。"
    "请改用 inventory/ocr/split/compose/validate 整理后执行 local-verify 核验并归档。"
    "历史上传凭证与状态文件仍可只读查看。"
)
RETIRED_COMMANDS = {
    "upload": "旧服务器上传",
    "upload-batch": "旧服务器批量上传",
    "verify": "旧服务器与飞牛核验",
    "verify-existing": "旧服务器既有案卷核验",
    "supplement": "旧服务器补录",
    "supplement-batch": "旧服务器批量补录",
    "init-auth-config": "旧服务器认证配置初始化",
}


def retired_command(args: argparse.Namespace) -> None:
    """Fail before authentication, network access, timing records or any business write."""
    raise RegistryError(f"命令 {args.retired_name} 已退役。{RETIRED_REPLACEMENT}")



def source_facts_validate_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(
        f"{__package__}.source_facts" if __package__ else "source_facts"
    )
    try:
        snapshot = json.loads(Path(args.snapshot).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise RegistryError(f"无法读取来源快照：{error}") from error
    report = module.validate_snapshot(
        snapshot, Path(args.evidence_root) if args.evidence_root else None
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] != "ok":
        raise RegistryError("来源快照绑定有误，未改动输入或水位")


def source_facts_ingest_command(args: argparse.Namespace) -> None:
    """Store validated source observations for one project in the source layer only."""
    module = importlib.import_module(
        f"{__package__}.source_facts" if __package__ else "source_facts"
    )
    work = Path(args.work_dir).resolve()
    enforce_local_workspace_preflight(args, work)
    try:
        snapshot = json.loads(Path(args.snapshot).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise RegistryError(f"无法读取来源快照：{error}") from error
    report = module.validate_snapshot(snapshot, Path(args.evidence_root))
    if report["status"] != "ok":
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise RegistryError("来源快照绑定有误，未写入源事实层")
    store_path = work / module.STORE_FILE
    store = read_json(store_path) if store_path.is_file() else None
    try:
        merged, counts = module.merge_snapshot(store, snapshot, work.name, utc_now())
    except module.SourceFactsConflict as error:
        raise RegistryError(str(error)) from error
    if counts["added"]:
        write_json(store_path, merged)
    print(
        json.dumps(
            {
                "project": work.name,
                **counts,
                "stationActivity": module.station_activity(merged),
                "storePath": str(store_path),
                "manualVerificationTouched": False,
                "cloudWritten": False,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def feishu_source_sync_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(
        f"{__package__}.feishu_source_sync" if __package__ else "feishu_source_sync"
    )
    try:
        report = module.run(
            Path(args.spec),
            execute_flag=args.execute,
            reconcile_flag=args.reconcile,
            cli=args.cli or module.DEFAULT_CLI,
            ledger_dir=Path(args.ledger_dir) if args.ledger_dir else None,
            user_risk_acceptance=Path(args.user_risk_acceptance) if getattr(args, "user_risk_acceptance", None) else None,
        )
    except module.SyncError as error:
        raise RegistryError(f"飞书来源同步已拒绝：{error}") from error
    except module.RuntimeSyncError as error:
        # 3 = 已发起外部调用后失败或结果未知；与 2(外部调用之前即拒绝)分开，便于调用方对账而不是重放
        if error.report is not None:
            print(json.dumps(error.report, ensure_ascii=False, indent=2))
        print(f"ERROR: 飞书来源同步失败或结果未知，已保留证据并封锁目标，未重试：{error}", file=sys.stderr)
        raise SystemExit(3) from error
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if isinstance(report, dict) and report.get("status") == "PARTIAL":
        print("WARNING: 同步结果为 PARTIAL，存在被挡实体(见 blockedEntities)，退出码 4，不代表整体完成", file=sys.stderr)
        raise SystemExit(4)


def feishu_scope_retire_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(
        f"{__package__}.feishu_scope_retire" if __package__ else "feishu_scope_retire"
    )
    sync = importlib.import_module(
        f"{__package__}.feishu_source_sync" if __package__ else "feishu_source_sync"
    )
    try:
        report = module.retire(
            Path(args.plan),
            execute_flag=args.execute,
            cli=args.cli or sync.DEFAULT_CLI,
            ledger_dir=Path(args.ledger_dir) if args.ledger_dir else None,
            log_dir=Path(args.log_dir) if args.log_dir else None,
        )
    except sync.SyncError as error:
        raise RegistryError(f"飞书范围剔除已拒绝（未做任何删除）：{error}") from error
    except sync.RuntimeSyncError as error:
        print(f"ERROR: 飞书范围剔除失败或结果未知，已落账封锁，未重试：{error}", file=sys.stderr)
        raise SystemExit(3) from error
    print(json.dumps(report, ensure_ascii=False, indent=2))


def feishu_source_build_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(
        f"{__package__}.feishu_source_sync" if __package__ else "feishu_source_sync"
    )
    target = {"baseToken": args.base_token, "profile": args.profile, "identity": args.identity}
    try:
        transport = module.LarkCliTransport(args.cli or module.DEFAULT_CLI, args.profile, args.identity)
        report = module.build_basic_specs(
            capture_path=Path(args.capture), capture_sha=args.capture_sha,
            waterline_path=Path(args.waterline),
            v3_path=Path(args.contract_v3), v3_sha=args.contract_v3_sha,
            v9_path=Path(args.contract_v9), v9_sha=args.contract_v9_sha,
            routes_path=Path(args.routes), routes_sha=args.routes_sha,
            target=target, transport=transport, out_dir=Path(args.out_dir), log_root=Path(args.log_root),
            batch_size=args.batch_size,
            ledger_dir=Path(args.ledger_dir) if args.ledger_dir else None,
            user_accepted_releases=Path(args.user_accepted_releases) if args.user_accepted_releases else None,
            record_dates_path=Path(args.record_dates) if args.record_dates else None, record_dates_sha=args.record_dates_sha,
        )
    except module.SyncError as error:
        raise RegistryError(f"基础字段说明生成已拒绝：{error}") from error
    except module.RuntimeSyncError as error:
        print(f"ERROR: fresh 云读取失败，未生成说明：{error}", file=sys.stderr)
        raise SystemExit(3) from error
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] != "OK":
        print("WARNING: 有被挡实体或路由问题(PARTIAL)，其余说明已生成；退出码 4，不代表全部可同步", file=sys.stderr)
        raise SystemExit(4)


def feishu_date_correct_build_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(
        f"{__package__}.feishu_source_sync" if __package__ else "feishu_source_sync"
    )
    target = {"baseToken": args.base_token, "profile": args.profile, "identity": args.identity}
    try:
        transport = module.LarkCliTransport(args.cli or module.DEFAULT_CLI, args.profile, args.identity)
        report = module.build_date_correction_specs(
            plan_path=Path(args.plan), plan_sha=args.plan_sha, waterline_path=Path(args.waterline),
            v3_path=Path(args.contract_v3), v3_sha=args.contract_v3_sha, v9_path=Path(args.contract_v9), v9_sha=args.contract_v9_sha,
            target=target, transport=transport, out_dir=Path(args.out_dir), log_root=Path(args.log_root), batch_size=args.batch_size,
            ledger_dir=Path(args.ledger_dir) if args.ledger_dir else None,
        )
    except module.SyncError as error:
        raise RegistryError(f"日期更正说明生成已拒绝：{error}") from error
    except module.RuntimeSyncError as error:
        print(f"ERROR: fresh 云读取失败，未生成说明：{error}", file=sys.stderr)
        raise SystemExit(3) from error
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] != "OK":
        print("WARNING: 有条目被拒(PARTIAL)，其余说明已生成；退出码 4", file=sys.stderr)
        raise SystemExit(4)


def feishu_field_plan_build_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(
        f"{__package__}.feishu_source_sync" if __package__ else "feishu_source_sync"
    )
    target = {"baseToken": args.base_token, "profile": args.profile, "identity": args.identity}
    try:
        transport = module.LarkCliTransport(args.cli or module.DEFAULT_CLI, args.profile, args.identity)
        report = module.build_field_plan_specs(
            plan_path=Path(args.plan), plan_sha=args.plan_sha, waterline_path=Path(args.waterline), contract_path=Path(args.contract),
            contract_sha=args.contract_sha, target=target, transport=transport, out_dir=Path(args.out_dir), log_root=Path(args.log_root),
            ledger_dir=Path(args.ledger_dir) if args.ledger_dir else None, batch_size=args.batch_size,
        )
    except module.SyncError as error:
        raise RegistryError(f"字段计划说明生成已拒绝：{error}") from error
    except module.RuntimeSyncError as error:
        print(f"ERROR: fresh 云读取失败，未生成说明：{error}", file=sys.stderr)
        raise SystemExit(3) from error
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] != "OK":
        print("WARNING: 有条目被拒(PARTIAL)，其余说明已生成；退出码 4", file=sys.stderr)
        raise SystemExit(4)


def feishu_child_build_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(
        f"{__package__}.feishu_source_sync" if __package__ else "feishu_source_sync"
    )
    target = {"baseToken": args.base_token, "profile": args.profile, "identity": args.identity}
    try:
        transport = module.LarkCliTransport(args.cli or module.DEFAULT_CLI, args.profile, args.identity)
        report = module.build_child_specs(
            waterline_path=Path(args.waterline), v3_path=Path(args.contract_v3), v3_sha=args.contract_v3_sha, target=target, transport=transport,
            out_dir=Path(args.out_dir), log_root=Path(args.log_root), ledger_dir=Path(args.ledger_dir) if args.ledger_dir else None,
            batch_size=args.batch_size, only_projects=frozenset(args.only_project) if args.only_project else None,
        )
    except module.SyncError as error:
        raise RegistryError(f"子行说明生成已拒绝：{error}") from error
    except module.RuntimeSyncError as error:
        print(f"ERROR: fresh 云读取失败，未生成说明：{error}", file=sys.stderr)
        raise SystemExit(3) from error
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] != "OK":
        print("WARNING: 有案卷被挡(PARTIAL)，其余说明已生成；退出码 4", file=sys.stderr)
        raise SystemExit(4)


def nightly_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(f"{__package__}.nightly" if __package__ else "nightly")
    workspace = workspace_api()
    try:
        _config, layout = workspace.resolve_workspace(**workspace_kwargs(args), create_layout=False)
        root = module.runtime_root(layout.root)
        today = module.now_shanghai().date().isoformat()
        manual = args.manual_run or ""
        day = module.lane_key(args.date, manual) if args.date else (module.lane_key(today, manual) if manual else None)
        if args.action == "begin":
            if manual:      # 同日额外一轮：业务日取 --date（缺省今天），记录与证据目录与当天常规运行分开
                result = module.begin(root, trigger=args.trigger, actor=args.actor, evidence_dir=_evidence_dir(args, module.split_run_key(day)[0]),
                                      manual=manual, day=module.split_run_key(day)[0], authorization=args.authorization)
            else:
                result = module.begin(root, trigger=args.trigger, actor=args.actor, evidence_dir=_evidence_dir(args, today), authorization=args.authorization)
            result["observationQueue"] = module.queue_summary(root, today=today)
        elif args.action == "checkpoint":
            result = module.checkpoint(root, day or today, stage=args.stage, status=args.status, case=args.case,
                                       detail=args.detail, ref=args.ref, changed=args.changed, entry=args.entry or "", issue=args.issue,
                                       window=tuple(args.window) if args.window else None)
        elif args.action == "finish":
            result = module.finish(root, day or today, summary=args.summary, evidence_dir=_evidence_dir(args, module.split_run_key(day or today)[0]),
                                   refresh_stats=args.refresh_stats, authorization=args.authorization)
        elif args.action == "status":
            result = module.status(root, day, evidence_dir=_evidence_dir(args, module.split_run_key(day or today)[0]))
            result["observationQueue"] = module.queue_summary(root, today=today)
        elif args.action == "progress":
            seen = {"yes": True, "no": False}.get(args.runner_alive)
            result = module.progress_info(root, day or today, alive=(lambda pid, runner: seen) if seen is not None else module._pid_alive)
        elif args.action == "observe":
            if not args.items or not args.entry:
                raise RegistryError("observe 需要 --items 与 --entry")
            items = json.loads(Path(args.items).read_text(encoding="utf-8"))
            lane_day, lane_id = module.split_run_key(day or today)
            result = module.observe(root, items, observed_on=lane_day, entry=args.entry, lane=lane_id)
        elif args.action == "coverage":
            if not args.report:
                raise RegistryError("coverage 需要 --report")
            result = module.coverage(root, json.loads(Path(args.report).read_text(encoding="utf-8")), day=day or today)
        elif args.action == "bind":
            if not (args.session_id and args.receipt and args.runner_pid):
                raise RegistryError("bind 需要 --session-id、--receipt、--runner-pid")
            result = module.bind(root, day or today, session_id=args.session_id, receipt=args.receipt,
                                 runner_pid=args.runner_pid, runner=args.runner, note=args.note, runner_start=args.runner_start)
        elif args.action == "bind-end":
            if not (args.receipt and args.state and args.date):
                raise RegistryError("bind-end 需要 --date、--receipt、--state")
            result = module.bind_end(root, day, receipt=args.receipt, state=args.state, detail=args.detail, run_key=args.run_key, authorization=args.authorization)
        elif args.action == "executions":
            result = {"today": today, "openExecutions": module.open_executions(root)}
        elif args.action == "timeline":
            result = {"today": today, "runs": module.timeline(root, since=args.date)}
        elif args.action == "report":      # 只读：由本轮自己的回执与证据算出可直接使用的结构化汇报正文（先案数，各案“第 N 案”）
            result = module.report(root, day or today, evidence_dir=_evidence_dir(args, module.split_run_key(day or today)[0]))
        elif args.action == "discover-window":      # 只读：十个发现入口各自今晚应从哪天读起
            result = module.discover_starts(root, day or today)
        elif args.action == "delay-cause":
            if not (args.date and args.detail and args.ref):
                raise RegistryError("delay-cause 需要 --date、--detail（已证实的原因）、--ref（证据位置）")
            result = module.delay_cause(root, day, cause=args.detail, evidence=args.ref)
        else:
            result = {"today": today, "observationsDue": module.due(root, today=module.split_run_key(args.date)[0] if args.date else today)}
    except (module.NightlyError, workspace.WorkspaceStateError, OSError, ValueError) as error:
        raise RegistryError(f"夜间运行：{error}") from error
    print(json.dumps(result, ensure_ascii=False, indent=2))


def _evidence_dir(args: argparse.Namespace, day: str) -> str:
    """当晚回执目录：显式参数优先；环境变量 NIGHT_RUN 只在它属于同一运行日期时采用，避免把别的夜晚的回执算进来。"""
    if args.evidence_dir:
        return args.evidence_dir
    candidate = os.environ.get("NIGHT_RUN", "")
    return candidate if candidate and day.replace("-", "") in Path(candidate).name else ""


def _feishu_read(args: argparse.Namespace, label: str, work) -> dict[str, Any]:
    """只读云的命令共用：建官方 CLI 通道，拒绝与读取失败分开报。"""
    sync = importlib.import_module(f"{__package__}.feishu_source_sync" if __package__ else "feishu_source_sync")
    try:
        return work(sync, sync.LarkCliTransport(args.cli or sync.DEFAULT_CLI, args.profile, args.identity))
    except (sync.SyncError, ValueError) as error:
        raise RegistryError(f"{label}已拒绝：{error}") from error
    except sync.RuntimeSyncError as error:
        print(f"ERROR: {label}：云读取或写入未完成：{error}", file=sys.stderr)
        raise SystemExit(3) from error


def _run_day(args: argparse.Namespace) -> str:
    nightly = importlib.import_module(f"{__package__}.nightly" if __package__ else "nightly")
    return getattr(args, "date", None) or nightly.now_shanghai().date().isoformat()


CLOUD_WRITE_COMMANDS = ("feishu-source-sync", "feishu-scope-retire", "feishu-period", "feishu-exception-register", "feishu-register")


def write_guard_command(args: argparse.Namespace) -> None:
    """``write-guard status`` lists unresolved original actions (read-only); ``reconcile`` closes exactly one after the original writer is
    proven stopped and its recorded effect was read back (never a business write, never a replay)."""
    guard = importlib.import_module(f"{__package__}.write_guard" if __package__ else "write_guard")
    nightly = importlib.import_module(f"{__package__}.nightly" if __package__ else "nightly")
    runtime = Path(args.business_root) / nightly.RUNTIME_DIR
    if args.action == "status":
        print(json.dumps(guard.status(runtime, args.target), ensure_ascii=False, indent=2))
        return
    if args.action == "project-status":
        pending = guard.pending_project_actions(runtime, args.target) if args.target else []
        print(json.dumps({"targets": args.target, "pendingProjectActions": [p.as_dict() for p in pending], "externalCalls": "none"}, ensure_ascii=False, indent=2))
        return
    if args.action == "authorize-manual":
        # r9: closed. A confirmation phrase typed at a terminal is typed just as well by any agent that can run a command (a pty is enough), so it
        # would make the agent the signer of its own authorisation. A person's authorisation is only the trusted host's HostAuthority record.
        raise guard.GuardRefused("MANUAL_SELF_SIGN_CLOSED", "终端键入确认语的自签授权已关闭：任何能跑命令的代理都能自己键入，等于代理自签。T07 人工授权只认宿主出具的 HostAuthority 记录，请经宿主（网关）取得授权记录号后用 --maintenance-authorization / --authorization 出示")
    if args.action in ("revoke-manual", "show-manual"):
        if not args.authorization:
            raise RegistryError(f"{args.action} 需要 --authorization")
        record = guard.revoke_manual_authorization(runtime, args.authorization, by=getattr(args, "operator", None) or "cli") if args.action == "revoke-manual" \
            else guard.load_manual_grant(runtime, args.authorization)
        print(json.dumps({k: record.get(k) for k in ("id", "lane", "operator", "issuedAt", "expiresAt", "revokedAt", "actions", "targets")}, ensure_ascii=False, indent=2))
        return
    if args.action == "release-hold":
        if len(args.target) != 1 or not args.original_writer:
            raise RegistryError("release-hold 需要恰好一个 --target 和 --original-writer（形如 nt/主机名#pid，见拒绝信息）")
        guard.require_maintenance_credential(runtime, "guard.release-hold", [args.target[0]])
        proof = guard.StopProof(args.original_writer, bool(args.parent_stopped), bool(args.children_stopped))
        owner = guard.clear_foreign_hold(runtime, args.target[0], proof)
        print(json.dumps({"target": args.target[0], "released": owner, "externalCalls": "none"}, ensure_ascii=False, indent=2))
        return
    if len(args.target) != 1 or not args.intent:
        raise RegistryError("reconcile 需要恰好一个 --target 和 --intent")
    guard.require_maintenance_credential(runtime, "guard.reconcile", [args.target[0]])
    proof = None
    if args.original_writer:
        proof = guard.StopProof(args.original_writer, bool(args.parent_stopped), bool(args.children_stopped))
    outcome = guard.reconcile(runtime, args.target[0], args.intent, stop=proof)
    print(json.dumps({"target": args.target[0], "intent": args.intent, "outcome": outcome, "externalCalls": "none"}, ensure_ascii=False, indent=2))


def _write_identity(args: argparse.Namespace) -> Any:
    """The execution this command writes as: lane (``--date`` / ``--manual-run``) + ``--run-key``. Commands that name no execution write as
    manual maintenance (no identity); the write guard then refuses them on a lane that has a live bound execution."""
    write_guard = importlib.import_module(f"{__package__}.write_guard" if __package__ else "write_guard")
    nightly = importlib.import_module(f"{__package__}.nightly" if __package__ else "nightly")
    run_key = getattr(args, "run_key", "") or ""
    if getattr(args, "action", "") == "bind-end" and getattr(getattr(args, "func", None), "__name__", "") == "nightly_command":
        # r5: ``bind-end`` presents the key of the execution it ends as a *parameter* (checked inside ``bind_end`` against that very execution),
        # not as the session's writing identity: the identity of a landing is re-checked for a current generation, and an execution that is
        # already finished or paused is exactly what a bind-end closes.
        return write_guard.WriterIdentity(actor=getattr(args, "actor", "") or "cli") if getattr(args, "actor", "") else None
    if not run_key:
        return write_guard.WriterIdentity(actor=getattr(args, "actor", "") or "cli") if getattr(args, "actor", "") else None
    try:
        lane = nightly.lane_key(_run_day(args), getattr(args, "manual_run", None) or "")
    except (nightly.NightlyError, ValueError) as error:
        raise RegistryError(f"运行通道无效，无法确定写入身份：{error}") from error
    return write_guard.WriterIdentity(lane=lane, run_key=run_key, actor=getattr(args, "actor", "") or "")


def feishu_mirror_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(f"{__package__}.feishu_mirror" if __package__ else "feishu_mirror")
    targets: dict[str | None, dict[str, str]] = {None: {"baseToken": args.base_token, "profile": args.profile, "identity": args.identity}}
    if args.maintenance_base_token:
        targets["maintenanceBase"] = {"baseToken": args.maintenance_base_token, "profile": args.profile, "identity": args.identity}
    nightly = importlib.import_module(f"{__package__}.nightly" if __package__ else "nightly")
    if args.tag == "pre":
        _refuse_pre_after_writes(args, module, nightly, targets)
    report = _feishu_read(args, "飞书镜像", lambda sync, transport: module.mirror(
        contract_path=Path(args.contract), contract_sha=args.contract_sha, sections=list(targets), targets=targets, transport=transport,
        business_root=Path(args.business_root), ledger_dir=Path(args.ledger_dir), day=_run_day(args), tag=args.tag, run_key=args.run_key,
        lane=nightly.lane_key(_run_day(args), args.manual_run or "")))
    if args.tag != "day":
        nightly = importlib.import_module(f"{__package__}.nightly" if __package__ else "nightly")
        report["runRecord"] = nightly.record_snapshot(Path(args.business_root) / nightly.RUNTIME_DIR, nightly.lane_key(_run_day(args), args.manual_run or ""), tag=args.tag,
                                                      run_key=args.run_key, files={t["table"]: {"file": t["snapshotFile"], "sha256": t["snapshotSha256"]}
                                                                                    for t in report["tables"]}, contract_sha=args.contract_sha if args.tag == "pre" else "")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] != "OK":
        print("WARNING: 来源事实被改动或有读不清的行(ATTENTION)；退出码 4", file=sys.stderr)
        raise SystemExit(4)


def _refuse_pre_after_writes(args: argparse.Namespace, module: Any, nightly: Any, targets: dict[str | None, dict[str, str]]) -> None:
    """A write-before snapshot is only valid if taken before this execution wrote anything. Finishing a cut-short ``pre`` (tables already
    kept are reused untouched) is fine until writes are evidenced; after that the missing tables must not be taken now: the original
    evidence is kept in the run record and the run key is not completed (the existing takeover is a new bound execution, a new key)."""
    names = module.expected_tables(Path(args.contract), args.contract_sha, list(targets), targets)
    have = module.pre_files(Path(args.business_root), _run_day(args), args.run_key, names)
    if all(have.values()):
        return
    runtime = Path(args.business_root) / nightly.RUNTIME_DIR
    lane = nightly.lane_key(_run_day(args), args.manual_run or "")
    evidence = nightly.write_evidence(runtime, lane, args.run_key)
    if not evidence["events"]:
        return
    kept = {name: str(module._run_snapshot(Path(args.business_root) / "运行记录" / module.MIRROR_DIR, _run_day(args), name, "pre", args.run_key)) for name, ok in have.items() if ok}
    nightly.record_pre_incomplete(runtime, lane, run_key=args.run_key, files=kept, reason="本次执行的写前快照不完整，而账本已有本次执行绑定后的写入证据，不能事后补取", evidence=evidence)
    missing = [name for name, ok in have.items() if not ok]
    raise RegistryError(f"飞书镜像已拒绝：运行键 {args.run_key} 的写前快照缺 {missing}，且账本已有该执行绑定后的写入证据（{evidence['events']} 条），不能事后补取；"
                        "原快照与证据已记入运行记录，不覆盖；需要安全接管（新绑定执行取新运行键）")


def feishu_pre_gate_command(args: argparse.Namespace) -> None:
    """Read-only: may this execution change Feishu now? Needs the real data root, this lane's latest unfinished execution (an old explicit
    run key or an ended / taken-over execution is refused) and its complete, confirmed write-before snapshot of the current contract.
    ``--execution-only`` is the light re-check right before an actual execute is sent; ``--stamp-recount`` also asks whether the newest
    recount of this night is still valid for the monthly stamp (no cloud write of any kind after it)."""
    module = importlib.import_module(f"{__package__}.feishu_mirror" if __package__ else "feishu_mirror")
    nightly = importlib.import_module(f"{__package__}.nightly" if __package__ else "nightly")
    sync = importlib.import_module(f"{__package__}.feishu_source_sync" if __package__ else "feishu_source_sync")
    targets: dict[str | None, dict[str, str]] = {None: {"baseToken": args.base_token}}
    if args.maintenance_base_token:
        targets["maintenanceBase"] = {"baseToken": args.maintenance_base_token}
    lane = nightly.lane_key(_run_day(args), args.manual_run or "")
    root = Path(args.business_root)
    run = nightly._load(nightly._run_dir(root / nightly.RUNTIME_DIR, lane) / "run.json", None)
    reasons: list[str] = []
    try:
        inside = Path(args.contract).resolve().is_relative_to((root / nightly.RUNTIME_DIR / "字段合同").resolve())
    except (OSError, ValueError):
        inside = False
    if not inside:
        reasons.append("字段合同不在本次业务根的 运行记录/字段合同 下（不是真实资料根）")
    execution = nightly.execution_status(run, lane, args.run_key)
    reasons += execution["reasons"]
    report: dict[str, Any] = {"schema": "FeishuPreSnapshotGateV1", "day": _run_day(args), "runKey": args.run_key, "lane": lane, "execution": execution,
                              "externalCalls": "none", "reasons": reasons, "status": "OK" if not reasons else "INCOMPLETE"}
    if not args.execution_only and not reasons:
        registered = (((run or {}).get("mirrorSnapshots") or {}).get("pre") or {}).get(args.run_key)
        try:
            report = {**module.pre_gate(contract_path=Path(args.contract), contract_sha=args.contract_sha, sections=list(targets), targets=targets,
                                        business_root=root, day=_run_day(args), run_key=args.run_key, registered=registered), "lane": lane, "execution": execution}
        except (sync.SyncError, ValueError, OSError) as error:
            raise RegistryError(f"写前快照检查已拒绝：{error}") from error
        incomplete = ((((run or {}).get("mirrorSnapshots") or {}).get("preIncomplete")) or {}).get(args.run_key)
        if incomplete:
            report = {**report, "status": "INCOMPLETE", "reasons": [*report["reasons"], "运行记录已保存本执行写前快照不完整的原证据，需安全接管（新绑定执行取新运行键）"]}
    if args.stamp_recount and report["status"] == "OK":
        recount = nightly.recount_status(root, Path(args.stamp_recount), run_key=args.run_key, contract_sha=args.contract_sha)
        report = {**report, "recount": recount}
        if not recount["ok"]:
            report = {**report, "status": "INCOMPLETE", "reasons": [*report["reasons"], *recount["reasons"]]}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] != "OK":
        print("ERROR: 本次执行现在不得写飞书（写前快照不完整、运行键不是本通道最近未结的执行，或复算已失效）：本地归档和只读对账可继续", file=sys.stderr)
        raise SystemExit(2)


def feishu_recount_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(f"{__package__}.feishu_mirror" if __package__ else "feishu_mirror")
    report = _feishu_read(args, "统计对账", lambda sync, transport: module.recount(
        contract_path=Path(args.contract), contract_sha=args.contract_sha,
        target={"baseToken": args.base_token, "profile": args.profile, "identity": args.identity}, transport=transport))
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report.get("diffs"):
        print("WARNING: 飞书公式列与独立重算不一致；退出码 4", file=sys.stderr)
        raise SystemExit(4)


def feishu_period_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(f"{__package__}.feishu_period" if __package__ else "feishu_period")
    sync = importlib.import_module(f"{__package__}.feishu_source_sync" if __package__ else "feishu_source_sync")
    contract = sync.load_contract(Path(args.contract), args.contract_sha)
    if contract["baseId"] != args.base_token:
        raise RegistryError("月度统计行已拒绝：目标 Base 与合同不一致")
    today = date.fromisoformat(args.date) if args.date else module.today_shanghai()
    if args.reconcile:
        if not args.intent_id or args.execute or args.stamp:
            raise RegistryError("月度统计行已拒绝：--reconcile 只与 --intent-id 同用，不与 --execute/--stamp 同用")
        try:
            report = _feishu_read(args, "月度统计行对账", lambda sync_, transport: module.reconcile(
                contract=contract, base=args.base_token, transport=transport, business_root=Path(args.business_root), intent_id=args.intent_id,
                now=datetime.now(module.SHANGHAI), min_quiet_seconds=args.min_quiet_seconds))
        except module.PeriodError as error:
            raise RegistryError(f"月度统计行对账已拒绝：{error}") from error
        if args.out:
            Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
        if report.get("status") not in ("NOT_APPLIED_PROVEN", "APPLIED_PROVEN", "READBACK_OK", "ALREADY_RECONCILED", "NOT_BLOCKED"):
            raise SystemExit(4)
        return
    try:
        report = _feishu_read(args, "月度统计行", lambda sync_, transport: module.run(
            contract=contract, base=args.base_token, transport=transport, business_root=Path(args.business_root), today=today,
            now=datetime.now(module.SHANGHAI), execute=args.execute, do_stamp=args.stamp, first_month=args.first_month))
    except module.PeriodError as error:
        raise RegistryError(f"月度统计行已拒绝：{error}") from error
    except module.PeriodRuntimeError as error:
        print(f"ERROR: 月度统计行：{error}", file=sys.stderr)
        raise SystemExit(3) from error
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    if report.get("status") != "OK":
        print("WARNING: 月度统计行有冲突、重复键、读回问题或未执行；退出码 4", file=sys.stderr)
        raise SystemExit(4)


def feishu_exception_register_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(f"{__package__}.feishu_exceptions" if __package__ else "feishu_exceptions")
    try:
        registry = module.load_registry(Path(args.registry), args.registry_sha, args.base_token)
        if args.reconcile:
            if not args.intent_id or args.execute:
                raise RegistryError("异常登记对账已拒绝：--reconcile 只与 --intent-id 同用，不与 --execute 同用")
            report = _feishu_read(args, "异常登记对账", lambda sync_, transport: module.reconcile(
                registry=registry, base=args.base_token, transport=transport, business_root=Path(args.business_root), intent_id=args.intent_id,
                min_quiet_seconds=args.min_quiet_seconds))
            print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
            if report.get("status") not in ("NOT_APPLIED_PROVEN", "APPLIED_PROVEN", "ALREADY_RECONCILED", "NOT_BLOCKED"):
                raise SystemExit(4)
            return
        if not args.entries:
            raise RegistryError("异常登记已拒绝：需要 --entries")
        entries = module.load_entries(Path(args.entries))
        report = _feishu_read(args, "异常登记", lambda sync_, transport: module.run(
            registry=registry, entries=entries, base=args.base_token, transport=transport, business_root=Path(args.business_root), execute=args.execute))
    except module.ExceptionError as error:
        raise RegistryError(f"异常登记已拒绝：{error}") from error
    except module.ExceptionRuntimeError as error:
        print(f"ERROR: 异常登记：{error}", file=sys.stderr)
        raise SystemExit(3) from error
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    if report.get("status") != "OK":
        print("WARNING: 异常登记有无效条目、重复键、被封锁键或读回问题；退出码 4", file=sys.stderr)
        raise SystemExit(4)


def feishu_case_find_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(f"{__package__}.name_search" if __package__ else "name_search")
    report = _feishu_read(args, "案卷检索", lambda sync, transport: module.find_cases(
        contract_path=Path(args.contract), contract_sha=args.contract_sha,
        target={"baseToken": args.base_token, "profile": args.profile, "identity": args.identity}, transport=transport, query=args.name))
    print(json.dumps(report, ensure_ascii=False, indent=2))


def feishu_register_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(f"{__package__}.feishu_register" if __package__ else "feishu_register")
    target = {"baseToken": args.base_token, "profile": args.profile, "identity": args.identity}
    common = dict(contract_path=Path(args.contract), contract_sha=args.contract_sha, target=target)
    if args.create_batch:
        if args.kind != "enterprises":
            raise RegistryError("--create-batch 只用于 enterprises")
        report = _feishu_read(args, "企业登记", lambda sync, transport: module.create_enterprises(
            batch_dir=Path(args.create_batch), transport=transport, retry_not_found=args.retry_not_found, **common))
    else:
        if not args.list or not args.list_sha:
            raise RegistryError("需要 --list 与 --list-sha")
        plan = {"enterprises": module.plan_enterprises, "online-sales": module.plan_online_sales, "labels": module.plan_label_list}[args.kind]
        report = _feishu_read(args, "主动登记", lambda sync, transport: plan(
            list_path=Path(args.list), list_sha=args.list_sha, transport=transport, business_root=Path(args.business_root), day=_run_day(args), **common))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report.get("status") not in (None, "OK"):
        raise SystemExit(4)


def register_report_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(f"{__package__}.register_report" if __package__ else "register_report")
    try:
        result = module.export_workbook(spec_path=Path(args.spec), out_path=Path(args.out))
    except module.ReportError as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False, indent=2))


def feishu_quantity_plan_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(f"{__package__}.record_quantities" if __package__ else "record_quantities")
    fields = [module.PRODUCT_KEY, module.F_NAME, module.F_METHOD, module.F_TEXT, module.F_VALUE, module.F_UNIT, module.F_MEANING]
    report = _feishu_read(args, "产品数量计划", lambda sync, transport: module.build_plan(
        evidence_path=Path(args.evidence), evidence_sha=args.evidence_sha,
        cloud_rows=transport.list_rows(args.base_token, args.table_id, fields), out_dir=Path(args.out_dir)))
    print(json.dumps({k: v for k, v in report.items() if k != "missing"}, ensure_ascii=False, indent=2))


def feishu_chain_plan_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(f"{__package__}.product_chain_plan" if __package__ else "product_chain_plan")
    ws_module = importlib.import_module(f"{__package__}.workspace_state" if __package__ else "workspace_state")
    sync = importlib.import_module(f"{__package__}.feishu_source_sync" if __package__ else "feishu_source_sync")
    contract = sync.load_contract(Path(args.contract), args.contract_sha)
    if contract["baseId"] != args.base_token:
        raise RegistryError("同产品链计划已拒绝：目标 Base 与合同不一致")
    table = contract["tables"][module.PRODUCT_TABLE]
    link_id = next((f["fieldId"] for f in table["fields"] if f["name"] == module.LINK_NAME), None)
    if link_id is None:
        raise RegistryError(f"同产品链计划已拒绝：合同里产品明细没有“{module.LINK_NAME}”")
    waterline = Path(args.waterline)
    root = waterline.parent
    layout = ws_module.BusinessLayout.from_root(root)
    cases = json.loads(waterline.read_text(encoding="utf-8")).get("cases", {})
    chains, held = module.local_chains(layout, cases, root)
    report = _feishu_read(args, "同产品链计划", lambda sync_, transport: module.build_plan(
        chains=chains, cloud_rows=transport.list_rows(args.base_token, table["tableId"], [module.PRODUCT_KEY, module.PRODUCT_NAME, link_id]),
        link_field_id=link_id, observed_at=sync_.now(), out_dir=Path(args.out_dir)))
    report["manifestHeld"] = held
    print(json.dumps({k: v for k, v in report.items() if k != "held"}, ensure_ascii=False, indent=2))


def feishu_calibrate_plan_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(f"{__package__}.feishu_calibrate" if __package__ else "feishu_calibrate")
    target = {"baseToken": args.base_token, "profile": args.profile, "identity": args.identity}
    report = _feishu_read(args, "监督事实校准计划", lambda sync, transport: module.build_calibration_plan(
        waterline_path=Path(args.waterline), contract_path=Path(args.contract), contract_sha=args.contract_sha, target=target, transport=transport,
        out_dir=Path(args.out_dir), ledger_dir=Path(args.ledger_dir), scope_from=args.scope_from,
        only_projects=frozenset(args.project) if args.project else None,
        resolutions_path=Path(args.resolutions) if args.resolutions else None,
        correct_facts=args.correct_facts, max_corrections=args.max_corrections,
        form_evidence_path=Path(args.form_evidence) if args.form_evidence else None,
        visual_evidence_path=Path(args.visual_evidence) if args.visual_evidence else None))
    print(json.dumps({k: v for k, v in report.items() if k not in ("writes", "differences", "resolved", "casesLeftAlone")}, ensure_ascii=False, indent=2))


def _feishu_plan_build(args: argparse.Namespace, label: str, build) -> None:
    sync = importlib.import_module(f"{__package__}.feishu_source_sync" if __package__ else "feishu_source_sync")
    plans = importlib.import_module(f"{__package__}.feishu_plans" if __package__ else "feishu_plans")
    target = {"baseToken": args.base_token, "profile": args.profile, "identity": args.identity}
    try:
        transport = sync.LarkCliTransport(args.cli or sync.DEFAULT_CLI, args.profile, args.identity)
        report = build(plans, target, transport)
    except sync.SyncError as error:
        raise RegistryError(f"{label}说明生成已拒绝：{error}") from error
    except sync.RuntimeSyncError as error:
        print(f"ERROR: fresh 云读取失败，未生成说明：{error}", file=sys.stderr)
        raise SystemExit(3) from error
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] != "OK":
        print("WARNING: 有条目被挡或有冲突(PARTIAL)，其余说明已生成；退出码 4", file=sys.stderr)
        raise SystemExit(4)


def feishu_label_initial_build_command(args: argparse.Namespace) -> None:
    _feishu_plan_build(args, "标签初值", lambda plans, target, transport: plans.build_label_initial_specs(
        contract_path=Path(args.contract), contract_sha=args.contract_sha, section=args.section, table_name=args.table, target=target,
        transport=transport, out_dir=Path(args.out_dir), log_root=Path(args.log_root), ledger_dir=Path(args.ledger_dir),
        source_ref=args.source_ref, batch_size=args.batch_size, only_keys=frozenset(args.only_key) if args.only_key else None,
        fresh_fields=frozenset(args.fresh_field) if args.fresh_field else frozenset()))


def feishu_delegated_build_command(args: argparse.Namespace) -> None:
    _feishu_plan_build(args, "代录", lambda plans, target, transport: plans.build_delegated_specs(
        plan_path=Path(args.plan), plan_sha=args.plan_sha, contract_path=Path(args.contract), contract_sha=args.contract_sha, target=target,
        transport=transport, out_dir=Path(args.out_dir), log_root=Path(args.log_root), ledger_dir=Path(args.ledger_dir), batch_size=args.batch_size,
        authorization_path=Path(args.authorization) if args.authorization else None, authorization_sha=args.authorization_sha))


def feishu_label_evidence_build_command(args: argparse.Namespace) -> None:
    _feishu_plan_build(args, "证据标签", lambda plans, target, transport: plans.build_label_evidence_specs(
        plan_path=Path(args.plan), plan_sha=args.plan_sha, contract_path=Path(args.contract), contract_sha=args.contract_sha, target=target,
        transport=transport, out_dir=Path(args.out_dir), log_root=Path(args.log_root), ledger_dir=Path(args.ledger_dir), batch_size=args.batch_size))


def feishu_ledger_migrate_command(args: argparse.Namespace) -> None:
    sync = importlib.import_module(f"{__package__}.feishu_source_sync" if __package__ else "feishu_source_sync")
    try:
        report = sync.migrate_ledger(Path(args.source), apply=args.apply)
    except sync.SyncError as error:
        raise RegistryError(f"账根迁移已拒绝：{error}") from error
    print(json.dumps(report, ensure_ascii=False, indent=2))


def fields_validate_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(
        f"{__package__}.field_validation" if __package__ else "field_validation"
    )
    try:
        cases = module.load_cases(Path(args.extractions))
    except (OSError, ValueError) as error:
        raise RegistryError(f"无法读取抽取文件：{error}") from error
    image_dir = Path(args.image_dir) if args.image_dir else None
    report = module.validate_cases(cases, image_dir)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["status"] != "ok":
        raise RegistryError("字段校验发现错误，详见输出的 errors")


def local_verify_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(
        f"{__package__}.local_completion" if __package__ else "local_completion"
    )
    workspace = workspace_api()
    try:
        _config, layout = workspace.resolve_workspace(**workspace_kwargs(args), create_layout=False)
        project = args.project
        if not PROJECT_NO.fullmatch(project):
            raise RegistryError("项目编号格式不合法")
        existing = (workspace.load_waterline(layout).get("cases") or {}).get(project) or {}
        if args.check_only and module.local_validity.is_local_completion(existing):
            reasons = module.local_validity.validate_local_completion(layout, project, existing)
            result = {
                "status": "NEEDS_REVIEW" if reasons else "ALREADY_COMPLETED",
                "projectNo": project,
                "reasons": reasons,
                "wrote": False,
            }
        elif args.check_only:
            proof = module.build_verification(sys.modules[__name__], layout, project)
            result: dict[str, Any] = {
                "status": "CHECK_ONLY",
                "projectNo": project,
                "files": len(proof["files"]),
                "manifestSha256": proof["manifestSha256"],
                "packageSha256": proof["packageSha256"],
                "wrote": False,
            }
        else:
            result = module.verify_and_archive(
                sys.modules[__name__], layout, project, archive=not args.no_archive
            )
    except workspace.WorkspaceStateError as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))
    if result.get("status") == "NEEDS_REVIEW":
        raise RegistryError("本地完成需复核，已保留全部证据且未改动任何文件")


def scan_candidates_command(args: argparse.Namespace) -> None:
    """只读：初查记录(扫描件/文字层)的识别候选，RecognitionCandidatesV1。候选须人工确认，不写任何业务数据、不上云、不调模型。"""
    module = importlib.import_module(f"{__package__}.scan_candidates" if __package__ else "scan_candidates")
    paths = [Path(item) for item in (args.pdf or [])]
    if args.project:
        workspace = workspace_api()
        try:
            _config, layout = workspace.resolve_workspace(**workspace_kwargs(args), create_layout=False)
            if not PROJECT_NO.fullmatch(args.project):
                raise RegistryError("项目编号格式不合法")
            case = (workspace.load_waterline(layout).get("cases") or {}).get(args.project) or {}
            completions = (case.get("history") or {}).get("completions") or []
            if not completions:
                raise RegistryError("该案没有已归档的清单代际，请用 --pdf 指定文件")
            generation_dir = layout.history_workspaces / f"{args.project}-{completions[-1]['generation']}"
            manifest = json.loads((generation_dir / "manifest.json").read_text(encoding="utf-8"))
        except workspace.WorkspaceStateError as error:
            raise RegistryError(str(error)) from error
        record, why = module.initial_record_path(manifest, generation_dir)
        if record is None:
            raise RegistryError(why or "找不到初查记录")
        paths.append(record)
    if not paths:
        raise RegistryError("需要 --pdf 或 --project")
    cache_dir, work_dir = Path(args.cache_dir), Path(args.work_dir)
    items = [module.recognize_cached(path, cache_dir, work_dir) for path in paths]
    result = {"schema": module.SCHEMA, "parser": module.VERSION, "readOnly": True, "items": items}
    text = json.dumps(result, ensure_ascii=False, indent=1)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(json.dumps({"schema": module.SCHEMA, "parser": module.VERSION, "items": [{"file": i.get("file"), "sha256": i.get("sha256"), "route": i.get("route"), "status": i["status"], "accepted": i.get("acceptedCandidates", []), "needsReview": i.get("needsReview", []), "reused": bool(i.get("reused"))} for i in items], "out": args.out}, ensure_ascii=False))


def confirm_documents_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(
        f"{__package__}.local_completion" if __package__ else "local_completion"
    )
    workspace = workspace_api()
    try:
        _config, layout = workspace.resolve_workspace(**workspace_kwargs(args), create_layout=False)
        project = args.project
        if not PROJECT_NO.fullmatch(project):
            raise RegistryError("项目编号格式不合法")
        confirmation = read_json(Path(args.confirmation))
        document = module.build_confirmed_documents(sys.modules[__name__], layout, project, confirmation)
        result: dict[str, Any] = {
            "status": "CHECK_ONLY" if args.check_only else "CONFIRMED",
            "projectNo": project,
            "items": len(document["items"]),
            "held": len(document["held"]),
            "contentListSha256": document["contentListSha256"],
            "caseLevelVerified": False,
            "wrote": False,
        }
        if not args.check_only:
            path, status = module.write_confirmed_documents(sys.modules[__name__], layout, project, document)
            result.update(file=str(path), write=status, wrote=status != "REUSED")
    except workspace.WorkspaceStateError as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def archive_document_subset_command(args: argparse.Namespace) -> None:
    module = importlib.import_module(
        f"{__package__}.local_completion" if __package__ else "local_completion"
    )
    workspace = workspace_api()
    try:
        _config, layout = workspace.resolve_workspace(**workspace_kwargs(args), create_layout=False)
        project = args.project
        if not PROJECT_NO.fullmatch(project):
            raise RegistryError("项目编号格式不合法")
        confirmed_file = layout.work_case_dir(project) / module.CONFIRMED_NAME
        if not confirmed_file.is_file():
            raise RegistryError("没有 confirmed-documents.json，请先执行 confirm-documents")
        confirmed = read_json(confirmed_file)
        result = workspace.archive_document_subset(
            layout, project, confirmed=confirmed, confirmed_file=confirmed_file, check_only=args.check_only
        )
    except workspace.WorkspaceStateError as error:
        raise RegistryError(str(error)) from error
    print(json.dumps(result, ensure_ascii=False))


def record_command_timing(
    args: argparse.Namespace, started_at: str, duration: float, outcome: str
) -> None:
    """Diagnostics only for commands that already mutate their explicit local scope.

    Queries, offline validation/dry-runs and planning commands never write timing files.
    Missing end-of-command workspaces (e.g. already archived) are not recreated.
    """
    command = args.command
    if getattr(args, "retired", False) or command not in {
        "inventory",
        "ocr",
        "split",
        "compose",
        "normalize-images",
        "normalize-office",
        "source",
    }:
        return
    if getattr(args, "dry_run", False) or getattr(args, "plan", False) is True:
        return
    category = "processing"
    operation = command
    if command == "source":
        subcommand = args.source_command
        if subcommand in {"tail-cursor", "scan-plan"} or not getattr(args, "batch_id", None):
            return
        layout = resolve_source_layout(args)
        directory = layout.batch_dir(args.batch_id)
        if not (directory / "browser-capture.json").is_file():
            return
        scope_key = f"batch:{args.batch_id}"
        operation += "/" + subcommand
        category = "networkWait" if subcommand == "await-download" else "processing"
    else:
        raw_work = getattr(args, "work_dir", None)
        if not raw_work:
            manifest_path = getattr(args, "manifest", None)
            if not manifest_path:
                return
            raw_work = str(Path(manifest_path).resolve().parent)
        directory = Path(raw_work).resolve()
        resolved = resolve_local_case_workspace(args, directory)
        if resolved is None or not directory.is_dir():
            return
        _workspace, layout, project = resolved
        scope_key = f"project:{project}"
        if command in {"upload", "verify", "supplement"}:
            category = "unclassified"  # Total duration cannot distinguish network from processing.
    record_timing(
        directory,
        layout.root,
        scope_key=scope_key,
        operation=operation,
        category=category,
        started_at=started_at,
        duration=duration,
        outcome=outcome,
    )


def retired_name(raw: list[str]) -> str | None:
    """Recognize retired commands before argparse so legacy flags cannot cause side effects."""
    if raw and raw[0] in RETIRED_COMMANDS:
        return raw[0]
    if len(raw) >= 2 and raw[0] == "ledger" and raw[1] == "reconcile":
        return "ledger reconcile"
    return None


ORGANIZATION_STAGES = ("inventory_command", "ocr_command", "split_command", "normalize_images_command", "normalize_office_command", "compose_command",
                       "source_facts_ingest_command")


def _organization_guard(args: argparse.Namespace, write_guard: Any) -> Any:
    """r8: the organisation stages of one case (inventory, OCR, split, normalise, compose, source facts) write into its work folder and move its
    state in the waterline. In the configured workspace each runs as one guarded write on ``case:<项目号>`` - a bound execution or a maintenance
    authorisation is needed before the first file, and the waterline writes inside it are covered by the same authorisation."""
    if getattr(getattr(args, "func", None), "__name__", "") not in ORGANIZATION_STAGES or not getattr(args, "workspace_required", False) or not getattr(args, "work_dir", None):
        return contextlib.nullcontext()
    try:
        resolved = resolve_local_case_workspace(args, Path(args.work_dir).resolve())
    except RegistryError:
        return contextlib.nullcontext()                      # the stage reports its own unresolvable workspace before it writes
    if resolved is None:
        return contextlib.nullcontext()
    _workspace, layout, project = resolved
    return write_guard.guarded(Path(layout.root) / "运行记录", [write_guard.target_key("case", project)],
                               action=f"organize.{args.command}:{os.urandom(6).hex()}")


def main(argv: list[str] | None = None) -> int:
    configure_utf8()
    raw = list(sys.argv[1:] if argv is None else argv)
    legacy = retired_name(raw)
    if legacy is not None:
        print(f"ERROR: 命令 {legacy} 已退役。{RETIRED_REPLACEMENT}", file=sys.stderr)
        return 2
    args = build_parser().parse_args(argv)
    started_at, started = utc_now(), time.monotonic()
    outcome = "FAILED"
    write_guard = importlib.import_module(f"{__package__}.write_guard" if __package__ else "write_guard")
    try:
        with write_guard.session(_write_identity(args)), write_guard.authorized(getattr(args, "maintenance_authorization", None)), _organization_guard(args, write_guard):
            args.func(args)
        outcome = "COMPLETED"
    except write_guard.GuardRefused as error:
        outcome = "REFUSED"
        print(f"ERROR: 写入保护拒绝（{error.code}）：{error.message or error}；未发生写入或原动作效果待核，先只读回读再处理，不重放", file=sys.stderr)
        return 5
    except RegistryError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        outcome = "CANCELLED"
        print("已中断；已确认的进度保留，未完成操作未自动重试", file=sys.stderr)
        return 130
    finally:
        try:
            if outcome != "REFUSED":                      # r8: a refused command wrote nothing - not even its timing record
                record_command_timing(args, started_at, time.monotonic() - started, outcome)
        except (RegistryError, ReportingError, OSError, ValueError):
            print("计时记录未保存；业务结果未回滚，历史缺失耗时仍为未知", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

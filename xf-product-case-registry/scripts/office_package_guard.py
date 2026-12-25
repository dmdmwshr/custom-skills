"""只读识别可作为案卷原件保留的非宏 DOCX 和常规 XLSX 工作簿；不展开或执行内部部件。

扩展名、OPC 内容类型和关系、Word 主文档必须共同成立。识别范围为常见
Word XML 部件及实际图片；宏、嵌入包/OLE/控件、外部加载和未知二进制均拒绝。
路径和流接口共用同一检查，流检查结束后恢复原读指针。
XLSX 沿用同一套包结构、路径、压缩比、加密/链接、宏与嵌入对象、外部加载、嵌套 ZIP 限制，只认工作簿主部件、常见工作表/样式/共享字符串/
主题/文档属性/批注/表/绘图部件和实际图片；其余（宏、外部链接、图表、数据透视、OLE、控件、未知二进制）一律拒绝。
旧格式 .xls/.doc/.ppt（OLE2）不展开，仅在外层嵌套 ZIP 判定中认可其自带的主题 ZIP 片段，其余 ZIP 形态照旧拒绝。
"""

from __future__ import annotations

import contextvars
import io
import math
import re
import stat
import unicodedata
import zipfile
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

MAX_DOCX_ENTRIES = 500
MAX_DOCX_PART_BYTES = 512 * 1024 * 1024
MAX_DOCX_TOTAL_BYTES = 2 * 1024 * 1024 * 1024
MAX_DOCX_RATIO = 200.0
MAX_XML_BYTES = 8 * 1024 * 1024
MAX_XML_NODES = 100_000
MAX_XML_DEPTH = 128
CONTENT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
REL_CONTENT_TYPE = "application/vnd.openxmlformats-package.relationships+xml"
MAIN_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
)
WORD_NAMESPACES = {
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "http://purl.oclc.org/ooxml/wordprocessingml/main",
}
OFFICE_REL_PREFIXES = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/",
    "http://purl.oclc.org/ooxml/officeDocument/relationships/",
)
PASSIVE_REL_NAMES = {
    "officeDocument",
    "extended-properties",
    "custom-properties",
    "image",
    "theme",
    "settings",
    "webSettings",
    "fontTable",
    "styles",
    "numbering",
    "comments",
    "header",
    "footer",
    "footnotes",
    "endnotes",
    "glossaryDocument",
    "customXml",
    "customXmlProps",
    "hyperlink",
}
PASSIVE_REL_TYPES = {
    prefix + name for prefix in OFFICE_REL_PREFIXES for name in PASSIVE_REL_NAMES
} | {
    "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties",
    "http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail",
}
MAIN_REL_TYPES = {prefix + "officeDocument" for prefix in OFFICE_REL_PREFIXES}
# Word“嵌入字体”：仅 word/fonts/*.odttf、内容类型 obfuscatedFont，并由 word/fontTable.xml 的 font 关系 + embed*/fontKey 精确引用。
OBFUSCATED_FONT_TYPE = "application/vnd.openxmlformats-officedocument.obfuscatedFont"
FONT_REL_TYPES = {prefix + "font" for prefix in OFFICE_REL_PREFIXES}
FONT_TABLE_PART = "word/fontTable.xml"
FONT_PART_DIR = "word/fonts"
EMBED_FONT_NAMES = {"embedRegular", "embedBold", "embedItalic", "embedBoldItalic"}
RELATIONSHIP_ID_NAMESPACES = {
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "http://purl.oclc.org/ooxml/officeDocument/relationships",
}
FONT_KEY = re.compile(r"^\{[0-9A-Fa-f]{8}-(?:[0-9A-Fa-f]{4}-){3}[0-9A-Fa-f]{12}\}$")
SFNT_SIGNATURES = {b"\x00\x01\x00\x00", b"true", b"OTTO"}
MAX_FONT_TABLES = 128
HEAD_MAGIC = 0x5F0F3CF5
HYPERLINK_REL_TYPES = {prefix + "hyperlink" for prefix in OFFICE_REL_PREFIXES}
XML_CONTENT_TYPES = {
    "application/xml",
    "text/xml",
    MAIN_CONTENT_TYPE,
    REL_CONTENT_TYPE,
    "application/vnd.openxmlformats-package.core-properties+xml",
    "application/vnd.openxmlformats-officedocument.extended-properties+xml",
    "application/vnd.openxmlformats-officedocument.custom-properties+xml",
    "application/vnd.openxmlformats-officedocument.customXmlProperties+xml",
    "application/vnd.openxmlformats-officedocument.theme+xml",
    *(
        "application/vnd.openxmlformats-officedocument.wordprocessingml." + part + "+xml"
        for part in (
            "styles",
            "numbering",
            "comments",
            "settings",
            "webSettings",
            "fontTable",
            "header",
            "footer",
            "footnotes",
            "endnotes",
            "document.glossary",
        )
    ),
}
IMAGE_TYPES = {
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}
DEVICE_NAMES = {"CON", "PRN", "AUX", "NUL"} | {
    f"{prefix}{number}" for prefix in ("COM", "LPT") for number in range(1, 10)
}


class OfficePackageError(ValueError):
    """文档不属于当前允许的安全 DOCX/XLSX 结构。"""


_LABEL: contextvars.ContextVar[str] = contextvars.ContextVar("office_package_label", default="DOCX")


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise OfficePackageError(message.replace("DOCX", _LABEL.get()))


SHEET_MAIN_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
SHEET_NAMESPACES = {
    "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "http://purl.oclc.org/ooxml/spreadsheetml/main",
}
XLSX_XML_CONTENT_TYPES = {
    "application/xml",
    "text/xml",
    SHEET_MAIN_CONTENT_TYPE,
    REL_CONTENT_TYPE,
    "application/vnd.openxmlformats-package.core-properties+xml",
    "application/vnd.openxmlformats-officedocument.extended-properties+xml",
    "application/vnd.openxmlformats-officedocument.custom-properties+xml",
    "application/vnd.openxmlformats-officedocument.theme+xml",
    "application/vnd.openxmlformats-officedocument.drawing+xml",
    *(
        "application/vnd.openxmlformats-officedocument.spreadsheetml." + part + "+xml"
        for part in ("worksheet", "sharedStrings", "styles", "calcChain", "comments", "table")
    ),
}
XLSX_PASSIVE_REL_NAMES = {
    "officeDocument", "extended-properties", "custom-properties", "image", "theme", "styles", "sharedStrings", "worksheet",
    "calcChain", "comments", "table", "drawing", "hyperlink",
}
XLSX_PASSIVE_REL_TYPES = {prefix + name for prefix in OFFICE_REL_PREFIXES for name in XLSX_PASSIVE_REL_NAMES} | {
    "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties",
    "http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail",
}
# 工作簿/工作表里的活动内容：外部引用、OLE、控件、网页发布、数据连接
XLSX_ACTIVE_TAGS = {"externalReferences", "externalReference", "oleObjects", "oleObject", "controls", "control", "webPublishItems",
                    "connections", "dataConsolidate"}

_KINDS = {
    "DOCX": {"suffix": ".docx", "main_type": MAIN_CONTENT_TYPE, "xml_types": XML_CONTENT_TYPES, "passive": PASSIVE_REL_TYPES,
             "namespaces": WORD_NAMESPACES, "active": {"altChunk", "object", "control", "subDoc"}, "fonts": True},
    "XLSX": {"suffix": ".xlsx", "main_type": SHEET_MAIN_CONTENT_TYPE, "xml_types": XLSX_XML_CONTENT_TYPES, "passive": XLSX_PASSIVE_REL_TYPES,
             "namespaces": SHEET_NAMESPACES, "active": XLSX_ACTIVE_TAGS, "fonts": False},
}


def _safe_name(name: str, *, directory: bool = False) -> tuple[str, str]:
    _require(bool(name) and not any(char in name for char in "\\\0:%"), "DOCX 包含不安全部件路径")
    raw = name[:-1] if directory and name.endswith("/") else name
    parts = raw.split("/")
    _require(all(part not in {"", ".", ".."} for part in parts), "DOCX 包含路径穿越或空路径段")
    normalized = [unicodedata.normalize("NFC", part) for part in parts]
    for part in normalized:
        _require(
            not part.endswith((".", " "))
            and all(ord(char) >= 32 and ord(char) != 127 for char in part),
            "DOCX 包含不安全路径段",
        )
        _require(
            part.split(".", 1)[0].rstrip(" .").upper() not in DEVICE_NAMES,
            "DOCX 包含 Windows 设备名路径",
        )
    result = "/".join(normalized)
    return result, result.casefold()


@contextmanager
def _reader(source: str | Path | BinaryIO, filename: str | None, suffix: str = ".docx") -> Iterator[BinaryIO]:
    if isinstance(source, (str, Path)):
        path = Path(source)
        _require(path.suffix.casefold() == suffix, f"仅允许 {suffix} 文档")
        _require(
            filename is None or PurePosixPath(filename).suffix.casefold() == suffix,
            "文档扩展名不匹配",
        )
        with path.open("rb") as stream:
            yield stream
    else:
        _require(
            filename is not None and PurePosixPath(filename).suffix.casefold() == suffix,
            f"流识别必须提供 {suffix} 文件名",
        )
        position = source.tell()
        try:
            source.seek(0)
            yield source
        finally:
            source.seek(position)


class _SafeXmlBuilder(ET.TreeBuilder):
    def __init__(self) -> None:
        super().__init__()
        self.nodes = self.depth = 0

    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        raise OfficePackageError("DOCX XML 不允许 DTD 或实体声明")

    def start(self, tag: str, attrs: dict[str, str]) -> ET.Element:
        self.nodes += 1
        self.depth += 1
        _require(
            self.nodes <= MAX_XML_NODES and self.depth <= MAX_XML_DEPTH, "DOCX XML 结构超过安全上限"
        )
        return super().start(tag, attrs)

    def end(self, tag: str) -> ET.Element:
        result = super().end(tag)
        self.depth -= 1
        return result


def _xml(data: bytes, kind: dict[str, Any] | None = None) -> ET.Element:
    kind = kind or _KINDS["DOCX"]
    _require(len(data) <= MAX_XML_BYTES, "DOCX XML 部件超过安全上限")
    root = ET.fromstring(data, parser=ET.XMLParser(target=_SafeXmlBuilder()))
    for item in root.iter():
        for namespace in kind["namespaces"]:
            if item.tag in {f"{{{namespace}}}{name}" for name in kind["active"]}:
                raise OfficePackageError("DOCX 包含嵌入对象或外部内容")
    return root


def _content_types(root: ET.Element, files: dict[str, zipfile.ZipInfo], main_type: str = MAIN_CONTENT_TYPE) -> dict[str, str]:
    _require(root.tag == f"{{{CONTENT_NS}}}Types", "DOCX 缺少真实内容类型表")
    defaults: dict[str, str] = {}
    overrides: dict[str, str] = {}
    for item in root:
        content_type = item.get("ContentType", "")
        _require(
            "/" in content_type and not any(char.isspace() for char in content_type),
            "DOCX 内容类型不合法",
        )
        _require(
            not any(
                token in content_type.casefold()
                for token in ("macroenabled", "vba", "oleobject", "activex")
            ),
            "DOCX 不允许宏或活动对象",
        )
        if item.tag == f"{{{CONTENT_NS}}}Default":
            extension = item.get("Extension", "").casefold()
            _require(
                bool(extension)
                and not any(char in extension for char in ".\\/:%")
                and not any(char.isspace() for char in extension),
                "DOCX 默认内容扩展名不合法",
            )
            _require(extension not in defaults, "DOCX 内容类型存在重复扩展名")
            defaults[extension] = content_type
        elif item.tag == f"{{{CONTENT_NS}}}Override":
            name = item.get("PartName", "")
            _require(
                name.startswith("/") and not name.startswith("//"), "DOCX 内容类型部件名不合法"
            )
            name, _ = _safe_name(name[1:])
            _require(name in files and name not in overrides, "DOCX 内容类型部件缺失或重复")
            overrides[name] = content_type
        else:
            raise OfficePackageError("DOCX 内容类型表包含未知元素")
    result = {}
    for name in files:
        if name == "[Content_Types].xml":
            continue
        extension = "rels" if name.endswith(".rels") else PurePosixPath(name).suffix[1:].casefold()
        content_type = overrides.get(name, defaults.get(extension, ""))
        _require(bool(content_type), "DOCX 部件缺少内容类型")
        result[name] = content_type
    _require(list(result.values()).count(main_type) == 1, "DOCX 必须包含唯一非宏主文档")
    return result


def _relationship_owner(name: str) -> str:
    if name == "_rels/.rels":
        return ""
    path = PurePosixPath(name)
    _require(path.parent.name == "_rels" and path.name != ".rels", "DOCX 关系部件位置不合法")
    return (path.parent.parent / path.name[:-5]).as_posix()


def _internal_target(owner: str, target: str) -> str:
    _require(bool(target) and not any(ord(char) < 32 for char in target), "DOCX 关系目标不合法")
    _require(re.search(r"%(?:2e|2f|5c|00)", target, re.I) is None, "DOCX 关系包含编码路径穿越")
    uri = urlsplit(target)
    _require(
        not any((uri.scheme, uri.netloc, uri.query, uri.fragment)), "DOCX 内部关系不能指向外部资源"
    )
    decoded = unquote(uri.path, encoding="utf-8", errors="strict")
    base = [] if decoded.startswith("/") else list(PurePosixPath(owner).parent.parts)
    for part in decoded.lstrip("/").split("/"):
        if part == "..":
            _require(bool(base), "DOCX 关系路径越出包根")
            base.pop()
        elif part == ".":
            continue
        else:
            _require(bool(part), "DOCX 关系包含空路径段")
            base.append(part)
    return _safe_name("/".join(base))[0]


def _image_matches(data: bytes, content_type: str) -> bool:
    signatures = {
        "image/jpeg": (b"\xff\xd8\xff",),
        "image/png": (b"\x89PNG\r\n\x1a\n",),
        "image/gif": (b"GIF87a", b"GIF89a"),
        "image/bmp": (b"BM",),
        "image/tiff": (b"II*\0", b"MM\0*"),
    }
    return data.startswith(signatures[content_type])


def _deobfuscate_font(data: bytes, font_key: str) -> bytes:
    """按 OOXML 嵌入字体规则：GUID 十六进制串按字节倒序成 16 字节密钥，异或字体前 32 字节。"""
    key = bytes.fromhex(font_key.strip("{}").replace("-", ""))[::-1]
    _require(len(data) >= 32 and len(key) == 16, "DOCX 嵌入字体长度不合法")
    head = bytes(byte ^ key[index % 16] for index, byte in enumerate(data[:32]))
    return head + data[32:]


def _font_structure_ok(data: bytes) -> bool:
    """还原后必须是实际 TrueType/OpenType 结构：签名、表目录、表范围与 head 魔数均相符。"""
    if len(data) < 12 or data[:4] not in SFNT_SIGNATURES:
        return False
    table_count = int.from_bytes(data[4:6], "big")
    directory_end = 12 + 16 * table_count
    if not 1 <= table_count <= MAX_FONT_TABLES or directory_end > len(data):
        return False
    tags: set[bytes] = set()
    head_offset = None
    for index in range(table_count):
        entry = data[12 + 16 * index : 28 + 16 * index]
        tag, offset, length = entry[:4], int.from_bytes(entry[8:12], "big"), int.from_bytes(entry[12:16], "big")
        if not all(0x20 <= byte <= 0x7E for byte in tag) or tag in tags:
            return False
        if offset < directory_end or offset + length > len(data):
            return False
        tags.add(tag)
        if tag == b"head":
            if length < 54:
                return False
            head_offset = offset
    if head_offset is None:
        return False
    return int.from_bytes(data[head_offset + 12 : head_offset + 16], "big") == HEAD_MAGIC


def _validate_embedded_fonts(
    font_data: dict[str, bytes],
    font_relationships: dict[str, str],
    xml_parts: dict[str, ET.Element],
    types: dict[str, str],
) -> None:
    """嵌入字体部件必须被 fontTable 关系与 embed*/fontKey 一一引用，且还原后是真实字体。"""
    if not font_data and not font_relationships:
        return
    table = xml_parts.get(FONT_TABLE_PART)
    _require(
        table is not None
        and types.get(FONT_TABLE_PART)
        == "application/vnd.openxmlformats-officedocument.wordprocessingml.fontTable+xml",
        "DOCX 嵌入字体缺少 fontTable",
    )
    _require(
        sorted(font_relationships.values()) == sorted(font_data)
        and len(set(font_relationships.values())) == len(font_relationships),
        "DOCX 嵌入字体与 fontTable 关系不一一对应",
    )
    keys: dict[str, str] = {}
    for item in table.iter():
        local = item.tag.rsplit("}", 1)[-1]
        if local not in EMBED_FONT_NAMES or not item.tag.startswith("{"):
            continue
        _require(item.tag[1:].rsplit("}", 1)[0] in WORD_NAMESPACES, "DOCX 字体嵌入元素命名空间不合法")
        relation = [
            value for key, value in item.attrib.items()
            if key.startswith("{") and key[1:].rsplit("}", 1)[0] in RELATIONSHIP_ID_NAMESPACES
            and key.rsplit("}", 1)[-1] == "id"
        ]
        font_key = [
            value for key, value in item.attrib.items()
            if key.startswith("{") and key[1:].rsplit("}", 1)[0] in WORD_NAMESPACES
            and key.rsplit("}", 1)[-1] == "fontKey"
        ]
        _require(
            len(relation) == 1 and len(font_key) == 1 and bool(FONT_KEY.match(font_key[0]))
            and relation[0] not in keys,
            "DOCX 嵌入字体 r:id 或 fontKey 不合法",
        )
        keys[relation[0]] = font_key[0]
    _require(set(keys) == set(font_relationships), "DOCX 嵌入字体 r:id 与关系不一致")
    for relation_id, part in font_relationships.items():
        restored = _deobfuscate_font(font_data[part], keys[relation_id])
        _require(_font_structure_ok(restored), "DOCX 嵌入字体不是有效字体结构")
        _require(not zipfile.is_zipfile(io.BytesIO(restored)), "DOCX 内部仍包含嵌套 ZIP")


def inspect_docx_package(source: str | Path | BinaryIO, *, filename: str | None = None, **limits: Any) -> dict[str, Any]:
    """返回部件数量和大小摘要；未知或不安全结构抛出 OfficePackageError。

    调用方可收紧限制，不能放大本模块的 DOCX 上限；不返回正文或内部二进制。
    """
    return _inspect_package("DOCX", source, filename=filename, **limits)


def inspect_xlsx_package(source: str | Path | BinaryIO, *, filename: str | None = None, **limits: Any) -> dict[str, Any]:
    """常规 XLSX 工作簿：与 DOCX 同一套包结构与资源限制，只认工作簿主部件、被动的工作表/样式/共享字符串/主题/属性/批注/表/绘图/图片部件。"""
    return _inspect_package("XLSX", source, filename=filename, **limits)


def _inspect_package(
    kind_name: str,
    source: str | Path | BinaryIO,
    *,
    filename: str | None = None,
    max_entries: int = MAX_DOCX_ENTRIES,
    max_member_bytes: int = MAX_DOCX_PART_BYTES,
    max_total_bytes: int = MAX_DOCX_TOTAL_BYTES,
    max_ratio: float = MAX_DOCX_RATIO,
) -> dict[str, Any]:
    token = _LABEL.set(kind_name)
    try:
        return _inspect_package_checked(
            kind_name, source, filename=filename, max_entries=max_entries, max_member_bytes=max_member_bytes,
            max_total_bytes=max_total_bytes, max_ratio=max_ratio)
    finally:
        _LABEL.reset(token)


def _inspect_package_checked(
    kind_name: str,
    source: str | Path | BinaryIO,
    *,
    filename: str | None,
    max_entries: int,
    max_member_bytes: int,
    max_total_bytes: int,
    max_ratio: float,
) -> dict[str, Any]:
    spec = _KINDS[kind_name]
    limits = (max_entries, max_member_bytes, max_total_bytes)
    _require(
        all(
            isinstance(limit, int) and not isinstance(limit, bool) and limit > 0 for limit in limits
        ),
        "DOCX 资源上限必须为正整数",
    )
    _require(
        isinstance(max_ratio, (int, float)) and math.isfinite(max_ratio) and max_ratio > 0,
        "DOCX 压缩比上限不合法",
    )
    max_entries = min(max_entries, MAX_DOCX_ENTRIES)
    max_member_bytes = min(max_member_bytes, MAX_DOCX_PART_BYTES)
    max_total_bytes = min(max_total_bytes, MAX_DOCX_TOTAL_BYTES)
    max_ratio = min(max_ratio, MAX_DOCX_RATIO)
    try:
        with _reader(source, filename, spec["suffix"]) as stream:
            _require(stream.read(4) == b"PK\x03\x04", "DOCX 不允许自解压或前置数据")
            stream.seek(0)
            with zipfile.ZipFile(stream) as archive:
                infos = archive.infolist()
                _require(0 < len(infos) <= max_entries, "DOCX 条目数超过安全上限或为空")
                _require(min(info.header_offset for info in infos) == 0, "DOCX 包含前置数据")
                files: dict[str, zipfile.ZipInfo] = {}
                seen: set[str] = set()
                file_keys: set[str] = set()
                total = 0
                for info in infos:
                    name, key = _safe_name(info.orig_filename, directory=info.is_dir())
                    _require(key not in seen, "DOCX 部件存在大小写或 Unicode 重复路径")
                    _require(
                        not any(
                            parent.as_posix().casefold() in file_keys
                            for parent in PurePosixPath(name).parents
                        ),
                        "DOCX 文件与子路径发生冲突",
                    )
                    _require(
                        info.is_dir() or not any(item.startswith(key + "/") for item in seen),
                        "DOCX 文件与已有子路径发生冲突",
                    )
                    seen.add(key)
                    mode = info.external_attr >> 16
                    kind = stat.S_IFMT(mode)
                    _require(
                        kind in {0, stat.S_IFREG, stat.S_IFDIR}
                        and not (info.external_attr & 0x400),
                        "DOCX 不允许链接、重解析点或非常规部件",
                    )
                    _require(
                        not (info.flag_bits & 0x41)
                        and info.compress_type in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED},
                        "DOCX 不允许加密或非标准压缩",
                    )
                    if info.is_dir():
                        _require(
                            info.file_size == 0 and kind != stat.S_IFREG, "DOCX 目录条目不合法"
                        )
                        continue
                    _require(
                        kind != stat.S_IFDIR and not (info.external_attr & 0x10),
                        "DOCX 文件条目不合法",
                    )
                    _require(
                        not any(
                            part.casefold() in {"embeddings", "activex"}
                            for part in PurePosixPath(name).parts
                        )
                        and "vba" not in name.casefold(),
                        "DOCX 不允许宏或嵌入对象",
                    )
                    _require(info.file_size <= max_member_bytes, "DOCX 单个部件超过安全上限")
                    total += info.file_size
                    _require(total <= max_total_bytes, "DOCX 总展开量超过安全上限")
                    _require(
                        info.file_size == 0 or info.compress_size > 0, "DOCX 包含异常零压缩大小条目"
                    )
                    _require(
                        info.file_size / max(info.compress_size, 1) <= max_ratio,
                        "DOCX 压缩比异常，疑似压缩炸弹",
                    )
                    file_keys.add(key)
                    files[name] = info
                _require(
                    "[Content_Types].xml" in files and "_rels/.rels" in files,
                    "DOCX 缺少 OPC 必要部件",
                )
                xml_parts: dict[str, ET.Element] = {}
                font_data: dict[str, bytes] = {}
                font_relationships: dict[str, str] = {}
                _require(
                    files["[Content_Types].xml"].file_size <= MAX_XML_BYTES,
                    "DOCX XML 部件超过安全上限",
                )
                content_data = archive.read(files["[Content_Types].xml"])
                types = _content_types(_xml(content_data, spec), files, spec["main_type"])
                for name, content_type in types.items():
                    suffix = (
                        ".rels" if name.endswith(".rels") else PurePosixPath(name).suffix.casefold()
                    )
                    if suffix in {".xml", ".rels"}:
                        _require(
                            content_type in spec["xml_types"], "DOCX 包含不允许的 XML 部件类型"
                        )
                        _require(
                            suffix != ".rels" or content_type == REL_CONTENT_TYPE,
                            "DOCX 关系部件内容类型不匹配",
                        )
                        _require(
                            files[name].file_size <= MAX_XML_BYTES, "DOCX XML 部件超过安全上限"
                        )
                    elif spec["fonts"] and suffix == ".odttf":
                        _require(
                            content_type == OBFUSCATED_FONT_TYPE
                            and PurePosixPath(name).parent.as_posix() == FONT_PART_DIR,
                            "DOCX 包含未知或嵌入二进制部件",
                        )
                    else:
                        _require(
                            IMAGE_TYPES.get(suffix) == content_type, "DOCX 包含未知或嵌入二进制部件"
                        )
                    data = archive.read(files[name])
                    _require(len(data) == files[name].file_size, "DOCX 部件实际大小与目录不一致")
                    _require(not zipfile.is_zipfile(io.BytesIO(data)), "DOCX 内部仍包含嵌套 ZIP")
                    if suffix in {".xml", ".rels"}:
                        xml_parts[name] = _xml(data, spec)
                    elif spec["fonts"] and suffix == ".odttf":
                        font_data[name] = data
                    else:
                        _require(_image_matches(data, content_type), "DOCX 图片内容与类型不匹配")
                main_parts: list[str] = []
                for name, root in xml_parts.items():
                    if not name.endswith(".rels"):
                        continue
                    owner = _relationship_owner(name)
                    _require(not owner or owner in types, "DOCX 关系来源部件缺失")
                    _require(root.tag == f"{{{REL_NS}}}Relationships", "DOCX 关系结构不合法")
                    ids: set[str] = set()
                    for rel in root:
                        relation_id, relation_type, target = (
                            rel.get(field, "") for field in ("Id", "Type", "Target")
                        )
                        _require(
                            rel.tag == f"{{{REL_NS}}}Relationship"
                            and not len(rel)
                            and bool(relation_id)
                            and relation_id not in ids
                            and (
                                relation_type in spec["passive"]
                                or (spec["fonts"] and relation_type in FONT_REL_TYPES and owner == FONT_TABLE_PART)
                            ),
                            "DOCX 关系重复、未知或包含活动对象",
                        )
                        ids.add(relation_id)
                        mode = rel.get("TargetMode", "Internal")
                        _require(mode in {"Internal", "External"}, "DOCX 关系模式不合法")
                        if mode == "External":
                            uri = urlsplit(target)
                            _require(
                                relation_type in HYPERLINK_REL_TYPES
                                and uri.scheme.casefold() in {"http", "https", "mailto"}
                                and not any(ord(char) < 32 for char in target)
                                and not uri.username
                                and not uri.password
                                and (uri.scheme.casefold() == "mailto" or bool(uri.hostname)),
                                "DOCX 不允许外部加载关系",
                            )
                            continue
                        resolved = _internal_target(owner, target)
                        _require(
                            resolved in types and not resolved.endswith(".rels"),
                            "DOCX 关系目标部件缺失或不合法",
                        )
                        if relation_type in FONT_REL_TYPES:
                            _require(
                                mode == "Internal" and resolved in font_data,
                                "DOCX 字体关系必须指向嵌入字体部件",
                            )
                            font_relationships[relation_id] = resolved
                        if not owner and relation_type in MAIN_REL_TYPES:
                            main_parts.append(resolved)
                _validate_embedded_fonts(font_data, font_relationships, xml_parts, types)
                _require(
                    len(main_parts) == 1 and types[main_parts[0]] == spec["main_type"],
                    "DOCX 包关系必须指向唯一非宏 Word 主文档" if kind_name == "DOCX" else "XLSX 包关系必须指向唯一非宏工作簿主部件",
                )
                document = xml_parts.get(main_parts[0])
                _require(document is not None, "DOCX 主文档不是 XML")
                if kind_name == "XLSX":
                    valid = {f"{{{namespace}}}workbook": namespace for namespace in SHEET_NAMESPACES}
                    _require(document.tag in valid, "XLSX 主部件缺少工作簿结构")
                    sheets = document.findall(f"{{{valid[document.tag]}}}sheets/{{{valid[document.tag]}}}sheet")
                    _require(len(sheets) >= 1, "XLSX 工作簿没有工作表")
                    sheet_types = {f"{{{namespace}}}worksheet" for namespace in SHEET_NAMESPACES}
                    for name, content_type in types.items():
                        if content_type.endswith("spreadsheetml.worksheet+xml"):
                            _require(name in xml_parts and xml_parts[name].tag in sheet_types, "XLSX 工作表部件缺少工作表结构")
                else:
                    valid_roots = {
                        f"{{{namespace}}}document": namespace for namespace in WORD_NAMESPACES
                    }
                    _require(document.tag in valid_roots, "DOCX 主文档缺少 Word 结构")
                    _require(
                        len(document.findall(f"{{{valid_roots[document.tag]}}}body")) == 1,
                        "DOCX 主文档必须包含唯一正文容器",
                    )
                return {
                    "documentType": kind_name,
                    "entryCount": len(infos),
                    "partCount": len(types),
                    "totalSizeBytes": total,
                    "mainPart": main_parts[0],
                }
    except (
        zipfile.BadZipFile,
        ET.ParseError,
        UnicodeError,
        OSError,
        NotImplementedError,
        RuntimeError,
    ) as error:
        raise OfficePackageError(f"{kind_name} 结构无法安全读取") from error


def is_safe_docx_package(
    source: str | Path | BinaryIO, *, filename: str | None = None, **limits: Any
) -> bool:
    """用于外层嵌套 ZIP 判定；任何未认可结构返回 False，保留原拦截行为。"""
    try:
        inspect_docx_package(source, filename=filename, **limits)
        return True
    except (OfficePackageError, ValueError, TypeError):
        return False


LEGACY_OFFICE_SUFFIXES = frozenset({".xls", ".doc", ".ppt"})
_OLE_MAGIC = bytes.fromhex("D0CF11E0A1B11AE1")
_LEGACY_THEME_MAX_ENTRIES = 16
_OTHER_ARCHIVE_MAGICS = (b"Rar!\x1a\x07", b"7z\xbc\xaf\x27\x1c")      # RAR4/RAR5、7z 文件头
_THEME_PART = re.compile(
    r"_rels/(\.rels)?|theme/(theme/(_rels/(themeManager\.xml\.rels)?|theme\d*\.xml|themeManager\.xml)?)?"
)


def is_legacy_office_with_theme(
    source: str | Path | BinaryIO, *, filename: str, max_member_bytes: int = MAX_DOCX_PART_BYTES
) -> bool:
    """旧格式 Office（OLE2 复合文档）自带的主题数据是一小段 ZIP，会让 zipfile.is_zipfile 为真，但它不是嵌套 ZIP。

    全部满足才认：扩展名为 .xls/.doc/.ppt；OLE2 文件头及字节序、版本/扇区大小字段正确；全文件只有一个 ZIP 结尾记录，
    本地文件头和中央目录记录的个数都正好等于那段 ZIP 的成员数，全文件不含 RAR、7z 文件头；那段 ZIP 能完整读出（CRC 通过），
    成员只有主题部件、名称不重复、每个部件不超过 XML 上限，且每个文件部件都能按安全规则（不许 DTD/实体，节点数与深度有上限）
    完整解析为一个 XML 文档，根元素之后不许再有任何内容。
    改名的 ZIP、尾部拼接或在主题前后另藏的 ZIP（含没有结尾记录的）、主题里夹带其他文件、部件不是完整 XML、读不出的都返回 False，沿用原拦截。
    流接口检查后恢复原读指针。"""
    if PurePosixPath(filename).suffix.casefold() not in LEGACY_OFFICE_SUFFIXES:
        return False
    limit = min(max_member_bytes, MAX_DOCX_PART_BYTES)
    if isinstance(source, (str, Path)):
        with open(source, "rb") as stream:
            data = stream.read(limit + 1)
    else:
        position = source.tell()
        try:
            source.seek(0)
            data = source.read(limit + 1)
        finally:
            source.seek(position)
    if len(data) > limit or len(data) < 1024 or not data.startswith(_OLE_MAGIC):
        return False
    version, order, sector = (int.from_bytes(data[at:at + 2], "little") for at in (26, 28, 30))
    if order != 0xFFFE or (version, sector) not in {(3, 9), (4, 12)} or data.count(b"PK\x05\x06") != 1:
        return False
    if any(magic in data for magic in _OTHER_ARCHIVE_MAGICS):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as theme:
            infos = theme.infolist()
            names = [info.filename for info in infos]
            if not 0 < len(infos) <= _LEGACY_THEME_MAX_ENTRIES or len(names) != len(set(names)):
                return False
            if any(info.file_size > MAX_XML_BYTES or info.flag_bits & 0x1 for info in infos):
                return False
            if not all(name == "[Content_Types].xml" or _THEME_PART.fullmatch(name) for name in names):
                return False
            if "[Content_Types].xml" not in names or "theme/theme/theme1.xml" not in names:
                return False
            if data.count(b"PK\x03\x04") != len(infos) or data.count(b"PK\x01\x02") != len(infos):
                return False      # 另有本地文件头/中央目录记录：主题前后还藏着别的 ZIP 片段
            for info in infos:      # 逐个完整读出（CRC 随之核对）；主题部件只能是 XML，不能借部件名夹带 ZIP 或二进制
                if info.is_dir():
                    if info.file_size:
                        return False
                    continue
                body = theme.read(info)
                if zipfile.is_zipfile(io.BytesIO(body)):
                    return False
                try:      # 完整解析：根元素前后夹带的二进制、ZIP 或其他内容都会解析失败
                    ET.fromstring(body, parser=ET.XMLParser(target=_SafeXmlBuilder()))
                except (ET.ParseError, OfficePackageError):
                    return False
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError, ValueError, EOFError, zlib.error):
        return False
    return True


def is_safe_office_package(
    source: str | Path | BinaryIO, *, filename: str | None = None, **limits: Any
) -> bool:
    """外层嵌套 ZIP 判定：按文件名扩展名（.docx/.xlsx）走对应的现有安全结构检查；.xls/.doc/.ppt 只认 OLE2 文件自带的主题 ZIP 片段；
    其他扩展名、任何未认可结构都返回 False，保留原拦截行为。"""
    named = filename or (str(source) if isinstance(source, (str, Path)) else "")
    suffix = PurePosixPath(named).suffix.casefold() if named else ""
    kind = {".docx": "DOCX", ".xlsx": "XLSX"}.get(suffix)
    if kind is None:
        if suffix not in LEGACY_OFFICE_SUFFIXES:
            return False
        limit = limits.get("max_member_bytes", MAX_DOCX_PART_BYTES)
        if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
            return False
        try:
            return is_legacy_office_with_theme(source, filename=named, max_member_bytes=limit)
        except (OSError, ValueError, TypeError):
            return False
    try:
        _inspect_package(kind, source, filename=filename, **limits)
        return True
    except (OfficePackageError, ValueError, TypeError):
        return False


__all__ = ["OfficePackageError", "inspect_docx_package", "inspect_xlsx_package", "is_legacy_office_with_theme", "is_safe_docx_package",
           "is_safe_office_package"]

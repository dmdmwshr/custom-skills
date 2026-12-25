from __future__ import annotations

import io
import stat
import struct
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

import scripts.office_package_guard as guard


def _xml(root: ET.Element) -> bytes:
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _parts() -> dict[str, bytes]:
    # Match a normal Word/WPS package: content table, package relationships,
    # main document, formatting parts, metadata and an actual passive image.
    content = ET.Element(f"{{{guard.CONTENT_NS}}}Types")
    for extension, content_type in (
        ("rels", guard.REL_CONTENT_TYPE),
        ("xml", "application/xml"),
        ("gif", "image/gif"),
        ("JPG", "image/.jpg"),
    ):
        ET.SubElement(
            content, f"{{{guard.CONTENT_NS}}}Default", Extension=extension, ContentType=content_type
        )
    types = {
        "word/document.xml": guard.MAIN_CONTENT_TYPE,
        "word/styles.xml": (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"
        ),
        "word/settings.xml": (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"
        ),
        "word/webSettings.xml": (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.webSettings+xml"
        ),
        "docProps/core.xml": "application/vnd.openxmlformats-package.core-properties+xml",
    }
    for name, content_type in types.items():
        ET.SubElement(
            content,
            f"{{{guard.CONTENT_NS}}}Override",
            PartName="/" + name,
            ContentType=content_type,
        )
    package_rels = ET.Element(f"{{{guard.REL_NS}}}Relationships")
    for number, (target, relation_type) in enumerate(
        (
            ("word/document.xml", guard.OFFICE_REL_PREFIXES[0] + "officeDocument"),
            (
                "docProps/core.xml",
                "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties",
            ),
        ),
        1,
    ):
        ET.SubElement(
            package_rels,
            f"{{{guard.REL_NS}}}Relationship",
            Id=f"rId{number}",
            Type=relation_type,
            Target=target,
        )
    document_rels = ET.Element(f"{{{guard.REL_NS}}}Relationships")
    for number, (target, relation_type) in enumerate(
        (
            ("styles.xml", "styles"),
            ("settings.xml", "settings"),
            ("webSettings.xml", "webSettings"),
            ("media/image1.gif", "image"),
        ),
        1,
    ):
        ET.SubElement(
            document_rels,
            f"{{{guard.REL_NS}}}Relationship",
            Id=f"rId{number}",
            Type=guard.OFFICE_REL_PREFIXES[0] + relation_type,
            Target=target,
        )
    word_namespace = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    return {
        "[Content_Types].xml": _xml(content),
        "_rels/.rels": _xml(package_rels),
        "word/_rels/document.xml.rels": _xml(document_rels),
        "word/document.xml": (
            f'<w:document xmlns:w="{word_namespace}"><w:body>'
            '<w:p><w:r><w:t>Fixture</w:t></w:r></w:p></w:body></w:document>'
        ).encode(),
        "word/styles.xml": f'<w:styles xmlns:w="{word_namespace}"/>'.encode(),
        "word/settings.xml": f'<w:settings xmlns:w="{word_namespace}"/>'.encode(),
        "word/webSettings.xml": f'<w:webSettings xmlns:w="{word_namespace}"/>'.encode(),
        "docProps/core.xml": (
            b'<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/'
            b'package/2006/metadata/core-properties"/>'
        ),
        "word/media/image1.gif": (
            b"GIF89a\x01\0\x01\0\x80\0\0\0\0\0\xff\xff\xff!\xf9\x04\x01"
            b"\0\0\0\0,\0\0\0\0\x01\0\x01\0\0\x02\x02D\x01\0;"
        ),
    }


def _archive(
    parts: dict[str, bytes],
    *,
    compression: int = zipfile.ZIP_DEFLATED,
    directories: bool = False,
    extra: list[tuple[str | zipfile.ZipInfo, bytes]] | None = None,
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=compression) as archive:
        if directories:
            for name in ("_rels/", "word/", "word/_rels/", "word/media/", "docProps/"):
                archive.writestr(name, b"")
        for name, data in parts.items():
            archive.writestr(name, data)
        for name, data in extra or []:
            archive.writestr(name, data)
    return buffer.getvalue()


def _check(parts: dict[str, bytes], **limits: object) -> bool:
    return guard.is_safe_docx_package(
        io.BytesIO(_archive(parts)), filename="fixture.docx", **limits
    )


def _change_root(parts: dict[str, bytes], name: str, edit) -> None:
    root = ET.fromstring(parts[name])
    edit(root)
    parts[name] = _xml(root)


@pytest.mark.parametrize("directories", [False, True])
@pytest.mark.parametrize("compression", [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED])
def test_normal_nonmacro_docx_passes_and_preserves_stream(directories, compression):
    parts = _parts()
    stream = io.BytesIO(_archive(parts, directories=directories, compression=compression))
    stream.seek(17)
    summary = guard.inspect_docx_package(stream, filename="reports/fixture.DOCX")
    assert stream.tell() == 17 and not stream.closed
    assert summary == {
        "documentType": "DOCX",
        "entryCount": len(parts) + (5 if directories else 0),
        "partCount": len(parts) - 1,
        "totalSizeBytes": sum(map(len, parts.values())),
        "mainPart": "word/document.xml",
    }


def test_path_interface_is_read_only_and_does_not_extract(tmp_path: Path):
    path = tmp_path / "document.docx"
    content = _archive(_parts())
    path.write_bytes(content)
    before = path.stat()
    assert guard.is_safe_docx_package(path)
    assert path.read_bytes() == content and path.stat().st_mtime_ns == before.st_mtime_ns
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize(
    "filename",
    [
        None,
        "fixture.zip",
        "fixture.docm",
        "fixture.dotx",
        "fixture.xlsx",
        "fixture.pptx",
        "fixture.docx.exe",
    ],
)
def test_zip_identity_requires_docx_extension(filename):
    assert not guard.is_safe_docx_package(io.BytesIO(_archive(_parts())), filename=filename)


def test_path_extension_cannot_be_overridden(tmp_path: Path):
    path = tmp_path / "ordinary.zip"
    path.write_bytes(_archive(_parts()))
    assert not guard.is_safe_docx_package(path, filename="disguised.docx")


def test_ordinary_zip_disguised_as_docx_is_not_accepted():
    assert not _check({"inside.txt": b"ordinary archive"})


@pytest.mark.parametrize("missing", ["[Content_Types].xml", "_rels/.rels", "word/document.xml"])
def test_missing_identity_parts_are_not_accepted(missing):
    parts = _parts()
    del parts[missing]
    assert not _check(parts)


@pytest.mark.parametrize(
    "document",
    [
        b"plain text",
        b"<document><body/></document>",
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"/>',
        b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body/><w:body/></w:document>',
    ],
)
def test_main_document_must_have_real_word_structure(document):
    parts = _parts()
    parts["word/document.xml"] = document
    assert not _check(parts)


@pytest.mark.parametrize("prefix", [b"MZ", b"arbitrary-prefix", b"PK\x03\x04junk"])
def test_self_extracting_or_prefixed_zip_is_not_a_docx(prefix):
    assert not guard.is_safe_docx_package(
        io.BytesIO(prefix + _archive(_parts())), filename="disguised.docx"
    )


@pytest.mark.parametrize(
    "name",
    [
        "../escape.xml",
        "word/../../escape.xml",
        "/absolute.xml",
        "C:/absolute.xml",
        "word\\escape.xml",
        "word//bad.xml",
        "word/./bad.xml",
        "word/%2e%2e/escape.xml",
        "word/NUL.xml",
        "word/file.xml ",
        "word/file.xml.",
        "word/control\x01.xml",
        "word/file:stream.xml",
    ],
)
def test_unsafe_inner_paths_are_rejected(name):
    parts = _parts()
    parts[name] = b"<fixture/>"
    data = _archive(parts)
    # ZipInfo converts the Windows separator when constructing a normal ZIP;
    # mutate the written local and central names to exercise an actual bad ZIP.
    if "\\" in name:
        data = data.replace(name.replace("\\", "/").encode(), name.encode())
    assert not guard.is_safe_docx_package(io.BytesIO(data), filename="fixture.docx")


@pytest.mark.parametrize("duplicate", ["word/styles.xml", "WORD/STYLES.XML"])
def test_exact_and_case_duplicate_parts_are_rejected(duplicate):
    with pytest.warns(UserWarning) if duplicate == "word/styles.xml" else _no_warning():
        data = _archive(_parts(), extra=[(duplicate, b"<fixture/>")])
    assert not guard.is_safe_docx_package(io.BytesIO(data), filename="fixture.docx")


def _no_warning():
    from contextlib import nullcontext

    return nullcontext()


def test_unicode_normalization_duplicate_parts_are_rejected():
    parts = _parts()
    parts["word/caf\u00e9.xml"] = b"<fixture/>"
    parts["word/cafe\u0301.xml"] = b"<fixture/>"
    assert not _check(parts)


@pytest.mark.parametrize("name", ["word", "word/styles.xml/child.xml"])
def test_file_and_child_path_conflicts_are_rejected(name):
    parts = _parts()
    parts[name] = b"<fixture/>"
    assert not _check(parts)


@pytest.mark.parametrize(
    "mode,attributes",
    [
        (stat.S_IFLNK | 0o777, 0),
        (stat.S_IFIFO | 0o600, 0),
        (stat.S_IFREG | 0o600, 0x400),
        (stat.S_IFDIR | 0o700, 0),
    ],
)
def test_links_reparse_points_and_special_parts_are_rejected(mode, attributes):
    info = zipfile.ZipInfo("word/linked.xml")
    info.create_system = 3
    info.external_attr = (mode << 16) | attributes
    data = _archive(_parts(), extra=[(info, b"<fixture/>")])
    assert not guard.is_safe_docx_package(io.BytesIO(data), filename="fixture.docx")


@pytest.mark.parametrize(
    "limits",
    [{"max_entries": 2}, {"max_member_bytes": 2}, {"max_total_bytes": 2}, {"max_ratio": 1.0}],
)
def test_caller_resource_limits_are_applied(limits):
    assert not _check(_parts(), **limits)


def test_inner_zipbomb_is_rejected_before_xml_parse():
    parts = _parts()
    parts["word/styles.xml"] = b"x" * 100_000
    with pytest.raises(guard.OfficePackageError, match="压缩炸弹"):
        guard.inspect_docx_package(io.BytesIO(_archive(parts)), filename="fixture.docx")


def test_caller_cannot_raise_docx_resource_ceiling(monkeypatch):
    monkeypatch.setattr(guard, "MAX_DOCX_TOTAL_BYTES", 50)
    assert not _check(_parts(), max_total_bytes=2**31)


@pytest.mark.parametrize(
    "limits",
    [
        {"max_entries": 0},
        {"max_member_bytes": -1},
        {"max_total_bytes": True},
        {"max_ratio": float("nan")},
        {"max_ratio": float("inf")},
    ],
)
def test_invalid_resource_limits_fail_closed(limits):
    assert not _check(_parts(), **limits)


@pytest.mark.parametrize(
    "payload", [b"<root>" + b"<x/>" * 10 + b"</root>", b"<root>" + b"a" * 100 + b"</root>"]
)
def test_xml_limits_are_independent_from_outer_zip_limits(payload, monkeypatch):
    parts = _parts()
    parts["word/styles.xml"] = payload
    monkeypatch.setattr(guard, "MAX_XML_NODES", 5)
    monkeypatch.setattr(guard, "MAX_XML_BYTES", 100)
    assert not _check(parts, max_member_bytes=512 * 1024 * 1024, max_total_bytes=2**31)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_dtd_entities_are_rejected_for_supported_xml_encodings(encoding):
    parts = _parts()
    parts["word/styles.xml"] = (
        '<?xml version="1.0" encoding="' + encoding + '"?>'
        '<!DOCTYPE root [<!ENTITY secret SYSTEM "file:///C:/untrusted">]><root>&secret;</root>'
    ).encode(encoding)
    with pytest.raises(guard.OfficePackageError, match="DTD"):
        guard.inspect_docx_package(io.BytesIO(_archive(parts)), filename="fixture.docx")


@pytest.mark.parametrize(
    "content_type",
    [
        "application/vnd.ms-word.document.macroEnabled.main+xml",
        "application/vnd.ms-office.vbaProject",
        "application/vnd.ms-office.activeX+xml",
    ],
)
def test_macro_or_active_content_type_is_rejected(content_type):
    parts = _parts()

    def edit(root):
        for item in root:
            if item.get("PartName") == "/word/document.xml":
                item.set("ContentType", content_type)

    _change_root(parts, "[Content_Types].xml", edit)
    assert not _check(parts)


@pytest.mark.parametrize(
    "name",
    [
        "word/vbaProject.bin",
        "word/embeddings/embedded.docx",
        "word/activeX/control.xml",
        "word/object.bin",
        "word/script.exe",
    ],
)
def test_macro_embedded_and_unknown_binary_parts_are_rejected(name):
    parts = _parts()
    parts[name] = _archive({"inside.txt": b"nested"})
    assert not _check(parts)


@pytest.mark.parametrize(
    "payload", [_archive({"inside.txt": b"nested"}), b"MZ" + _archive({"inside.txt": b"nested"})]
)
def test_zip_and_self_extracting_zip_disguised_as_media_are_rejected(payload):
    parts = _parts()
    parts["word/media/image1.gif"] = b"GIF89a" + payload
    with pytest.raises(guard.OfficePackageError, match="嵌套 ZIP"):
        guard.inspect_docx_package(io.BytesIO(_archive(parts)), filename="fixture.docx")


def test_media_extension_and_type_must_match_content():
    parts = _parts()
    parts["word/media/image1.gif"] = b"MZ executable bytes"
    assert not _check(parts)


@pytest.mark.parametrize(
    "relation_type",
    ["vbaProject", "oleObject", "package", "control", "aFChunk", "attachedTemplate"],
)
def test_active_or_embedded_relationships_are_rejected(relation_type):
    parts = _parts()
    _change_root(
        parts,
        "word/_rels/document.xml.rels",
        lambda root: root[0].set("Type", guard.OFFICE_REL_PREFIXES[0] + relation_type),
    )
    assert not _check(parts)


@pytest.mark.parametrize(
    "target",
    [
        "../../escape.xml",
        "%2e%2e/escape.xml",
        "missing.xml",
        "C:/secret.xml",
        "https://external.example/document.xml",
        "styles.xml?query=1",
        "styles.xml#fragment",
        "\\server\\secret.xml",
    ],
)
def test_missing_unsafe_or_external_internal_targets_are_rejected(target):
    parts = _parts()
    _change_root(parts, "word/_rels/document.xml.rels", lambda root: root[0].set("Target", target))
    assert not _check(parts)


def test_duplicate_relationship_ids_are_rejected():
    parts = _parts()
    _change_root(
        parts, "word/_rels/document.xml.rels", lambda root: root[1].set("Id", root[0].get("Id"))
    )
    assert not _check(parts)


@pytest.mark.parametrize(
    "target,relation_type,expected",
    [
        ("https://example.invalid/", "hyperlink", True),
        ("mailto:fixture@example.invalid", "hyperlink", True),
        ("file:///C:/secret", "hyperlink", False),
        ("javascript:fixture", "hyperlink", False),
        ("https://user:password@example.invalid/", "hyperlink", False),
        ("https://example.invalid/picture.png", "image", False),
    ],
)
def test_only_passive_http_and_mailto_external_links_are_allowed(target, relation_type, expected):
    parts = _parts()

    def edit(root):
        ET.SubElement(
            root,
            f"{{{guard.REL_NS}}}Relationship",
            Id="rExternal",
            Type=guard.OFFICE_REL_PREFIXES[0] + relation_type,
            Target=target,
            TargetMode="External",
        )

    _change_root(parts, "word/_rels/document.xml.rels", edit)
    assert _check(parts) is expected


@pytest.mark.parametrize("tag", ["object", "control", "altChunk", "subDoc"])
def test_active_word_markup_is_rejected_even_without_relationship(tag):
    parts = _parts()
    _change_root(
        parts,
        "word/document.xml",
        lambda root: ET.SubElement(
            root[0], "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}" + tag
        ),
    )
    assert not _check(parts)


def test_read_failure_restores_stream_and_returns_false():
    stream = io.BytesIO(b"not a complete ZIP")
    stream.seek(3)
    assert not guard.is_safe_docx_package(stream, filename="fixture.docx")
    assert stream.tell() == 3 and not stream.closed


def test_crc_failure_is_rejected():
    parts = _parts()
    data = bytearray(_archive(parts, compression=zipfile.ZIP_STORED))
    index = data.index(parts["word/document.xml"])
    data[index] ^= 1
    assert not guard.is_safe_docx_package(io.BytesIO(data), filename="fixture.docx")


def test_encrypted_zip_flags_are_rejected():
    data = bytearray(_archive(_parts(), compression=zipfile.ZIP_STORED))
    local_flag = struct.unpack_from("<H", data, 6)[0]
    struct.pack_into("<H", data, 6, local_flag | 1)
    central_offset = data.index(b"PK\x01\x02")
    central_flag = struct.unpack_from("<H", data, central_offset + 8)[0]
    struct.pack_into("<H", data, central_offset + 8, central_flag | 1)
    assert not guard.is_safe_docx_package(io.BytesIO(data), filename="fixture.docx")


def test_existing_outer_nested_zip_rejection_is_preserved(tmp_path: Path):
    import scripts.source_intake as source

    nested = _archive({"inside.txt": b"nested"})
    for number, (name, payload) in enumerate(
        (
            ("nested.zip", nested),
            ("disguised.docx", nested),
            ("attachment.bin", b"MZ" + nested),
        )
    ):
        outer = tmp_path / f"outer-{number}.zip"
        outer.write_bytes(_archive({name: payload}))
        target = tmp_path / f"output-{number}"
        with pytest.raises(source.SourceIntakeError, match="嵌套 ZIP"):
            source.safe_extract_package(outer, target)
        assert not target.exists()


# ---- Word 嵌入(混淆)字体：只放行有 fontTable 关系 + fontKey 且还原后是真实字体结构的 .odttf ----

FONT_KEY = "{1B2C3D4E-5F60-7182-93A4-B5C6D7E8F901}"
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _sfnt(table_tags=(b"head", b"cmap")) -> bytes:
    """合成最小 TrueType：表目录 + head(含魔数) + 其它占位表。"""
    count = len(table_tags)
    offset = 12 + 16 * count
    directory = struct.pack(">4sHHHH", b"\x00\x01\x00\x00", count, 0, 0, 0)
    body = b""
    for tag in table_tags:
        data = bytearray(64)
        if tag == b"head":
            data[12:16] = struct.pack(">I", guard.HEAD_MAGIC)
        directory += struct.pack(">4sIII", tag, 0, offset + len(body), len(data))
        body += bytes(data)
    return directory + body


def _obfuscate(font: bytes, key: str = FONT_KEY) -> bytes:
    material = bytes.fromhex(key.strip("{}").replace("-", ""))[::-1]
    head = bytes(byte ^ material[index % 16] for index, byte in enumerate(font[:32]))
    return head + font[32:]


def _with_font(
    font: bytes | None = None,
    *,
    key: str = FONT_KEY,
    obfuscate_key: str = FONT_KEY,
    part: str = "word/fonts/font1.odttf",
    content_type: str = guard.OBFUSCATED_FONT_TYPE,
    rel_type: str | None = None,
    relation_owner: str = "word/_rels/fontTable.xml.rels",
    embed_id: str = "rId1",
) -> dict[str, bytes]:
    parts = _parts()
    font = _sfnt() if font is None else font
    parts[part] = _obfuscate(font, obfuscate_key)

    def add_overrides(root: ET.Element) -> None:
        for name, kind in (
            ("word/fontTable.xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.fontTable+xml"),
            (part, content_type),
        ):
            ET.SubElement(root, f"{{{guard.CONTENT_NS}}}Override", PartName="/" + name, ContentType=kind)

    _change_root(parts, "[Content_Types].xml", add_overrides)
    parts["word/fontTable.xml"] = (
        f'<w:fonts xmlns:w="{W_NS}" xmlns:r="{R_NS}"><w:font w:name="Fixture">'
        f'<w:embedRegular r:id="{embed_id}" w:fontKey="{key}"/></w:font></w:fonts>'
    ).encode()
    rels = ET.Element(f"{{{guard.REL_NS}}}Relationships")
    ET.SubElement(
        rels, f"{{{guard.REL_NS}}}Relationship", Id="rId1",
        Type=rel_type or guard.OFFICE_REL_PREFIXES[0] + "font", Target=part.removeprefix("word/"),
    )
    parts[relation_owner] = _xml(rels)
    if relation_owner != "word/_rels/fontTable.xml.rels":
        parts.setdefault("word/_rels/fontTable.xml.rels", _xml(ET.Element(f"{{{guard.REL_NS}}}Relationships")))
    return parts


def test_standard_obfuscated_embedded_font_docx_is_accepted():
    result = guard.inspect_docx_package(io.BytesIO(_archive(_with_font())), filename="fixture.docx")
    assert result["documentType"] == "DOCX"


@pytest.mark.parametrize(
    "font",
    [b"MZ not a font " * 8, bytes(200), _sfnt(table_tags=(b"cmap",)), b"\x00\x01\x00\x00" + b"\xff" * 64],
)
def test_non_font_binary_with_font_name_and_type_is_rejected(font):
    assert not _check(_with_font(font))


def test_fontkey_that_does_not_restore_the_font_is_rejected():
    assert not _check(_with_font(obfuscate_key="{00000000-0000-0000-0000-000000000001}"))


@pytest.mark.parametrize("content_type", ["application/octet-stream", "font/ttf"])
def test_embedded_font_requires_the_exact_obfuscated_content_type(content_type):
    assert not _check(_with_font(content_type=content_type))


@pytest.mark.parametrize("part", ["word/media/font1.odttf", "word/fonts/sub/font1.odttf", "font1.odttf"])
def test_embedded_font_must_live_directly_under_word_fonts(part):
    assert not _check(_with_font(part=part))


def test_embedded_font_without_fonttable_relationship_is_rejected():
    parts = _with_font()
    del parts["word/_rels/fontTable.xml.rels"]
    assert not _check(parts)


def test_font_relationship_from_another_owner_or_wrong_type_is_rejected():
    assert not _check(_with_font(relation_owner="word/_rels/document.xml.rels"))
    assert not _check(_with_font(rel_type=guard.OFFICE_REL_PREFIXES[0] + "oleObject"))


@pytest.mark.parametrize("key", ["{not-a-guid}", "1B2C3D4E-5F60-7182-93A4-B5C6D7E8F901", ""])
def test_invalid_fontkey_or_mismatched_embed_id_is_rejected(key):
    assert not _check(_with_font(key=key))
    assert not _check(_with_font(embed_id="rId9"))


def test_real_nested_zip_still_rejected_even_when_named_as_embedded_font():
    parts = _with_font(font=_archive({"inside.txt": b"nested"}))
    with pytest.raises(guard.OfficePackageError):
        guard.inspect_docx_package(io.BytesIO(_archive(parts)), filename="fixture.docx")


# ---------------------------------------------------------------------------------------------
# 常规 XLSX 工作簿（2026-11-23）：与 DOCX 同一套限制，只认被动的工作簿结构
# ---------------------------------------------------------------------------------------------

SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
SHEET_PREFIX = "application/vnd.openxmlformats-officedocument.spreadsheetml."


def _xlsx_parts() -> dict[str, bytes]:
    """The shape of a normal WPS/Excel workbook: three sheets, shared strings, styles, theme, document properties; no drawings."""
    content = ET.Element(f"{{{guard.CONTENT_NS}}}Types")
    for extension, content_type in (("rels", guard.REL_CONTENT_TYPE), ("xml", "application/xml")):
        ET.SubElement(content, f"{{{guard.CONTENT_NS}}}Default", Extension=extension, ContentType=content_type)
    types = {
        "docProps/app.xml": "application/vnd.openxmlformats-officedocument.extended-properties+xml",
        "docProps/core.xml": "application/vnd.openxmlformats-package.core-properties+xml",
        "docProps/custom.xml": "application/vnd.openxmlformats-officedocument.custom-properties+xml",
        "xl/sharedStrings.xml": SHEET_PREFIX + "sharedStrings+xml",
        "xl/styles.xml": SHEET_PREFIX + "styles+xml",
        "xl/theme/theme1.xml": "application/vnd.openxmlformats-officedocument.theme+xml",
        "xl/workbook.xml": guard.SHEET_MAIN_CONTENT_TYPE,
        **{f"xl/worksheets/sheet{n}.xml": SHEET_PREFIX + "worksheet+xml" for n in (1, 2, 3)},
    }
    for name, content_type in types.items():
        ET.SubElement(content, f"{{{guard.CONTENT_NS}}}Override", PartName="/" + name, ContentType=content_type)
    core = "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties"
    office = guard.OFFICE_REL_PREFIXES[0]
    package_rels = ET.Element(f"{{{guard.REL_NS}}}Relationships")
    for number, (target, relation_type) in enumerate((("xl/workbook.xml", office + "officeDocument"), ("docProps/core.xml", core),
                                                       ("docProps/app.xml", office + "extended-properties"),
                                                       ("docProps/custom.xml", office + "custom-properties")), 1):
        ET.SubElement(package_rels, f"{{{guard.REL_NS}}}Relationship", Id=f"rId{number}", Type=relation_type, Target=target)
    book_rels = ET.Element(f"{{{guard.REL_NS}}}Relationships")
    for number, (target, relation_type) in enumerate((("worksheets/sheet1.xml", "worksheet"), ("worksheets/sheet2.xml", "worksheet"),
                                                       ("worksheets/sheet3.xml", "worksheet"), ("sharedStrings.xml", "sharedStrings"),
                                                       ("styles.xml", "styles"), ("theme/theme1.xml", "theme")), 1):
        ET.SubElement(book_rels, f"{{{guard.REL_NS}}}Relationship", Id=f"rId{number}", Type=office + relation_type, Target=target)
    rel_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    sheets = "".join(f'<sheet name="Sheet{n}" sheetId="{n}" r:id="rId{n}"/>' for n in (1, 2, 3))
    return {
        "[Content_Types].xml": _xml(content),
        "_rels/.rels": _xml(package_rels),
        "xl/_rels/workbook.xml.rels": _xml(book_rels),
        "xl/workbook.xml": f'<workbook xmlns="{SHEET_NS}" xmlns:r="{rel_ns}"><sheets>{sheets}</sheets></workbook>'.encode(),
        **{f"xl/worksheets/sheet{n}.xml": f'<worksheet xmlns="{SHEET_NS}"><sheetData/></worksheet>'.encode() for n in (1, 2, 3)},
        "xl/sharedStrings.xml": f'<sst xmlns="{SHEET_NS}" count="1" uniqueCount="1"><si><t>现场照片</t></si></sst>'.encode(),
        "xl/styles.xml": f'<styleSheet xmlns="{SHEET_NS}"/>'.encode(),
        "xl/theme/theme1.xml": b'<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"/>',
        "docProps/core.xml": b'<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"/>',
        "docProps/app.xml": b'<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"/>',
        "docProps/custom.xml": b'<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/custom-properties"/>',
    }


def _xcheck(parts: dict[str, bytes], filename: str = "fixture.xlsx", **limits: object) -> bool:
    return guard.is_safe_office_package(io.BytesIO(_archive(parts)), filename=filename, **limits)


def test_a_normal_nonmacro_xlsx_workbook_is_accepted_and_the_stream_is_restored():
    stream = io.BytesIO(_archive(_xlsx_parts()))
    stream.seek(7)
    summary = guard.inspect_xlsx_package(stream, filename="现场照片.xlsx")
    assert summary["documentType"] == "XLSX" and summary["mainPart"] == "xl/workbook.xml" and stream.tell() == 7
    assert guard.is_safe_office_package(stream, filename="现场照片.xlsx")


@pytest.mark.parametrize("filename", ["fixture.zip", "fixture.docx", "fixture", "fixture.xlsm"])
def test_an_xlsx_package_must_carry_the_xlsx_name_and_a_docx_name_never_passes_an_xlsx_package(filename):
    assert _xcheck(_xlsx_parts(), filename) is False
    assert guard.is_safe_office_package(io.BytesIO(_archive(_parts())), filename="fixture.xlsx") is False   # Word 包不能借 .xlsx 名通过


def test_xlsx_macros_external_links_ole_controls_charts_and_unknown_binary_parts_are_rejected():
    def with_override(name, content_type, data=b"<x/>"):
        parts = _xlsx_parts()
        root = ET.fromstring(parts["[Content_Types].xml"])
        ET.SubElement(root, f"{{{guard.CONTENT_NS}}}Override", PartName="/" + name, ContentType=content_type)
        parts["[Content_Types].xml"] = _xml(root)
        parts[name] = data
        return parts
    assert _xcheck(with_override("xl/vbaProject.bin", "application/vnd.ms-office.vbaProject", b"\x00")) is False
    assert _xcheck(with_override("xl/charts/chart1.xml", SHEET_PREFIX.replace("spreadsheetml.", "drawingml.") + "chart+xml")) is False
    assert _xcheck(with_override("xl/externalLinks/externalLink1.xml", SHEET_PREFIX + "externalLink+xml")) is False
    assert _xcheck(with_override("xl/embeddings/oleObject1.bin", "application/vnd.openxmlformats-officedocument.oleObject", b"\x00")) is False
    macro = _xlsx_parts()
    macro["[Content_Types].xml"] = macro["[Content_Types].xml"].replace(guard.SHEET_MAIN_CONTENT_TYPE.encode(),
                                                                         b"application/vnd.ms-excel.sheet.macroEnabled.main+xml")
    assert _xcheck(macro) is False
    for tag in ("oleObjects", "controls", "externalReferences"):
        parts = _xlsx_parts()
        parts["xl/worksheets/sheet1.xml"] = f'<worksheet xmlns="{SHEET_NS}"><sheetData/><{tag}/></worksheet>'.encode()
        assert _xcheck(parts) is False


def test_xlsx_keeps_the_zip_limits_nested_zip_encryption_external_loading_and_the_workbook_structure_checks():
    nested = _xlsx_parts()
    nested["xl/worksheets/sheet2.xml"] = _archive({"inside.txt": b"nested"})
    assert _xcheck(nested) is False
    no_book = _xlsx_parts()
    no_book["xl/workbook.xml"] = f'<workbook xmlns="{SHEET_NS}"><sheets/></workbook>'.encode()
    assert _xcheck(no_book) is False
    external = _xlsx_parts()
    rels = ET.fromstring(external["xl/_rels/workbook.xml.rels"])
    ET.SubElement(rels, f"{{{guard.REL_NS}}}Relationship", Id="rId99", Type=guard.OFFICE_REL_PREFIXES[0] + "image",
                  Target="http://example.invalid/x.png", TargetMode="External")
    external["xl/_rels/workbook.xml.rels"] = _xml(rels)
    assert _xcheck(external) is False                                          # 外部图片加载不是被动超链接
    assert _xcheck(_xlsx_parts(), max_entries=3) is False                      # 调用方可收紧限制
    assert guard.is_safe_office_package(io.BytesIO(_archive(_xlsx_parts())), filename="a.xlsx", max_entries=500)
    bomb = _xlsx_parts()
    bomb["xl/sharedStrings.xml"] = f'<sst xmlns="{SHEET_NS}">'.encode() + b"<si><t>" + b"0" * 6_000_000 + b"</t></si></sst>"
    assert _xcheck(bomb, max_ratio=20) is False
    raw = bytearray(_archive(_xlsx_parts(), compression=zipfile.ZIP_STORED))
    struct.pack_into("<H", raw, 6, struct.unpack_from("<H", raw, 6)[0] | 1)         # 本地头与中央目录都标加密位
    central = raw.index(b"PK\x01\x02")
    struct.pack_into("<H", raw, central + 8, struct.unpack_from("<H", raw, central + 8)[0] | 1)
    assert guard.is_safe_office_package(io.BytesIO(bytes(raw)), filename="a.xlsx") is False


# ---- 旧格式 Office（OLE2）自带的主题数据是一小段 ZIP，不是嵌套 ZIP ----

def _theme(extra=None):
    parts = {"[Content_Types].xml": b"<Types/>", "_rels/.rels": b"<Relationships/>", "theme/theme/themeManager.xml": b"<a/>",
             "theme/theme/theme1.xml": b"<theme/>", "theme/theme/_rels/themeManager.xml.rels": b"<Relationships/>"}
    return _archive({**parts, **(extra or {})})


def _legacy(*inner, magic=bytes.fromhex("D0CF11E0A1B11AE1"), order=0xFFFE):
    head = magic + b"\0" * 16 + struct.pack("<HHHH", 0x3E, 3, order, 9)
    return head.ljust(4096, b"\0") + b"".join(item + b"\0" * 512 for item in inner)


def _outer(tmp_path, name, payload):
    path = tmp_path / "outer.zip"
    path.write_bytes(_archive({"材料/" + name: payload, "报告.pdf": b"%PDF-1.4"}))
    return path


@pytest.mark.parametrize("name", ["营业执照.xls", "委托书.DOC"])
def test_legacy_office_with_its_own_theme_is_not_a_nested_zip(tmp_path, name):
    import scripts.source_intake as source

    payload = _legacy(_theme())
    assert zipfile.is_zipfile(io.BytesIO(payload))                       # 正是它触发了误拒
    outer = _outer(tmp_path, name, payload)
    assert source.inspect_zip_package(outer)["fileCount"] == 2
    assert source.safe_extract_package(outer, tmp_path / "out")["fileCount"] == 2
    assert (tmp_path / "out" / "材料" / name).read_bytes() == payload


NESTED = _archive({"inside.txt": b"nested"})


@pytest.mark.parametrize("name,payload", [
    ("改名.xls", NESTED),
    ("改名主题.xls", _theme()),
    ("尾部拼接.xls", _legacy() + NESTED),
    ("主题后再拼接.xls", _legacy(_theme()) + NESTED),
    ("主题前藏一个.xls", _legacy(NESTED, _theme())),
    ("主题里夹带.xls", _legacy(_theme({"theme/theme/payload.exe": b"MZ"}))),
    ("文件头字段不对.xls", _legacy(_theme(), order=0)),
    ("别的扩展名.bin", _legacy(_theme())),
    ("真嵌套.zip", NESTED),
], ids=lambda value: value if isinstance(value, str) else "payload")
def test_real_nested_zip_is_still_refused_next_to_the_legacy_office_rule(tmp_path, name, payload):
    import scripts.source_intake as source

    outer = _outer(tmp_path, name, payload)
    with pytest.raises(source.SourceIntakeError, match="嵌套 ZIP"):
        source.inspect_zip_package(outer)
    with pytest.raises(source.SourceIntakeError, match="嵌套 ZIP"):
        source.safe_extract_package(outer, tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("name,payload", [
    ("主题部件里是 ZIP.xls", _legacy(_theme({"theme/theme/theme1.xml": NESTED}))),
    ("主题部件不是 XML.xls", _legacy(_theme({"theme/theme/theme1.xml": b"MZ\0\0"}))),
    ("主题部件超过 XML 上限.xls", _legacy(_theme({"theme/theme/theme1.xml": b"<" + b" " * (guard.MAX_XML_BYTES + 1)}))),
    ("缺主题主部件.ppt", _legacy(_archive({"[Content_Types].xml": b"<Types/>", "_rels/.rels": b"<Relationships/>"}))),
    ("OLE 版本字段不对.doc", _legacy(_theme()).replace(struct.pack("<HH", 3, 0xFFFE), struct.pack("<HH", 5, 0xFFFE), 1)),
], ids=lambda value: value if isinstance(value, str) else "payload")
def test_legacy_rule_is_limited_to_a_plain_theme(tmp_path, name, payload):
    import scripts.source_intake as source

    outer = _outer(tmp_path, name, payload)
    with pytest.raises(source.SourceIntakeError, match="嵌套 ZIP"):
        source.inspect_zip_package(outer)
    with pytest.raises(source.SourceIntakeError, match="嵌套 ZIP"):
        source.safe_extract_package(outer, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_legacy_rule_accepts_ppt_and_restores_the_stream_position():
    payload = _legacy(_theme())
    stream = io.BytesIO(payload)
    stream.seek(7)
    assert guard.is_safe_office_package(stream, filename="汇报.ppt", max_member_bytes=len(payload))
    assert stream.tell() == 7
    assert guard.is_safe_office_package(io.BytesIO(payload), filename="汇报.ppt", max_member_bytes=len(payload) - 1) is False
    assert guard.is_safe_office_package(io.BytesIO(payload), filename="汇报.ppt", max_member_bytes=0) is False


def _local_only(parts):
    """只有本地文件头和数据、没有中央目录和结尾记录的 ZIP 片段。"""
    raw = _archive(parts)
    return raw[:raw.index(b"PK\x01\x02")]


@pytest.mark.parametrize("name,payload", [      # 独验应改项 3：主题部件只看开头是“<”时会放过的构造
    ("尖括号后藏 ZIP 再接数据.xls", _legacy(_theme({"theme/theme/theme1.xml": b"<" + NESTED + bytes(range(256)) * 280}))),
    ("尖括号后接二进制.xls", _legacy(_theme({"theme/theme/theme1.xml": b"<\x00\x01\x02\xff\xfe"}))),
    ("根元素后夹带内容.xls", _legacy(_theme({"theme/theme/theme1.xml": b"<theme/>" + NESTED}))),
    ("主题前藏无结尾记录的 ZIP.xls", _legacy(_local_only({"inside.txt": b"nested"}), _theme())),
    ("主题后接 RAR.xls", _legacy(_theme(), b"Rar!\x1a\x07\x01\x00" + b"\x00" * 64)),
    ("主题后接 7z.xls", _legacy(_theme(), b"7z\xbc\xaf\x27\x1c\x00\x04" + b"\x00" * 64)),
    ("主题部件含 DTD.xls", _legacy(_theme({"theme/theme/theme1.xml": b'<!DOCTYPE a [<!ENTITY x "y">]><a>&x;</a>'}))),
], ids=lambda value: value if isinstance(value, str) else "payload")
def test_legacy_theme_parts_must_be_complete_xml_documents(tmp_path, name, payload):
    import scripts.source_intake as source

    outer = _outer(tmp_path, name, payload)
    with pytest.raises(source.SourceIntakeError, match="嵌套 ZIP"):
        source.inspect_zip_package(outer)
    with pytest.raises(source.SourceIntakeError, match="嵌套 ZIP"):
        source.safe_extract_package(outer, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_a_realistic_legacy_theme_with_declarations_and_namespaces_is_accepted():
    declared = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'
    theme = _theme({
        "[Content_Types].xml": declared + b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                               b'<Default Extension="xml" ContentType="application/xml"/></Types>',
        "theme/theme/theme1.xml": b"\xef\xbb\xbf" + declared + b'<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                                  b'name="Office"><a:themeElements/></a:theme>\r\n',
    })
    payload = _legacy(theme)
    assert guard.is_safe_office_package(io.BytesIO(payload), filename="营业执照.xls", max_member_bytes=len(payload))

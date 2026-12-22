from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tomllib
import types
import unicodedata
import uuid
from collections import Counter
from collections.abc import Mapping
from contextlib import contextmanager, nullcontext, suppress
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic, sleep
from typing import Any

if __package__:
    from . import write_guard
    from .workflow_reporting import describe_case, timing_projection
else:
    import write_guard
    from workflow_reporting import describe_case, timing_projection

WORKSPACE_SCHEMA = "CaseWaterlineV1"
WORKSPACE_CONFIG_NAME = "workspace.toml"
WATERLINE_JSON_NAME = "案卷水位记录.json"
WATERLINE_XLSX_NAME = "案卷水位记录表.xlsx"
PROJECT_NO = re.compile(r"^\d{8}[A-Z]\d{9}$")
SHA256 = re.compile(r"^sha256:[a-f0-9]{64}$")
SAFE_NAME = re.compile(r"^[^<>:\"/\\|?*\x00-\x1f]{1,120}$")
ARCHIVE_GENERATION = re.compile(r"^\d{8}T\d{6}Z-[a-f0-9]{12}$")
DOCUMENT_SUBSET_DIR = "文书子集"  # 已处理案卷/<项目>/ 下的保留目录：只复制的已确认文书子集，不是归档代际
DOCUMENT_SUBSET_LEAF = re.compile(r"^[a-f0-9]{64}$")
TERMINAL_BATCH_STATES = {
    "COMPLETE",
    "COMPLETED",
    "FINALIZED",
    "READY_FOR_COMPOSE",
    "READY_FOR_ORGANIZATION",
    "ACCEPTANCE_COMPLETE",
    "STABLE",
}
WATERLINE_LOCK_TIMEOUT_SECONDS = 10.0
WATERLINE_LOCK_POLL_SECONDS = 0.05


class WorkspaceStateError(RuntimeError):
    """A workspace boundary, state, or persistence operation was rejected."""


def _utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _timestamp_slug(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise WorkspaceStateError("核验时间必须是 ISO 8601 时间") from error
    if parsed.tzinfo is None:
        raise WorkspaceStateError("核验时间必须包含时区")
    return parsed.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _absolute_path(value: str | os.PathLike[str], label: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        raise WorkspaceStateError(f"{label}必须是绝对路径")
    return Path(os.path.abspath(path))


def _is_reparse(path: Path) -> bool:
    try:
        metadata = path.lstat()
    except OSError as error:
        raise WorkspaceStateError(f"无法检查路径：{path}") from error
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return path.is_symlink() or bool(getattr(metadata, "st_file_attributes", 0) & reparse_flag)


def _reject_reparse_chain(path: Path, label: str) -> None:
    for candidate in (path, *path.parents):
        if not (candidate.exists() or candidate.is_symlink()):
            continue
        if _is_reparse(candidate):
            raise WorkspaceStateError(f"{label}不允许符号链接、联接或其他重解析点：{candidate}")


def _inside_or_equal(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _discover_repository(path: Path) -> Path | None:
    for candidate in (path, *path.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def secure_workspace_root(value: str | os.PathLike[str]) -> Path:
    """Validate a business workspace root without following reparse points."""

    root = _absolute_path(value, "工作根目录")
    _reject_reparse_chain(root, "工作根目录")
    if root.exists() and not root.is_dir():
        raise WorkspaceStateError("工作根目录必须是目录")

    skill_root = Path(__file__).absolute().parents[1]
    repository_root = _discover_repository(skill_root)
    forbidden = {skill_root}
    if repository_root is not None:
        forbidden.add(repository_root)
    for item in forbidden:
        absolute = Path(os.path.abspath(item))
        if _inside_or_equal(root, absolute) or _inside_or_equal(absolute, root):
            raise WorkspaceStateError("工作根目录不得位于或包含代码/Skill 仓库")

    containing_repo = _discover_repository(root if root.exists() else root.parent)
    if containing_repo is not None and _inside_or_equal(root, containing_repo):
        raise WorkspaceStateError(f"工作根目录不得位于代码仓库：{containing_repo}")
    return root


def secure_download_dir(value: str | os.PathLike[str]) -> Path:
    path = _absolute_path(value, "下载目录")
    _reject_reparse_chain(path, "下载目录")
    if not path.is_dir():
        raise WorkspaceStateError(f"下载目录不存在或不是目录：{path}")
    return path


def default_workspace_config_path() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    root = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
    root = _absolute_path(root, "LOCALAPPDATA")
    return root / "xf-product-case-registry" / WORKSPACE_CONFIG_NAME


@dataclass(frozen=True, slots=True)
class WorkspaceConfig:
    work_root: Path
    download_dir: Path
    config_path: Path
    identity_root: Path | None = None
    reference_roots: tuple[Path, ...] = ()


@dataclass(frozen=True, slots=True)
class BusinessLayout:
    root: Path
    raw_root: Path
    capture_screenshots: Path
    pending_cases: Path
    completed_cases: Path
    work_root: Path
    capture_batches: Path
    verification_records: Path
    history_workspaces: Path
    templates: Path
    waterline_json: Path
    waterline_xlsx: Path
    identity_root: Path | None = None
    reference_roots: tuple[Path, ...] = ()

    @classmethod
    def from_root(
        cls, root: str | os.PathLike[str], *, identity_root: Path | None = None,
        reference_roots: tuple[Path, ...] = (),
    ) -> BusinessLayout:
        root_path = secure_workspace_root(root)
        raw_root = root_path / "原始案卷"
        work_root = root_path / "工作区"
        return cls(
            root=root_path,
            raw_root=raw_root,
            capture_screenshots=raw_root / "案卷目录截图",
            pending_cases=raw_root / "待处理案卷",
            completed_cases=raw_root / "已处理案卷",
            work_root=work_root,
            capture_batches=work_root / "采集批次",
            verification_records=work_root / "核验记录",
            history_workspaces=work_root / "历史工作区",
            templates=root_path / "资料模板",
            waterline_json=root_path / WATERLINE_JSON_NAME,
            waterline_xlsx=root_path / WATERLINE_XLSX_NAME,
            identity_root=secure_workspace_root(identity_root) if identity_root else None,
            reference_roots=tuple(secure_workspace_root(p) for p in reference_roots),
        )

    def accepts_recorded_root(self, value: str | os.PathLike[str]) -> bool:
        return isinstance(value, (str, os.PathLike)) and Path(value) in {
            self.root, self.identity_root, *self.reference_roots,
        }

    def resolve_recorded_path(self, value: str | os.PathLike[str]) -> Path:
        """Resolve an immutable historical reference against the verified access root."""
        path = _absolute_path(value, "历史业务路径")
        if _inside_or_equal(path, self.root):
            return path
        for reference in (self.identity_root, *self.reference_roots):
            if reference and _inside_or_equal(path, reference):
                return self.root / path.relative_to(reference)
        raise WorkspaceStateError("历史业务路径超出当前逻辑资料根")

    def project_recorded_paths(self, value: Any) -> Any:
        """Project stored file references in memory; leave evidence bytes and hashes intact."""
        if isinstance(value, list):
            return [self.project_recorded_paths(item) for item in value]
        if not isinstance(value, dict):
            return value
        result = {}
        for key, item in value.items():
            if key in {"sourceRoot", "sourceInput", "absolutePath", "workDir"} and isinstance(
                item, str
            ):
                try:
                    result[key] = str(self.resolve_recorded_path(item))
                    continue
                except WorkspaceStateError:
                    pass  # Existing per-operation boundary checks still reject unrelated inputs.
            result[key] = self.project_recorded_paths(item)
        return result

    def batch_dir(self, batch_id: str) -> Path:
        return self.capture_batches / _safe_component(batch_id, "批次编号")

    def pending_case_dir(self, project_no: str) -> Path:
        return self.pending_cases / _project_no(project_no)

    def completed_case_dir(self, project_no: str) -> Path:
        return self.completed_cases / _project_no(project_no)

    def work_case_dir(self, project_no: str) -> Path:
        return self.work_root / _project_no(project_no)


def _safe_component(value: str, label: str) -> str:
    normalized = unicodedata.normalize("NFC", value.strip())
    if normalized in {"", ".", ".."} or not SAFE_NAME.fullmatch(normalized):
        raise WorkspaceStateError(f"{label}不安全")
    return normalized


def _project_no(value: str) -> str:
    normalized = value.strip().upper()
    if not PROJECT_NO.fullmatch(normalized):
        raise WorkspaceStateError("项目编号格式不正确")
    return normalized


def _required_directories(layout: BusinessLayout) -> tuple[Path, ...]:
    return (
        layout.raw_root,
        layout.capture_screenshots,
        layout.pending_cases,
        layout.completed_cases,
        layout.work_root,
        layout.capture_batches,
        layout.verification_records,
        layout.history_workspaces,
        layout.templates,
    )


def ensure_workspace_layout(layout: BusinessLayout) -> BusinessLayout:
    layout.root.mkdir(parents=True, exist_ok=True)
    _reject_reparse_chain(layout.root, "工作根目录")
    for path in _required_directories(layout):
        if path.exists() and (_is_reparse(path) or not path.is_dir()):
            raise WorkspaceStateError(f"工作目录必须是非重解析点目录：{path}")
        path.mkdir(parents=True, exist_ok=True)
        if _is_reparse(path):
            raise WorkspaceStateError(f"工作目录不允许重解析点：{path}")
    return layout


def _config_path(value: str | os.PathLike[str] | None) -> Path:
    path = (
        default_workspace_config_path() if value is None else _absolute_path(value, "工作配置路径")
    )
    _reject_reparse_chain(path, "工作配置路径")
    if path.exists() and not path.is_file():
        raise WorkspaceStateError("工作配置必须是普通文件")
    return path


def _toml_string(value: Path) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def _atomic_bytes(path: Path, content: bytes, *, overwrite: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _reject_reparse_chain(path.parent, "写入目录")
    if path.exists() and _is_reparse(path):
        raise WorkspaceStateError(f"不允许写入重解析点：{path}")
    if not overwrite and path.exists():
        raise WorkspaceStateError(f"目标已存在，拒绝覆盖：{path}")
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    if overwrite:                       # the expected result is journaled (when a write guard is active) before the file changes
        write_guard.note_replace(path, content)
    else:
        write_guard.note_file(path, hashlib.sha256(content).hexdigest())
    try:
        with temporary.open("xb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if overwrite:
            os.replace(temporary, path)
        else:
            try:
                if os.name == "nt":
                    # Windows 同卷 rename 不覆盖现有目标，且可用于不支持硬链接的 exFAT。
                    os.rename(temporary, path)
                else:
                    os.link(temporary, path)
            except FileExistsError as error:
                raise WorkspaceStateError(f"目标已存在，拒绝覆盖：{path}") from error
    except WorkspaceStateError:
        raise
    except OSError as error:
        raise WorkspaceStateError(f"无法安全写入：{path}") from error
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)


def _read_raw_config(path: Path) -> dict[str, Any]:
    try:
        value = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as error:
        raise WorkspaceStateError(f"工作配置不存在：{path}") from error
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as error:
        raise WorkspaceStateError(f"工作配置无法读取或 TOML 格式错误：{path}") from error
    section = value.get("workspace")
    if not isinstance(section, dict):
        raise WorkspaceStateError("工作配置必须包含 [workspace] 段")
    return section


def read_workspace_config(
    config_path: str | os.PathLike[str] | None = None, *, require_download_dir: bool = True
) -> WorkspaceConfig:
    path = _config_path(config_path)
    section = _read_raw_config(path)
    root_value, download_value = section.get("root"), section.get("download_dir")
    if not isinstance(root_value, str) or not root_value.strip():
        raise WorkspaceStateError("workspace.root 不能为空")
    if not isinstance(download_value, str) or not download_value.strip():
        raise WorkspaceStateError("workspace.download_dir 不能为空")
    identity_value = section.get("identity_root")
    if identity_value is not None and (not isinstance(identity_value, str) or not identity_value):
        raise WorkspaceStateError("workspace.identity_root 必须是明确的历史资料根")
    reference_values = section.get("reference_roots", [])
    if not isinstance(reference_values, list) or any(
        not isinstance(p, str) or not p for p in reference_values
    ):
        raise WorkspaceStateError("workspace.reference_roots 必须是历史访问根数组")
    # 纯本地读取只需保留配置里的下载目录值；缺失、普通文件或重解析路径留给真正下载的命令校验。
    downloads = (
        secure_download_dir(download_value)
        if require_download_dir
        else _absolute_path(download_value, "下载目录")
    )
    return WorkspaceConfig(
        secure_workspace_root(root_value), downloads, path,
        secure_workspace_root(identity_value) if identity_value else None,
        tuple(secure_workspace_root(p) for p in reference_values),
    )


def _has_active_batches(layout: BusinessLayout) -> bool:
    if not layout.capture_batches.is_dir():
        return False
    for child in layout.capture_batches.iterdir():
        if _is_reparse(child):
            raise WorkspaceStateError(f"采集批次不允许重解析点：{child}")
        if not child.is_dir():
            return True
        state: str | None = None
        for name in ("browser-capture.json", "capture.json", "BrowserCaptureV1.json"):
            candidate = child / name
            if not candidate.is_file():
                continue
            try:
                payload = json.loads(candidate.read_text(encoding="utf-8-sig"))
                raw_state = payload.get("status") or payload.get("state")
                state = raw_state.upper() if isinstance(raw_state, str) else None
            except (OSError, UnicodeError, json.JSONDecodeError):
                state = None
            break
        if state not in TERMINAL_BATCH_STATES:
            return True
    return False


def _configure_guard_layout(arguments: dict[str, Any]) -> Any:
    """r8: configuring a work root that already holds a business root (its ``运行记录``) is a write of production state (the layout, the waterline and
    the pointer every later command follows) and needs a bound execution or a maintenance authorisation. A root that does not exist yet has nothing
    to protect: this raises for it, and the call is left to its own validation."""
    root = Path(os.path.abspath(os.fspath(arguments["work_root"])))
    if not (root / GUARD_RUNTIME_DIR).is_dir():
        raise WorkspaceStateError("新工作根还没有业务状态可保护")
    return types.SimpleNamespace(root=root)


@write_guard.guarded_call("workspace.configure", layout_of=_configure_guard_layout, targets_of=lambda a: [write_guard.target_key("workspace-config", "root")])
def configure_workspace(
    *,
    work_root: str | os.PathLike[str],
    download_dir: str | os.PathLike[str] | None = None,
    config_path: str | os.PathLike[str] | None = None,
) -> WorkspaceConfig:
    if work_root is None:
        raise WorkspaceStateError("配置工作根时必须显式提供 work_root")
    path = _config_path(config_path)
    root = secure_workspace_root(work_root)
    identity_root = None
    reference_roots = ()
    if path.exists():
        previous = read_workspace_config(path)
        if previous.work_root == root:
            identity_root = previous.identity_root
            reference_roots = previous.reference_roots
        if previous.work_root != root and _has_active_batches(
            BusinessLayout.from_root(previous.work_root)
        ):
            raise WorkspaceStateError("旧工作根仍有未完成采集批次，不得跨根续跑")

    # 下载目录只在确实要写入配置时校验，先于它报告更根本的批次冲突。
    if download_dir is None:
        download_dir = Path.home() / "Downloads"
    downloads = secure_download_dir(download_dir)

    fresh = not (root / GUARD_RUNTIME_DIR).is_dir()              # r8: a root without business state is bootstrapped without authorisation
    with write_guard.bootstrapping(root / GUARD_RUNTIME_DIR) if fresh else nullcontext():
        layout = ensure_workspace_layout(BusinessLayout.from_root(
            root, identity_root=identity_root, reference_roots=reference_roots
        ))
        initialize_legacy_waterline(layout)
    content = (
        "# 仅保存本地业务目录；不得写入账号、密码、Cookie 或令牌。\n"
        "[workspace]\n"
        f"root = {_toml_string(root)}\n"
        f"download_dir = {_toml_string(downloads)}\n"
        + (f"identity_root = {_toml_string(identity_root)}\n" if identity_root else "")
        + ("reference_roots = [" + ", ".join(_toml_string(p) for p in reference_roots) + "]\n"
           if reference_roots else "")
    )
    _atomic_bytes(path, content.encode("utf-8"))
    return WorkspaceConfig(root, downloads, path, identity_root, reference_roots)


def switch_mirror_access(
    *, work_root: str | os.PathLike[str], config_path: str | os.PathLike[str] | None = None
) -> dict[str, Any]:
    """Change only the access configuration after proving both existing trees identical."""
    config, previous = resolve_workspace(config_path=config_path, require_download_dir=False)
    target_root = secure_workspace_root(work_root)
    if target_root == previous.root:
        raise WorkspaceStateError("目标已经是当前主操作根，无需重复切换")
    if _inside_or_equal(target_root, previous.root) or _inside_or_equal(previous.root, target_root):
        raise WorkspaceStateError("同步资料入口不能互相包含")
    identity_root = previous.identity_root or previous.root
    reference_roots = tuple(sorted(
        {identity_root, previous.root, *previous.reference_roots}, key=str
    ))
    target = BusinessLayout.from_root(
        target_root, identity_root=identity_root, reference_roots=reference_roots
    )
    for layout in (previous, target):
        if any(not p.is_dir() for p in _required_directories(layout)):
            raise WorkspaceStateError("两端必须已有完整业务布局，不能在切换时初始化或复制")
        load_waterline(layout)
    config_before = config.config_path.read_bytes()

    def inventory(root: Path) -> dict[str, Path]:
        files = {}
        for directory, children, names in os.walk(root, followlinks=False):
            for name in [*children, *names]:
                _reject_reparse_chain(Path(directory) / name, "同步资料树")
            for name in names:
                item = Path(directory) / name
                relative = item.relative_to(root).as_posix()
                if relative != ".case-waterline.lock" and not relative.startswith(f"{GUARD_RUNTIME_DIR}/{write_guard.GUARD_DIR}/"):
                    files[relative] = item
        return files

    def digest(path: Path) -> str:
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()

    with _waterline_lock(previous), _waterline_lock(target):
        source_files, target_files = inventory(previous.root), inventory(target.root)
        if source_files.keys() != target_files.keys():
            raise WorkspaceStateError("同步两端文件集合不一致，未切换主操作根")
        tree_hash = hashlib.sha256()
        byte_count = 0
        checked_stats = {}
        for relative in sorted(source_files):
            left, right = source_files[relative], target_files[relative]
            left_before, right_before = left.stat(), right.stat()
            left_digest, right_digest = digest(left), digest(right)
            left_after, right_after = left.stat(), right.stat()
            if (
                (left_before.st_size, left_before.st_mtime_ns)
                != (left_after.st_size, left_after.st_mtime_ns)
                or (right_before.st_size, right_before.st_mtime_ns)
                != (right_after.st_size, right_after.st_mtime_ns)
                or left_digest != right_digest
            ):
                raise WorkspaceStateError(f"同步内容不一致或核验期间发生变化：{relative}")
            byte_count += left_after.st_size
            tree_hash.update(f"{relative}\0{left_digest}\n".encode())
            checked_stats[relative] = (
                (left_after.st_size, left_after.st_mtime_ns),
                (right_after.st_size, right_after.st_mtime_ns),
            )
        if (
            inventory(previous.root).keys() != source_files.keys()
            or inventory(target.root).keys() != target_files.keys()
        ):
            raise WorkspaceStateError("核验期间文件集合发生变化，未切换")
        for relative, expected in checked_stats.items():
            current = tuple(
                (metadata.st_size, metadata.st_mtime_ns)
                for metadata in (source_files[relative].stat(), target_files[relative].stat())
            )
            if current != expected:
                raise WorkspaceStateError(f"核验期间已检查文件发生变化，未切换：{relative}")
        if config.config_path.read_bytes() != config_before:
            raise WorkspaceStateError("核验期间工作配置发生变化，未切换")
        if digest(previous.waterline_json) != digest(target.waterline_json):
            raise WorkspaceStateError("切换前水位不一致，未切换")
        content = (
            "# 主操作入口与历史逻辑身份分开保存；原始业务证据不改写。\n[workspace]\n"
            f"root = {_toml_string(target.root)}\n"
            f"download_dir = {_toml_string(config.download_dir)}\n"
            f"identity_root = {_toml_string(identity_root)}\n"
            + "reference_roots = [" + ", ".join(_toml_string(p) for p in reference_roots) + "]\n"
        )
        _atomic_bytes(config.config_path, content.encode("utf-8"))
    return {
        "status": "ACCESS_ROOT_SWITCHED", "previousWorkRoot": str(previous.root),
        "workRoot": str(target.root), "identityRoot": str(identity_root),
        "verifiedFiles": len(source_files), "verifiedBytesPerSide": byte_count,
        "treeSha256": tree_hash.hexdigest(), "businessFilesRewritten": False,
        "excludedCoordinationFiles": [".case-waterline.lock"],
        "configPath": str(config.config_path), "verifiedAt": _utc_now(),
    }


def resolve_workspace(
    *,
    work_root: str | os.PathLike[str] | None = None,
    download_dir: str | os.PathLike[str] | None = None,
    config_path: str | os.PathLike[str] | None = None,
    create_layout: bool = False,
    require_download_dir: bool = True,
) -> tuple[WorkspaceConfig, BusinessLayout]:
    path = _config_path(config_path)
    stored: WorkspaceConfig | None = None
    if path.exists():
        stored = read_workspace_config(path, require_download_dir=require_download_dir)
    if work_root is None and stored is None:
        raise WorkspaceStateError("未配置工作根；请先执行 workspace configure")
    root = secure_workspace_root(work_root if work_root is not None else stored.work_root)
    raw_download = (
        download_dir
        if download_dir is not None
        else (stored.download_dir if stored is not None else Path.home() / "Downloads")
    )
    if require_download_dir:
        downloads = secure_download_dir(raw_download)
    else:
        # 纯本地查询不使用下载目录：目录存在则照常校验，缺失时不报错也不创建。
        try:
            downloads = secure_download_dir(raw_download)
        except WorkspaceStateError:
            downloads = _absolute_path(raw_download, "下载目录")
    identity_root = stored.identity_root if stored and root == stored.work_root else None
    reference_roots = stored.reference_roots if stored and root == stored.work_root else ()
    layout = BusinessLayout.from_root(
        root, identity_root=identity_root, reference_roots=reference_roots
    )
    if create_layout:
        ensure_workspace_layout(layout)
        initialize_legacy_waterline(layout)
    config = WorkspaceConfig(root, downloads, path, identity_root, reference_roots)
    return config, layout


def _new_waterline(layout: BusinessLayout) -> dict[str, Any]:
    return {
        "schemaVersion": WORKSPACE_SCHEMA,
        "workspaceRoot": str(layout.identity_root or layout.root),
        "updatedAt": _utc_now(),
        "cases": {},
    }


def _validate_waterline(layout: BusinessLayout, value: dict[str, Any]) -> dict[str, Any]:
    if value.get("schemaVersion") != WORKSPACE_SCHEMA:
        raise WorkspaceStateError("案卷水位 JSON 版本不支持")
    if not layout.accepts_recorded_root(value.get("workspaceRoot", "")):
        raise WorkspaceStateError("案卷水位 JSON 不属于当前工作根")
    cases = value.get("cases")
    if not isinstance(cases, dict):
        raise WorkspaceStateError("案卷水位 cases 必须是对象")
    for key, record in cases.items():
        if _project_no(key) != key or not isinstance(record, dict):
            raise WorkspaceStateError("案卷水位包含非法项目记录")
        if record.get("projectNo") != key:
            raise WorkspaceStateError(f"案卷水位项目编号不一致：{key}")
        if not isinstance(record.get("state"), str) or not record["state"]:
            raise WorkspaceStateError(f"案卷水位缺少状态：{key}")
    return value


GUARD_RUNTIME_DIR = "运行记录"


@contextmanager
def _waterline_lock(
    layout: BusinessLayout,
    timeout_seconds: float | None = None,
    *,
    project_no: str | None = None,
):
    """The waterline is one write target: the file lock below plus the same-target guard (durable intent, current generation, read-back
    of every file this critical section replaces) held together until the section ends.

    The file is shared by every case, so the physical lock alone cannot tell which case an unresolved project action concerns: a writer that
    knows its case passes ``project_no`` (its ``case:<项目号>`` target is then locked and checked with it) or already holds a case target; a
    whole-file writer that names no case stops while any project action of the data root is unresolved."""
    wait = WATERLINE_LOCK_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds
    if not Path(layout.root).is_dir():                       # the plain lock below reports a missing root
        with _waterline_file_lock(layout, timeout_seconds):
            yield
        return
    runtime = Path(layout.root) / GUARD_RUNTIME_DIR
    targets = [write_guard.target_key("waterline", "case-waterline")]
    if project_no:
        targets.append(write_guard.target_key("case", str(project_no).strip().upper()))
    with write_guard.guarded(runtime, targets, action=f"waterline:{uuid.uuid4().hex[:12]}", wait=max(0.0, wait)):
        if not project_no and not write_guard.holds_kind("case"):
            write_guard.refuse_unmapped_write(runtime, what="整文件水位写入")
        with _waterline_file_lock(layout, timeout_seconds):
            yield


@contextmanager
def _waterline_file_lock(
    layout: BusinessLayout,
    timeout_seconds: float | None = None,
):
    timeout_seconds = WATERLINE_LOCK_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds
    root = secure_workspace_root(layout.root)
    if not root.is_dir():
        raise WorkspaceStateError("工作根不存在，无法锁定案卷水位")
    if timeout_seconds < 0:
        raise WorkspaceStateError("案卷水位锁超时时间不得为负数")
    lock_path = root / ".case-waterline.lock"
    _reject_reparse_chain(lock_path, "案卷水位锁")
    if lock_path.exists() and (not lock_path.is_file() or _is_reparse(lock_path)):
        raise WorkspaceStateError("案卷水位锁必须是非重解析点普通文件")

    flags = os.O_RDWR | os.O_CREAT
    flags |= getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(lock_path, flags, 0o600)
    except OSError as error:
        raise WorkspaceStateError("无法打开案卷水位锁") from error

    stream = os.fdopen(descriptor, "r+b", buffering=0)
    acquired = False
    try:
        if _is_reparse(lock_path) or not lock_path.is_file():
            raise WorkspaceStateError("案卷水位锁在打开期间变为重解析点")
        if os.fstat(stream.fileno()).st_size < 1:
            stream.write(b"\0")
            stream.flush()
            os.fsync(stream.fileno())
        deadline = monotonic() + timeout_seconds
        while True:
            try:
                stream.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError as error:
                if monotonic() >= deadline:
                    raise WorkspaceStateError("等待案卷水位锁超时") from error
                sleep(WATERLINE_LOCK_POLL_SECONDS)
        yield
    finally:
        if acquired:
            stream.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        stream.close()


def load_waterline(layout: BusinessLayout) -> dict[str, Any]:
    _validated_workspace_path(
        layout.waterline_json,
        layout.root,
        "案卷水位 JSON",
        must_exist=layout.waterline_json.exists(),
    )
    if not layout.waterline_json.exists():
        return _new_waterline(layout)
    if _is_reparse(layout.waterline_json):
        raise WorkspaceStateError("案卷水位 JSON 不允许重解析点")
    try:
        value = json.loads(layout.waterline_json.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise WorkspaceStateError("案卷水位 JSON 无法读取或格式错误") from error
    if not isinstance(value, dict):
        raise WorkspaceStateError("案卷水位 JSON 顶层必须是对象")
    return _validate_waterline(layout, value)


def _save_waterline_unlocked(layout: BusinessLayout, value: Mapping[str, Any]) -> Path:
    _validated_workspace_path(
        layout.waterline_json,
        layout.root,
        "案卷水位 JSON",
        must_exist=layout.waterline_json.exists(),
    )
    data = deepcopy(dict(value))
    data["updatedAt"] = _utc_now()
    _validate_waterline(layout, data)
    encoded = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    _atomic_bytes(layout.waterline_json, encoded)
    return layout.waterline_json


def save_waterline(layout: BusinessLayout, value: Mapping[str, Any]) -> Path:
    with _waterline_lock(layout):
        return _save_waterline_unlocked(layout, value)


def _deep_merge(target: dict[str, Any], changes: Mapping[str, Any]) -> None:
    for key, value in changes.items():
        if isinstance(value, Mapping) and isinstance(target.get(key), dict):
            _deep_merge(target[key], value)
        else:
            target[key] = deepcopy(value)


def upsert_case(
    layout: BusinessLayout,
    project_no: str,
    *,
    fields: Mapping[str, Any] | None = None,
    **changes: Any,
) -> dict[str, Any]:
    project = _project_no(project_no)
    merged = dict(fields or {})
    merged.update(changes)
    if "projectNo" in merged and merged["projectNo"] != project:
        raise WorkspaceStateError("不允许修改案卷水位的项目编号")
    with _waterline_lock(layout, project_no=project):
        data = load_waterline(layout)
        now = _utc_now()
        record = data["cases"].get(project)
        if record is None:
            record = {
                "projectNo": project,
                "state": "DISCOVERED",
                "firstSeenAt": now,
                "lastSeenAt": now,
                "source": {"status": "DISCOVERED"},
                "local": {"status": "NOT_STARTED"},
                "upload": {"status": "NOT_STARTED"},
                "nasVerification": {"status": "NOT_STARTED"},
                "completedAt": None,
                "errorSummary": None,
            }
            data["cases"][project] = record
        prior_source = deepcopy(record.get("source") or {})
        _deep_merge(record, merged)
        # The window may shrink, but known document membership never shrinks with it.
        for kind in ("observationsByRwid", "pendingObservationsByRwid"):
            for rwid, observation in (record.get("source", {}).get(kind) or {}).items():
                previous = prior_source.get(kind, {}).get(rwid, {})
                observation["documentFingerprints"] = sorted(
                    set(observation.get("documentFingerprints") or [])
                    | set(previous.get("documentFingerprints") or [])
                )
        new_state = merged.get("state")
        if isinstance(new_state, str) and new_state:
            for section in ("source", "local", "upload", "nasVerification"):
                section_change = merged.get(section)
                if isinstance(section_change, Mapping) and "status" not in section_change:
                    record[section]["status"] = new_state
        source_change = merged.get("source")
        if isinstance(source_change, Mapping) and "tags" in source_change and "tags" not in merged:
            record["tags"] = deepcopy(source_change["tags"])
        record["projectNo"] = project
        record["workflowUpdatedAt"] = now
        # Source freshness is only changed by a source observation, never by uploads/OCR.
        if isinstance(source_change, Mapping) and source_change.get("lastObservedAt"):
            record["lastSeenAt"] = source_change["lastObservedAt"]
        source_section = record.get("source") or {}
        if source_section.get("batchId"):
            source_section["batchIds"] = sorted(
                set(source_section.get("batchIds") or [])
                | set(prior_source.get("batchIds") or [])
                | {source_section["batchId"]}
            )
        _save_waterline_unlocked(layout, data)
        return deepcopy(record)


def initialize_legacy_waterline(layout: BusinessLayout) -> dict[str, Any]:
    with _waterline_lock(layout):
        data = load_waterline(layout)
        now = _utc_now()
        changed = not layout.waterline_json.exists()
        if layout.pending_cases.is_dir():
            for child in sorted(layout.pending_cases.iterdir(), key=lambda item: item.name):
                if _is_reparse(child):
                    raise WorkspaceStateError(f"待处理案卷不允许重解析点：{child}")
                if not child.is_dir() or not PROJECT_NO.fullmatch(child.name):
                    continue
                if child.name in data["cases"]:
                    continue
                data["cases"][child.name] = {
                    "projectNo": child.name,
                    "state": "LEGACY_NEEDS_REINDEX",
                    "firstSeenAt": now,
                    "lastSeenAt": now,
                    "source": {"status": "LEGACY_NEEDS_REINDEX"},
                    "local": {"status": "LEGACY_NEEDS_REINDEX"},
                    "upload": {"status": "NOT_STARTED"},
                    "nasVerification": {"status": "NOT_STARTED"},
                    "completedAt": None,
                    "errorSummary": "历史案卷待重新清点",
                }
                changed = True
        if changed:
            _save_waterline_unlocked(layout, data)
        return data


def _status(record: Mapping[str, Any], section: str) -> str:
    nested = record.get(section)
    if isinstance(nested, Mapping) and isinstance(nested.get("status"), str):
        return str(nested["status"])
    fallback = record.get(f"{section}Status")
    return str(fallback) if isinstance(fallback, str) else ""


def export_waterline_xlsx(layout: BusinessLayout) -> Path:
    """Render the JSON fact source to Excel; never mutates the JSON on failure."""

    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.worksheet.table import Table, TableStyleInfo
    except ImportError as error:
        raise WorkspaceStateError("缺少 openpyxl，无法生成案卷水位记录表") from error

    data = load_waterline(layout)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "案卷水位"
    headers = [
        "项目编号",
        "单位名称",
        "所属大队",
        "标签",
        "总体状态",
        "来源采集",
        "本地整理",
        "系统上传",
        "飞牛核验",
        "首次发现时间",
        "最后发现时间",
        "完成时间",
        "错误摘要",
    ]
    sheet.append(headers)
    for project in sorted(data["cases"]):
        record = data["cases"][project]
        tags = record.get("tags", [])
        tags_text = (
            "、".join(str(item) for item in tags) if isinstance(tags, list) else str(tags or "")
        )
        sheet.append(
            [
                project,
                record.get("unitName", ""),
                record.get("brigadeCode") or record.get("brigadeName", ""),
                tags_text,
                record.get("state", ""),
                _status(record, "source"),
                _status(record, "local"),
                _status(record, "upload"),
                _status(record, "nasVerification"),
                record.get("firstSeenAt", ""),
                record.get("lastSeenAt", ""),
                record.get("completedAt", ""),
                record.get("errorSummary", ""),
            ]
        )

    navy, blue, white = "17365D", "D9EAF7", "FFFFFF"
    thin = Side(style="thin", color="B8C6D1")
    for cell in sheet[1]:
        cell.font = Font(name="Arial", size=10, bold=True, color=white)
        cell.fill = PatternFill("solid", fgColor=navy)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = Border(bottom=thin)
    state_fills = {
        "COMPLETED": "C6EFCE",
        "VERIFIED": "C6EFCE",
        "LEGACY_NEEDS_REINDEX": "FFF2CC",
        "NEEDS_MANUAL_REVIEW": "FCE4D6",
        "CAPTURE_FAILED": "F4CCCC",
    }
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            if isinstance(cell.value, str):
                # 来源页面文本可以以 =/+/\-/@ 开头；强制按字符串写入，
                # 防止 Excel 将其重解释为公式或外部链接。
                cell.data_type = "s"
            cell.font = Font(name="Arial", size=10, color="1F1F1F")
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            cell.border = Border(bottom=Side(style="hair", color="D9E1F2"))
        fill = state_fills.get(str(row[4].value), blue if row[0].row % 2 == 0 else None)
        if fill:
            for cell in row:
                cell.fill = PatternFill("solid", fgColor=fill)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    widths = [24, 30, 16, 24, 24, 20, 20, 20, 20, 22, 22, 22, 45]
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[chr(64 + index)].width = width
    sheet.row_dimensions[1].height = 30
    sheet.sheet_view.showGridLines = False
    if sheet.max_row >= 2:
        table = Table(displayName="CaseWaterlineTable", ref=f"A1:M{sheet.max_row}")
        table.tableStyleInfo = TableStyleInfo(
            name="TableStyleMedium2",
            showFirstColumn=False,
            showLastColumn=False,
            showRowStripes=False,
            showColumnStripes=False,
        )
        sheet.add_table(table)

    info = workbook.create_sheet("使用说明")
    info.append(["案卷水位记录表"])
    info.append(["数据来源", WATERLINE_JSON_NAME])
    info.append(["使用方式", "本表仅供查看；请勿直接编辑，需要时由 JSON 重新生成。"])
    info.append(["工作根", str(layout.root)])
    info.append(["导出时间", _utc_now()])
    info.column_dimensions["A"].width = 18
    info.column_dimensions["B"].width = 90
    info.sheet_view.showGridLines = False
    for row in info.iter_rows():
        for cell in row:
            if isinstance(cell.value, str):
                cell.data_type = "s"
            cell.font = Font(name="Arial", size=10, bold=cell.column == 1)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    info["A1"].font = Font(name="Arial", size=16, bold=True, color=navy)

    if __package__:
        from .ledger_views import add_ledger_sheets
    else:
        from ledger_views import add_ledger_sheets
    add_ledger_sheets(workbook, layout)
    sheet.sheet_state = "hidden"  # retain old checkpoint projection for compatibility

    target = layout.waterline_xlsx
    _validated_workspace_path(
        target,
        layout.root,
        "案卷水位记录表",
        must_exist=target.exists(),
    )
    if target.exists() and _is_reparse(target):
        raise WorkspaceStateError("案卷水位记录表不允许重解析点")
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp.xlsx")
    try:
        workbook.save(temporary)
        os.replace(temporary, target)
    except PermissionError as error:
        raise WorkspaceStateError(
            f"案卷水位 JSON 已保留；请关闭正在打开的 {target.name} 后重新导出"
        ) from error
    except OSError as error:
        raise WorkspaceStateError(f"无法生成案卷水位记录表：{target}") from error
    finally:
        workbook.close()
        temporary.unlink(missing_ok=True)
    return target


def _read_progress_json(path: Path, boundary: Path, label: str) -> dict[str, Any]:
    _validated_workspace_path(path, boundary, label, must_exist=True)
    if _is_reparse(path) or not path.is_file():
        raise WorkspaceStateError(f"{label}必须是非重解析点普通文件")
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise WorkspaceStateError(f"{label}无法读取或格式错误") from error
    if not isinstance(value, dict):
        raise WorkspaceStateError(f"{label}顶层必须是对象")
    return value


def _formal_capture_batch(
    layout: BusinessLayout, batch_id: str | None
) -> tuple[str, Path, dict[str, Any]]:
    if not layout.capture_batches.is_dir():
        raise WorkspaceStateError("采集批次目录不存在")

    if batch_id is not None:
        selected_id = _safe_component(batch_id, "批次编号")
        selected_dir = layout.batch_dir(selected_id)
        capture_path = selected_dir / "browser-capture.json"
        state = _read_progress_json(capture_path, layout.root, "浏览器采集状态")
        if state.get("schemaVersion") != "BrowserCaptureV1":
            raise WorkspaceStateError("浏览器采集状态不是 BrowserCaptureV1")
        if state.get("scope") != "all":
            raise WorkspaceStateError("进度查询只接受 scope=all 的正式批次")
        return selected_id, selected_dir, state

    candidates: list[tuple[str, int, str, Path, dict[str, Any]]] = []
    for child in layout.capture_batches.iterdir():
        if _is_reparse(child):
            raise WorkspaceStateError(f"采集批次不允许重解析点：{child}")
        if not child.is_dir():
            continue
        capture_path = child / "browser-capture.json"
        if not capture_path.is_file():
            continue
        state = _read_progress_json(capture_path, layout.root, "浏览器采集状态")
        if state.get("schemaVersion") != "BrowserCaptureV1" or state.get("scope") != "all":
            continue
        updated_at = state.get("updatedAt") or state.get("createdAt") or ""
        candidates.append(
            (
                str(updated_at) if isinstance(updated_at, str) else "",
                capture_path.stat().st_mtime_ns,
                child.name,
                child,
                state,
            )
        )
    if not candidates:
        raise WorkspaceStateError("没有可查询的 scope=all 正式采集批次")
    _updated_at, _mtime, selected_id, selected_dir, state = max(candidates)
    return selected_id, selected_dir, state


def _status_counts(records: list[Mapping[str, Any]], section: str | None = None) -> dict[str, int]:
    values: Counter[str] = Counter()
    for record in records:
        value = _status(record, section) if section is not None else str(record.get("state") or "")
        values[value or "UNKNOWN"] += 1
    return dict(sorted(values.items()))


def _capture_page_size(state: Mapping[str, Any]) -> tuple[int | None, int | None]:
    rounds = state.get("rounds")
    current_round = state.get("currentRound")
    if not isinstance(rounds, Mapping):
        return None, None
    round_state = rounds.get(str(current_round)) or rounds.get(current_round)
    if not isinstance(round_state, Mapping):
        return None, None
    total_pages = round_state.get("totalPages")
    pages = round_state.get("pages")
    sizes: list[int] = []
    if isinstance(pages, Mapping):
        for page in pages.values():
            if not isinstance(page, Mapping):
                continue
            size = page.get("rawItemCount")
            if isinstance(size, int) and not isinstance(size, bool) and size >= 0:
                sizes.append(size)
    return (max(sizes) if sizes else None), (
        total_pages if isinstance(total_pages, int) and not isinstance(total_pages, bool) else None
    )


def workspace_progress(layout: BusinessLayout, *, batch_id: str | None = None) -> dict[str, Any]:
    """Return a read-only, project-number-based progress snapshot for the current formal batch."""

    selected_id, batch_dir, capture = _formal_capture_batch(layout, batch_id)
    issues: list[dict[str, str]] = []
    page_size, total_pages = _capture_page_size(capture)

    list_screenshot_dir = layout.capture_screenshots / selected_id
    list_screenshots = 0
    if list_screenshot_dir.exists():
        _assert_safe_tree(list_screenshot_dir, layout.root, "列表截图目录")
        list_screenshots = sum(
            1
            for path in list_screenshot_dir.iterdir()
            if path.is_file() and path.suffix.casefold() in {".png", ".jpg", ".jpeg"}
        )

    staging = batch_dir / "staging"
    staging_detail_json = 0
    staging_detail_screenshots = 0
    staging_projects: set[str] = set()
    if staging.exists():
        _assert_safe_tree(staging, layout.root, "批次 staging")
        for detail_path in staging.glob("详情_*.json"):
            staging_detail_json += 1
            detail = _read_progress_json(detail_path, layout.root, "临时详情 JSON")
            raw_project = detail.get("项目编号") or detail.get("projectNo")
            if isinstance(raw_project, str) and PROJECT_NO.fullmatch(raw_project.strip().upper()):
                staging_projects.add(raw_project.strip().upper())
            else:
                issues.append(
                    {"code": "STAGING_DETAIL_PROJECT_NO_INVALID", "item": detail_path.name}
                )
        staging_detail_screenshots = sum(
            1
            for path in staging.iterdir()
            if path.is_file()
            and path.stem.startswith("详情_")
            and path.suffix.casefold() in {".png", ".jpg", ".jpeg"}
        )

    evidence_projects: set[str] = set()
    package_projects: set[str] = set()
    formal_detail_projects: set[str] = set()
    package_files = 0
    formal_detail_screenshot_files = 0
    source_evidence_files = 0
    evidence_locations: list[tuple[str, Path]] = []
    if layout.pending_cases.is_dir():
        for child in layout.pending_cases.iterdir():
            if _is_reparse(child):
                raise WorkspaceStateError(f"待处理案卷不允许重解析点：{child}")
            if not child.is_dir() or not PROJECT_NO.fullmatch(child.name):
                continue
            evidence_locations.append((child.name, child))
    if layout.completed_cases.is_dir():
        for project_dir in layout.completed_cases.iterdir():
            if _is_reparse(project_dir):
                raise WorkspaceStateError(f"已处理案卷不允许重解析点：{project_dir}")
            if not project_dir.is_dir() or not PROJECT_NO.fullmatch(project_dir.name):
                continue
            for generation_dir in project_dir.iterdir():
                if _is_reparse(generation_dir):
                    raise WorkspaceStateError(f"已处理案卷代际不允许重解析点：{generation_dir}")
                if generation_dir.is_dir():
                    evidence_locations.append((project_dir.name, generation_dir))

    for project_no, evidence_dir in evidence_locations:
        evidence_path = evidence_dir / "source-evidence.json"
        if not evidence_path.is_file():
            continue
        evidence = _read_progress_json(evidence_path, layout.root, "来源证据")
        batch_ids = evidence.get("batchIds")
        if not isinstance(batch_ids, list) or selected_id not in batch_ids:
            continue
        source_evidence_files += 1
        evidence_project = evidence.get("projectNo")
        if evidence.get("schemaVersion") != "SourceEvidenceV1" or evidence_project != project_no:
            issues.append({"code": "SOURCE_EVIDENCE_IDENTITY_MISMATCH", "projectNo": project_no})
            continue
        evidence_projects.add(project_no)
        screenshots = [
            path
            for path in evidence_dir.iterdir()
            if path.is_file()
            and path.name.startswith("案卷详情_")
            and path.suffix.casefold() in {".png", ".jpg", ".jpeg"}
        ]
        formal_detail_screenshot_files += len(screenshots)
        if screenshots:
            formal_detail_projects.add(project_no)
        packages = [
            path
            for path in evidence_dir.iterdir()
            if path.is_file()
            and path.name.startswith(f"{project_no}_案卷包_")
            and path.suffix.casefold() == ".zip"
        ]
        package_files += len(packages)
        if packages:
            package_projects.add(project_no)
        if len(packages) > 1:
            issues.append({"code": "MULTIPLE_FORMAL_PACKAGES", "projectNo": project_no})

    waterline = load_waterline(layout)
    current_records: list[Mapping[str, Any]] = []
    record_by_project: dict[str, Mapping[str, Any]] = {}
    for project_no, record in waterline["cases"].items():
        if not isinstance(record, Mapping):
            continue
        source = record.get("source")
        if not isinstance(source, Mapping):
            continue
        source_batches = source.get("batchIds")
        belongs = source.get("batchId") == selected_id or (
            isinstance(source_batches, list) and selected_id in source_batches
        )
        if belongs:
            current_records.append(record)
            record_by_project[project_no] = record

    upload_state_counts: Counter[str] = Counter()
    job_created = 0
    projected_files = 0
    transferred_files = 0
    all_files_transferred = 0
    finalized_projects: set[str] = set()
    finalized_with_conflicts = 0
    successful_system_projects: set[str] = set()
    state_verified_projects: set[str] = set()
    for project_no in sorted(record_by_project):
        state_path = layout.work_case_dir(project_no) / "upload-state.json"
        if not state_path.is_file():
            continue
        upload_state = _read_progress_json(state_path, layout.root, "上传状态")
        if upload_state.get("stateVersion") != 6 or upload_state.get("projectNo") != project_no:
            issues.append({"code": "UPLOAD_STATE_EXCLUDED", "projectNo": project_no})
            continue
        state_status = str(upload_state.get("status") or "UNKNOWN")
        upload_state_counts[state_status] += 1
        if isinstance(upload_state.get("jobId"), str) and upload_state["jobId"]:
            job_created += 1
        projection = upload_state.get("filesProjection")
        uploaded = upload_state.get("uploadedFileRefs")
        projection_refs = (
            {
                item.get("clientRef")
                for item in projection
                if isinstance(item, Mapping) and isinstance(item.get("clientRef"), str)
            }
            if isinstance(projection, list)
            else set()
        )
        uploaded_refs = (
            {item for item in uploaded if isinstance(item, str)}
            if isinstance(uploaded, list)
            else set()
        )
        projected_files += len(projection_refs)
        transferred_files += len(uploaded_refs & projection_refs)
        if projection_refs and projection_refs == uploaded_refs:
            all_files_transferred += 1
        if state_status in {"FINALIZED_UNVERIFIED", "FINALIZED_WITH_CONFLICTS", "VERIFIED"}:
            finalized_projects.add(project_no)
        if state_status == "FINALIZED_WITH_CONFLICTS":
            finalized_with_conflicts += 1
        summary = upload_state.get("finalizeSummary")
        if (
            state_status in {"FINALIZED_UNVERIFIED", "VERIFIED"}
            and isinstance(summary, Mapping)
            and summary.get("created") is True
            and summary.get("conflictCount") == 0
            and summary.get("skippedCount") == 0
        ):
            successful_system_projects.add(project_no)
        if state_status == "VERIFIED":
            state_verified_projects.add(project_no)

    upload_waterline_counts = _status_counts(current_records, "upload")
    nas_waterline_counts = _status_counts(current_records, "nasVerification")
    ready_for_local_verify = sum(
        1
        for record in current_records
        if _status(record, "local") in {"READY_FOR_LOCAL_VERIFY", "READY_FOR_UPLOAD"}
        and _status(record, "upload") == "NOT_STARTED"
    )
    local_verified_cases = sum(
        1
        for record in current_records
        if isinstance(record.get("completion"), Mapping)
        and record["completion"].get("status") == "LOCAL_VERIFIED"
    )
    failed_cases = upload_waterline_counts.get("FAILED", 0)
    not_started_cases = upload_waterline_counts.get("NOT_STARTED", 0)
    waterline_verified_projects = {
        project_no
        for project_no, record in record_by_project.items()
        if _status(record, "upload") == "VERIFIED"
    }
    finalized_projects.update(waterline_verified_projects)
    successful_system_projects.update(waterline_verified_projects)
    nas_verified_cases = len(
        state_verified_projects
        | {
            project_no
            for project_no, record in record_by_project.items()
            if _status(record, "nasVerification") == "VERIFIED"
        }
    )
    in_progress_cases = sum(
        1
        for record in current_records
        if _status(record, "upload") not in {"NOT_STARTED", "FAILED", "VERIFIED"}
    )

    return {
        "schemaVersion": "CaseProgressV1",
        "status": "OK",
        "scope": "CURRENT_ACTIVITY",
        "generatedAt": _utc_now(),
        "identityKey": "projectNo",
        "batch": {
            "batchId": selected_id,
            "captureStatus": capture.get("status"),
            "updatedAt": capture.get("updatedAt"),
            "stableRounds": capture.get("stableRounds"),
            "currentRound": capture.get("currentRound"),
            "sourceDocumentRecords": capture.get("sourceDocumentCount"),
            "uniqueRwids": capture.get("uniqueRwidCount"),
            "pageSize": page_size,
            "totalPages": total_pages,
            "anomalies": len(capture.get("anomalies", []))
            if isinstance(capture.get("anomalies"), list)
            else 0,
            "conflicts": len(capture.get("conflicts", []))
            if isinstance(capture.get("conflicts"), list)
            else 0,
        },
        "storage": {
            "listScreenshotFiles": list_screenshots,
            "formalDetailProjects": len(formal_detail_projects),
            "formalDetailScreenshotFiles": formal_detail_screenshot_files,
            "sourceEvidenceProjects": len(evidence_projects),
            "sourceEvidenceFiles": source_evidence_files,
            "packageProjects": len(package_projects),
            "packageZipFiles": package_files,
            "packageWaitingProjects": len(evidence_projects - package_projects),
            "stagingDetailProjects": len(staging_projects),
            "stagingDetailJsonFiles": staging_detail_json,
            "stagingDetailScreenshotFiles": staging_detail_screenshots,
        },
        "waterline": {
            "caseCount": len(current_records),
            "overall": _status_counts(current_records),
            "source": _status_counts(current_records, "source"),
            "local": _status_counts(current_records, "local"),
            "upload": upload_waterline_counts,
            "nasVerification": nas_waterline_counts,
        },
        "upload": {
            "readyForLocalVerifyCases": ready_for_local_verify,
            "localVerifiedCases": local_verified_cases,
            "notStartedCases": not_started_cases,
            "inProgressCases": max(in_progress_cases, 0),
            "failedCases": failed_cases,
            "v6JobCreatedCases": job_created,
            "projectedFiles": projected_files,
            "transferredFiles": transferred_files,
            "allFilesTransferredCases": all_files_transferred,
            "finalizedCases": len(finalized_projects),
            "finalizedWithConflictsCases": finalized_with_conflicts,
            "successfulSystemCases": len(successful_system_projects),
            "nasVerifiedCases": nas_verified_cases,
            "uploadState": dict(sorted(upload_state_counts.items())),
        },
        "exclusions": {
            "acceptanceSamples": True,
            "historyWorkspaces": True,
            "legacyCasesOutsideBatch": True,
        },
        "issues": issues,
        "cases": [
            describe_case(
                layout,
                project_no,
                record_by_project[project_no],
                has_detail=project_no in formal_detail_projects,
                has_package=project_no in package_projects,
            )
            for project_no in sorted(record_by_project)
        ],
        "timings": timing_projection(
            batch_dir,
            layout.root,
            f"batch:{selected_id}",
            browser_stages=True,
        ),
    }


def _validated_workspace_path(
    path: Path,
    boundary: Path,
    label: str,
    *,
    must_exist: bool,
) -> Path:
    root = secure_workspace_root(boundary)
    if not root.is_dir():
        raise WorkspaceStateError("归档工作根不存在")
    absolute = _absolute_path(path, label)
    if not _inside_or_equal(absolute, root):
        raise WorkspaceStateError(f"{label}超出工作根")
    _reject_reparse_chain(absolute, label)
    if must_exist and not absolute.exists():
        raise WorkspaceStateError(f"{label}不存在：{absolute}")
    if not must_exist and not absolute.parent.is_dir():
        raise WorkspaceStateError(f"{label}的父目录不存在：{absolute.parent}")
    try:
        resolved_root = root.resolve(strict=True)
        resolved = absolute.resolve(strict=must_exist)
    except OSError as error:
        raise WorkspaceStateError(f"无法解析{label}：{absolute}") from error
    if not _inside_or_equal(resolved, resolved_root):
        raise WorkspaceStateError(f"{label}解析后超出工作根")
    return absolute


def _assert_safe_tree(path: Path, boundary: Path, label: str) -> Path:
    path = _validated_workspace_path(path, boundary, label, must_exist=True)
    if not path.is_dir():
        raise WorkspaceStateError(f"{label}必须是目录：{path}")
    if _is_reparse(path):
        raise WorkspaceStateError(f"{label}不允许重解析点：{path}")
    for child in path.rglob("*"):
        if _is_reparse(child):
            raise WorkspaceStateError(f"{label}包含重解析点：{child}")
    return path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def archive_document_subset(
    layout: BusinessLayout,
    project_no: str,
    *,
    confirmed: Mapping[str, Any],
    confirmed_file: Path,
    check_only: bool = False,
) -> dict[str, Any]:
    """Copy (never move) already confirmed normalized documents into an immutable subset leaf.

    Target: 已处理案卷/<项目>/文书子集/<内容清单SHA-256>/。原 ZIP、活动工作区、旧 split-index 和旧输出原位原字节保留；
    不写 history.completions，不改 state/local/archive，不冒 LOCAL_VERIFIED。CaseWaterlineV1 只追加子集指针。
    相同内容清单重跑只复用；同一叶已存在但内容不同则拒绝。"""
    project = _project_no(project_no)
    if confirmed.get("schemaVersion") != "ConfirmedDocumentsV1" or confirmed.get("projectNo") != project:
        raise WorkspaceStateError("已确认文书清单版本或项目编号不符")
    leaf = confirmed.get("contentListSha256")
    items = confirmed.get("items")
    if not isinstance(leaf, str) or not DOCUMENT_SUBSET_LEAF.fullmatch(leaf) or not isinstance(items, list) or not items:
        raise WorkspaceStateError("已确认文书清单缺少内容清单摘要或条目")
    work = layout.work_case_dir(project)
    _assert_safe_tree(work, layout.root, "活动项目工作区")
    sources: list[tuple[Path, str, str]] = []
    for item in items:
        relative = item.get("relativePath")
        expected = str(item.get("sha256", "")).removeprefix("sha256:")
        if not isinstance(relative, str) or not relative.startswith("normalized/") or ".." in Path(relative).parts:
            raise WorkspaceStateError("已确认文书条目路径必须在 normalized/ 内")
        path = _validated_workspace_path(work / relative, layout.root, "已确认文书", must_exist=True)
        if not path.is_file() or _sha256(path) != expected:
            raise WorkspaceStateError(f"已确认文书缺失或摘要已变化：{relative}")
        sources.append((path, relative, expected))
    manifest_source = _validated_workspace_path(confirmed_file, layout.root, "已确认文书清单", must_exist=True)
    parent = layout.completed_case_dir(project)
    target = parent / DOCUMENT_SUBSET_DIR / leaf
    for candidate, label in ((parent, "已处理案卷项目目录"), (parent / DOCUMENT_SUBSET_DIR, "文书子集目录"), (target, "文书子集叶")):
        _validated_workspace_path(candidate, layout.root, label, must_exist=False) if candidate.parent.is_dir() else None
    result = {"projectNo": project, "target": str(target), "contentListSha256": leaf, "files": len(sources) + 1}
    if target.exists():
        for path, relative, expected in sources:
            copy = target / relative
            if not copy.is_file() or _sha256(copy) != expected:
                raise WorkspaceStateError(f"文书子集叶已存在但内容不同，拒绝覆盖：{relative}")
        if not (target / "confirmed-documents.json").is_file() or _sha256(target / "confirmed-documents.json") != _sha256(manifest_source):
            raise WorkspaceStateError("文书子集叶已存在但清单不同，拒绝覆盖")
        result["status"] = "REUSED"
    elif check_only:
        result["status"] = "WOULD_CREATE"
        return result
    else:
        parent.mkdir(exist_ok=True)
        (parent / DOCUMENT_SUBSET_DIR).mkdir(exist_ok=True)
        temporary = parent / DOCUMENT_SUBSET_DIR / f".tmp-{leaf}"
        if temporary.exists():
            raise WorkspaceStateError("存在遗留的文书子集临时目录，需人工核对，不自动删除")
        try:
            temporary.mkdir()
            for path, relative, expected in sources:
                destination = temporary / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, destination)
                if _sha256(destination) != expected:
                    raise WorkspaceStateError(f"复制后摘要不一致：{relative}")
            shutil.copyfile(manifest_source, temporary / "confirmed-documents.json")
            os.rename(temporary, target)
        except Exception:
            if temporary.exists():
                shutil.rmtree(temporary, ignore_errors=True)  # 仅本次自建的临时目录
            raise
        result["status"] = "CREATED"
    if check_only:
        return result
    with _waterline_lock(layout):
        data = load_waterline(layout)
        record = data.get("cases", {}).get(project)
        if record is None:
            raise WorkspaceStateError("总账没有该项目，不写文书子集指针")
        pointers = record.setdefault("documentSubsets", [])
        if not any(p.get("contentListSha256") == leaf for p in pointers):
            pointers.append(
                {
                    "contentListSha256": leaf,
                    "path": str(target),
                    "itemCount": len(sources),
                    "confirmedDocumentsSha256": _sha256(manifest_source),
                    "scope": "DOCUMENT_SUBSET",
                    "caseLevelVerified": False,
                    "copiedAt": _utc_now(),
                }
            )
            _save_waterline_unlocked(layout, data)
            result["pointer"] = "ADDED"
        else:
            result["pointer"] = "REUSED"
    return result


def _has_open_amendment(layout: BusinessLayout, project: str) -> bool:
    record = load_waterline(layout).get("cases", {}).get(project) or {}
    return (record.get("amendment") or {}).get("status") == "OPEN"


def archive_verified_case(
    layout: BusinessLayout,
    project_no: str,
    *,
    verification: Mapping[str, Any],
    manifest_sha256: str,
    package_sha256: str,
    verified_at: str | None = None,
) -> dict[str, Any]:
    """Archive one locally verified case (LocalVerificationV1), preserving its source identity.

    The completion never claims a server upload or NAS check: those historical fields are left
    exactly as recorded and the new proof is stored under ``completion``.
    """

    project = _project_no(project_no)
    files = verification.get("files")
    if (
        verification.get("schemaVersion") != "LocalVerificationV1"
        or verification.get("status") != "LOCAL_VERIFIED"
        or verification.get("projectNo") != project
        or not isinstance(files, Mapping)
        or not files
        or verification.get("manifestSha256") != manifest_sha256
        or verification.get("packageSha256") != package_sha256
    ):
        raise WorkspaceStateError("仅本地核验凭证完整、且绑定当前清单和原包摘要时才能归档")
    if not SHA256.fullmatch(manifest_sha256) or not SHA256.fullmatch(package_sha256):
        raise WorkspaceStateError("归档需要完整的 manifest 和案卷包 SHA-256")
    verified_at = verified_at or _utc_now()
    stamp = _timestamp_slug(verified_at)
    manifest_short = manifest_sha256.removeprefix("sha256:")[:12]
    package_short = package_sha256.removeprefix("sha256:")[:12]
    # The same ZIP can have several generations (amendments): those are told apart by the
    # manifest digest so two generations created within one second never collide.
    generation_short = manifest_short if _has_open_amendment(layout, project) else package_short
    generation = f"{stamp}-{generation_short}"

    pending_source = layout.pending_case_dir(project)
    work_source = layout.work_case_dir(project)
    completed_parent = layout.completed_case_dir(project)
    completed_target = completed_parent / generation
    history_target = layout.history_workspaces / f"{project}-{stamp}-{generation_short}"
    evidence_target = layout.verification_records / f"{project}-{stamp}-{manifest_short}.json"
    with _waterline_lock(layout):
        source_state = load_waterline(layout).get("cases", {}).get(project, {}).get("source") or {}
        if __package__:
            from . import amendment as amendment_api
            from . import supplements as supplements_api
            from .manual_intake import gaps_acknowledged, relocated_original_bindings
        else:
            import amendment as amendment_api
            import supplements as supplements_api
            from manual_intake import gaps_acknowledged, relocated_original_bindings
        open_amendment = amendment_api.preflight_archive(
            layout, project, load_waterline(layout).get("cases", {}).get(project, {}), verification
        )
        retained_source_issues = gaps_acknowledged(source_state)
        if source_state.get("materialGaps") and not retained_source_issues:
            raise WorkspaceStateError("来源材料仍有明确缺口，保留已核验断点，暂不归档")
        if source_state.get("changePending"):
            raise WorkspaceStateError("来源变化尚未收口，保留已核验断点，暂不归档")
        for source, label in (
            (pending_source, "待处理原始案卷"),
            (work_source, "活动项目工作区"),
        ):
            _assert_safe_tree(source, layout.root, label)
        if completed_parent.exists():
            _assert_safe_tree(completed_parent, layout.root, "已处理案卷项目目录")
            legacy_entries = [
                child.name
                for child in completed_parent.iterdir()
                if not (child.is_dir() and child.name == DOCUMENT_SUBSET_DIR)
                and (not child.is_dir() or not ARCHIVE_GENERATION.fullmatch(child.name))
            ]
            if legacy_entries:
                raise WorkspaceStateError("已处理案卷存在旧版平铺内容，需先人工核对迁移")
        else:
            _validated_workspace_path(
                completed_parent,
                layout.root,
                "已处理案卷项目目录",
                must_exist=False,
            )
        for target, label in (
            (history_target, "历史工作区目标"),
            (evidence_target, "核验记录目标"),
        ):
            _validated_workspace_path(target, layout.root, label, must_exist=False)
            if target.exists() or target.is_symlink():
                raise WorkspaceStateError(f"归档目标已存在，拒绝覆盖：{target}")

        moved: list[tuple[Path, Path, str]] = []
        evidence_written = False
        completed_parent_created = False
        data = load_waterline(layout)
        previous_bytes = layout.waterline_json.read_bytes() if layout.waterline_json.is_file() else None
        try:
            if not completed_parent.exists():
                _validated_workspace_path(
                    completed_parent,
                    layout.root,
                    "已处理案卷项目目录",
                    must_exist=False,
                )
                completed_parent.mkdir()
                completed_parent_created = True
                _assert_safe_tree(completed_parent, layout.root, "已处理案卷项目目录")
            _validated_workspace_path(
                completed_target, layout.root, "已处理案卷代际目标", must_exist=False
            )
            if completed_target.exists() or completed_target.is_symlink():
                raise WorkspaceStateError(f"归档目标已存在，拒绝覆盖：{completed_target}")
            _assert_safe_tree(pending_source, layout.root, "待处理原始案卷")
            _validated_workspace_path(
                completed_target, layout.root, "已处理案卷代际目标", must_exist=False
            )
            write_guard.note_file(completed_target, None)
            pending_source.replace(completed_target)
            moved.append((completed_target, pending_source, "已处理案卷"))
            _assert_safe_tree(completed_target, layout.root, "已处理案卷目标")

            _assert_safe_tree(work_source, layout.root, "活动项目工作区")
            _validated_workspace_path(
                history_target, layout.root, "历史工作区目标", must_exist=False
            )
            write_guard.note_file(history_target, None)
            write_guard.note_moved(work_source, history_target)         # r8: what this action wrote into the work folder is read back in the history folder
            work_source.replace(history_target)
            moved.append((history_target, work_source, "历史工作区"))
            _assert_safe_tree(history_target, layout.root, "历史工作区目标")

            verified_evidence = deepcopy(dict(verification))
            evidence = {
                "recordVersion": 2,
                "completionMode": "LOCAL_V1",
                "projectNo": project,
                "verifiedAt": verified_at,
                "manifestSha256": manifest_sha256,
                "packageSha256": package_sha256,
                "localVerification": verified_evidence,
                "archivedOriginal": str(completed_target),
                "archivedWorkspace": str(history_target),
                "sourceIssuesRetained": retained_source_issues,
                **(
                    {
                        "amendment": amendment_api.completed_block(
                            open_amendment, generation, verified_at
                        )
                    }
                    if open_amendment
                    else {}
                ),
                **({"sourceMaterialGaps": deepcopy(source_state["materialGaps"]),
                    "materialGapDisposition": deepcopy(source_state["materialGapDisposition"])}
                   if retained_source_issues else {}),
            }
            _validated_workspace_path(
                evidence_target, layout.root, "核验记录目标", must_exist=False
            )
            _atomic_bytes(
                evidence_target,
                (json.dumps(evidence, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
                overwrite=False,
            )
            evidence_written = True
            safe_evidence = _validated_workspace_path(
                evidence_target, layout.root, "核验记录目标", must_exist=True
            )
            if not safe_evidence.is_file() or _is_reparse(safe_evidence):
                raise WorkspaceStateError("核验记录目标必须是非重解析点普通文件")
            record = data["cases"].setdefault(
                project,
                {"projectNo": project, "firstSeenAt": verified_at, "lastSeenAt": verified_at},
            )
            history = record.setdefault("history", {})
            if not isinstance(history, dict):
                raise WorkspaceStateError("案卷水位 history 必须是对象")
            completions = history.setdefault("completions", [])
            if not isinstance(completions, list):
                raise WorkspaceStateError("案卷水位 history.completions 必须是数组")
            completions.append(
                {
                    "generation": generation,
                    "verifiedAt": verified_at,
                    "manifestSha256": manifest_sha256,
                    "packageSha256": package_sha256,
                    "originalPath": str(completed_target),
                    "workspacePath": str(history_target),
                    "verificationRecord": str(evidence_target),
                    "completionMode": "LOCAL_V1",
                    **(
                        {"amendment": {"id": open_amendment["id"],
                                       "parentGeneration": open_amendment["parent"]["generation"]}}
                        if open_amendment
                        else {}
                    ),
                }
            )
            if open_amendment:
                history.setdefault("amendments", []).append(
                    {"id": open_amendment["id"], "status": "COMPLETED",
                     "parentGeneration": open_amendment["parent"]["generation"],
                     "newGeneration": generation, "reason": open_amendment["reason"],
                     "completedAt": verified_at}
                )
                record["amendment"] = amendment_api.completed_block(
                    open_amendment, generation, verified_at
                )
            _deep_merge(
                record,
                {
                    "state": "COMPLETED",
                    "local": {"status": "ARCHIVED"},
                    "completion": {
                        "mode": "LOCAL_V1",
                        "status": "LOCAL_VERIFIED",
                        "verifiedAt": verified_at,
                        "manifestSha256": manifest_sha256,
                        "packageSha256": package_sha256,
                        "fileCount": len(files),
                    },
                    "completedAt": verified_at,
                    "lastSeenAt": verified_at,
                    "errorSummary": None,
                    "source": {
                        **relocated_original_bindings(
                            layout, source_state, pending_source, completed_target
                        ),
                        **supplements_api.relocated(
                            layout, source_state, pending_source, completed_target
                        ),
                    },
                    "archive": {
                        "generation": generation,
                        "originalPath": str(completed_target),
                        "workspacePath": str(history_target),
                        "verificationRecord": str(evidence_target),
                        "sourceIssuesRetained": retained_source_issues,
                    },
                },
            )
            _save_waterline_unlocked(layout, data)
        except Exception:
            if evidence_written:
                with suppress(WorkspaceStateError):
                    safe_evidence = _validated_workspace_path(
                        evidence_target,
                        layout.root,
                        "核验记录回滚目标",
                        must_exist=True,
                    )
                    if safe_evidence.is_file():
                        safe_evidence.unlink()
            for archived, original, label in reversed(moved):
                if archived.exists() and not original.exists():
                    _assert_safe_tree(archived, layout.root, f"{label}回滚来源")
                    _validated_workspace_path(
                        original, layout.root, f"{label}回滚目标", must_exist=False
                    )
                    archived.replace(original)
            if completed_parent_created and completed_parent.is_dir():
                with suppress(OSError):
                    completed_parent.rmdir()
            # Restore the exact bytes the file had (the forward save is the last step: unless it landed, nothing is written at all). Re-serialising the
            # previous data would stamp a new ``updatedAt`` and leave a different digest than the one before the attempt.
            if previous_bytes is not None and layout.waterline_json.is_file() and layout.waterline_json.read_bytes() != previous_bytes:
                with suppress(WorkspaceStateError):
                    _atomic_bytes(layout.waterline_json, previous_bytes)
            raise

        result = {
            "status": "COMPLETED",
            "projectNo": project,
            "verificationRecord": str(evidence_target),
            "archivedOriginal": str(completed_target),
            "archivedWorkspace": str(history_target),
            "waterlineJson": str(layout.waterline_json),
        }

    excel_error: str | None = None
    try:
        export_waterline_xlsx(layout)
    except WorkspaceStateError as error:
        excel_error = str(error)
    result["waterlineXlsx"] = str(layout.waterline_xlsx) if excel_error is None else None
    result["waterlineXlsxError"] = excel_error
    return result


def doctor_workspace(
    *,
    work_root: str | os.PathLike[str] | None = None,
    download_dir: str | os.PathLike[str] | None = None,
    config_path: str | os.PathLike[str] | None = None,
    create_layout: bool = False,
) -> dict[str, Any]:
    config, layout = resolve_workspace(
        work_root=work_root,
        download_dir=download_dir,
        config_path=config_path,
        create_layout=create_layout,
    )
    missing = [str(path) for path in _required_directories(layout) if not path.is_dir()]
    if create_layout and not missing:
        initialize_legacy_waterline(layout)
    data = load_waterline(layout) if layout.waterline_json.exists() else _new_waterline(layout)
    return {
        "status": "READY" if not missing else "INCOMPLETE",
        "configPath": str(config.config_path),
        "workRoot": str(layout.root),
        "identityRoot": str(layout.identity_root or layout.root),
        "downloadDir": str(config.download_dir),
        "missingDirectories": missing,
        "waterlineSchema": data["schemaVersion"],
        "caseCount": len(data["cases"]),
        "legacyNeedsReindex": sum(
            1 for record in data["cases"].values() if record.get("state") == "LEGACY_NEEDS_REINDEX"
        ),
    }


__all__ = [
    "BusinessLayout",
    "WATERLINE_JSON_NAME",
    "WATERLINE_XLSX_NAME",
    "WORKSPACE_SCHEMA",
    "WorkspaceConfig",
    "WorkspaceStateError",
    "archive_verified_case",
    "configure_workspace",
    "default_workspace_config_path",
    "doctor_workspace",
    "ensure_workspace_layout",
    "export_waterline_xlsx",
    "initialize_legacy_waterline",
    "load_waterline",
    "read_workspace_config",
    "resolve_workspace",
    "save_waterline",
    "secure_download_dir",
    "secure_workspace_root",
    "upsert_case",
    "workspace_progress",
]

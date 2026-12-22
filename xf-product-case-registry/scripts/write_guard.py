"""Same-target write guard for every real write point (2026-12 T07 target-lock contract).

One contract, reused by every writer in this skill - nightly run records, the case waterline, package attach and archive,
mirror snapshots and Feishu cloud writes - whether it is reached through the CLI or by a direct function call:

1. **Target lock.** A write names its stable targets (``nightly-lane:2026-12-22``, ``case:<项目号>``, ``feishu:<base>/<table>/<key>`` ...).
   Targets are locked in sorted order with a kernel lock (``flock`` / ``msvcrt``; process exit releases it, no PID guessing) and the lock
   is held until the real read-back **and** the result commit are done. A second writer of the same target gets ``TARGET_BUSY`` at every
   point of that window; another target is never blocked. A failed multi-target acquisition releases whatever it took.
2. **Durable intent.** Before the first real side effect an ``intent`` is appended (fsync) to the target's journal; the result is a
   ``final`` event written only after the effect was read back. The journal is keyed by the target, not by the business day, so an
   unresolved intent of yesterday still blocks today (``ORIGINAL_EFFECT_UNKNOWN``) until it is reconciled **read-only** against the
   original expectation (``reconcile``); an old action key is never replayed.
3. **Current generation.** A writer that presents an execution identity (lane + execution key, the one ``nightly bind`` recorded) must be the
   lane's latest unfinished execution (``STALE_GENERATION`` otherwise). An anonymous writer is refused on a lane that has a live bound
   execution (``WRITER_IDENTITY_UNKNOWN``). A new execution may only take over a lane after the old one is *proven* stopped
   (``ORIGINAL_WRITER_NOT_PROVEN_STOPPED``).
4. **Host authority.** The regular scheduled lane of a business day is the T07 domain: its writers need native proof from the trusted
   host (``install_host_authority``). This module cannot mint that proof and has no switch, environment variable or CLI parameter that
   fakes it; without an installed authority such writes are refused (``NO_HOST_AUTHORITY``) and production stays blocked.
   Manual lanes (``YYYY-MM-DD@编号``), lane-less maintenance and read-only commands are not affected by that rule.

Windows and WSL use the kernel locks of their own host. Whether a lock on one ``/mnt/d`` file excludes a writer on the other host is a
property of the file system that must be proven where it is used; this module only reports its own host and never assumes it.

Standard library only.
"""

from __future__ import annotations

import contextlib
import contextvars
import functools
import hashlib
import inspect
import json
import os
import socket
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

GUARD_DIR = "写入保护"
SHANGHAI = ZoneInfo("Asia/Shanghai")
DEFAULT_WAIT_SECONDS = 0.0
MAX_TARGETS = 800        # one open lock file per target: well below the usual 1024 descriptor limit


class GuardRefused(Exception):
    """A write that must not happen now. ``code`` is stable; the text says what to read back or reconcile first."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class WriterIdentity:
    """Who writes. ``lane`` + ``run_key`` are an execution recorded by ``nightly bind`` (``run_key`` = ``nightly.execution_key``);
    an empty lane is manual maintenance, which names only its ``actor``."""

    lane: str = ""
    run_key: str = ""
    actor: str = ""

    @property
    def is_execution(self) -> bool:
        return bool(self.lane and self.run_key)

    def label(self) -> str:
        return f"{self.lane}#{self.run_key}" if self.is_execution else f"manual:{self.actor or '-'}"


@dataclass(frozen=True)
class StopProof:
    """Operator/host statement that the original writer and its child processes no longer write."""

    original: str
    parent_stopped: bool
    children_stopped: bool


class HostAuthority(Protocol):
    def verify(self, identity: WriterIdentity, targets: Sequence[str]) -> None:
        """Raise ``GuardRefused`` unless the trusted host proves this writer is the only live native T07 execution and holds the
        cross-entry exclusion for ``targets`` until the guarded block ends."""


_HOST_AUTHORITY: HostAuthority | None = None
_IDENTITY: contextvars.ContextVar[WriterIdentity | None] = contextvars.ContextVar("write_guard_identity", default=None)
_LOCAL = threading.local()


def install_host_authority(authority: HostAuthority | None) -> None:
    """Trusted host code only. Production has no default authority."""
    global _HOST_AUTHORITY
    _HOST_AUTHORITY = authority


def host_authority() -> HostAuthority | None:
    return _HOST_AUTHORITY


@contextlib.contextmanager
def session(identity: WriterIdentity | None) -> Iterator[None]:
    """Every guarded write inside this block (any module, any depth) is made as ``identity``."""
    token = _IDENTITY.set(identity)
    try:
        yield
    finally:
        _IDENTITY.reset(token)


def current_identity() -> WriterIdentity | None:
    return _IDENTITY.get()


# ----------------------------------------------------------------------------------------------------------------------------
# targets, journal, locks
# ----------------------------------------------------------------------------------------------------------------------------

def target_key(kind: str, *parts: str) -> str:
    """``kind:part/part`` - the stable key every entry derives for the same real object."""
    if not kind or any(not str(part).strip() for part in parts):
        raise GuardRefused("TARGET_UNKNOWN", "写入目标缺少稳定键，拒绝")
    return kind + ":" + "/".join(str(part).strip().replace("\\", "/") for part in parts)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


def sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _guard_dir(root: Path) -> Path:
    return Path(root) / GUARD_DIR


def _now() -> str:
    return datetime.now(SHANGHAI).isoformat(timespec="seconds")


def _start_token(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return ""


def _process_alive(pid: int, token: str) -> bool | None:
    """True/False for a process of this host; None when this interpreter cannot tell."""
    if os.name == "nt":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return bool(ok) and code.value == 259
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    if not Path("/proc").is_dir():
        return None
    current = _start_token(int(pid))
    if not current:
        return False
    return current == token if token else True


def _journal_path(root: Path, target: str) -> Path:
    return _guard_dir(root) / f"{_digest(target)}.jsonl"


def _lock_path(root: Path, target: str) -> Path:
    return _guard_dir(root) / f"{_digest(target)}.lock"


def _hold_path(root: Path, target: str) -> Path:
    return _guard_dir(root) / f"{_digest(target)}.hold"


def _owner() -> dict[str, Any]:
    return {"host": socket.gethostname(), "os": os.name, "pid": os.getpid(), "start": _start_token(os.getpid()), "at": _now()}


def _claim_hold(root: Path, target: str) -> None:
    """The cross-host half of the target lock. Kernel locks (``flock`` in WSL, ``msvcrt`` in Windows) do NOT exclude each other on one
    ``/mnt/d`` file (measured 2026-12-22), so the holder also creates ``<target>.hold`` exclusively - file creation is atomic for both hosts.

    Called with this host's kernel lock held: a hold left by this very host and operating system is a dead holder's (the kernel lock proves
    nobody of this host holds the target) and is taken over; a hold of the other side is refused until its owner releases it or an operator
    proves it stopped (``clear_foreign_hold``)."""
    path = _hold_path(root, target)
    mine = _owner()
    payload = (json.dumps(mine, sort_keys=True) + "\n").encode("utf-8")
    for _ in range(2):
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        except FileExistsError:
            try:
                other = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise GuardRefused("TARGET_BUSY", f"目标 {target} 的跨端持有标记存在但读不清（可能正在写入），拒绝") from None
            if other.get("host") == mine["host"] and other.get("os") == mine["os"]:
                with contextlib.suppress(FileNotFoundError):
                    path.unlink()                                  # the same host's dead holder: we hold the kernel lock, so nobody of this host is in
                continue
            raise GuardRefused("TARGET_BUSY", f"目标 {target} 正被另一端（{other.get('os')}/{other.get('host')} pid {other.get('pid')}）持有或其持有者异常退出："
                                              "两端内核锁互不排斥，无法证明它已停写；等它结束，或核实停写后用 write-guard release-hold") from None
        try:
            os.write(descriptor, payload)
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        return
    raise GuardRefused("TARGET_BUSY", f"目标 {target} 的跨端持有标记反复冲突，拒绝")


def _drop_hold(root: Path, target: str) -> None:
    path = _hold_path(root, target)
    with contextlib.suppress(OSError, ValueError):
        owner = json.loads(path.read_text(encoding="utf-8"))
        if owner.get("pid") == os.getpid() and owner.get("host") == socket.gethostname() and owner.get("os") == os.name:
            path.unlink()


def clear_foreign_hold(root: Path, target: str, stop: StopProof | None) -> dict[str, Any]:
    """Remove a hold left by the other side only after its owner is proven stopped (parent and children); never touches a business write."""
    path = _hold_path(Path(root), target)
    if not path.is_file():
        raise GuardRefused("EXACT_ORIGINAL_INTENT_NOT_FOUND", f"{target} 没有持有标记")
    owner = json.loads(path.read_text(encoding="utf-8"))
    label = f"{owner.get('os')}/{owner.get('host')}#{owner.get('pid')}"
    if stop is None or stop.original != label or stop.parent_stopped is not True or stop.children_stopped is not True:
        raise GuardRefused("ORIGINAL_WRITER_NOT_PROVEN_STOPPED", f"持有者 {label} 没有被证明停写（停写证明须点名它，且父子进程都已停）")
    path.unlink()
    return owner


def read_journal(root: Path, target: str) -> list[dict[str, Any]]:
    """All durable events of one target. A torn last line is an append that never became durable and is ignored; any other damage refuses."""
    path = _journal_path(root, target)
    if not path.is_file():
        return []
    lines = path.read_bytes().split(b"\n")
    events: list[dict[str, Any]] = []
    for index, raw in enumerate(lines):
        if not raw.strip():
            continue
        try:
            events.append(json.loads(raw.decode("utf-8")))
        except (ValueError, UnicodeError) as error:
            if index == len(lines) - 1:
                continue
            raise GuardRefused("JOURNAL_UNREADABLE", f"{path.name} 第 {index + 1} 行损坏，不能判断原动作效果，须人工对账") from error
    return events


def _append(root: Path, target: str, event: dict[str, Any]) -> None:
    path = _journal_path(root, target)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = (json.dumps({"target": target, "at": _now(), **event}, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
    try:
        view = memoryview(line)
        while view:                                         # a long record (full project evidence) must never land half-written
            view = view[os.write(descriptor, view):]
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def pending_intents(root: Path, target: str) -> list[dict[str, Any]]:
    """Intents with no terminal ``final`` event, oldest first. A ``NOT_ATTEMPTED`` final closes an intent that never reached its effect."""
    open_: dict[str, dict[str, Any]] = {}
    for event in read_journal(root, target):
        if event.get("event") == "intent":
            open_[event["action"]] = {**event, "effects": []}
        elif event.get("event") == "expect" and event.get("action") in open_:
            open_[event["action"]]["effects"].append(event["effect"])
        elif event.get("event") == "started" and event.get("action") in open_:
            open_[event["action"]]["started"] = True
        elif event.get("event") == "final":
            open_.pop(event.get("action"), None)
    return list(open_.values())


def action_known(root: Path, target: str, action: str) -> bool:
    return any(e.get("event") == "intent" and e.get("action") == action for e in read_journal(root, target))


class _TargetLock:
    def __init__(self, path: Path):
        self.path = path
        self.stream: Any = None

    def acquire(self, wait: float) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = self.path.open("a+b")
        if self.stream.seek(0, 2) == 0:
            self.stream.write(b"0")
            self.stream.flush()
        deadline = time.monotonic() + max(0.0, wait)
        while True:
            self.stream.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(self.stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except OSError:
                if time.monotonic() >= deadline:
                    self.stream.close()
                    self.stream = None
                    return False
                time.sleep(0.02)

    def release(self) -> None:
        if self.stream is None:
            return
        try:
            self.stream.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self.stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.stream, fcntl.LOCK_UN)
        finally:
            self.stream.close()
            self.stream = None


def _held() -> dict[tuple[str, str], "Guard"]:
    if not hasattr(_LOCAL, "held"):
        _LOCAL.held = {}
    return _LOCAL.held


def _stack() -> list["Guard"]:
    if not hasattr(_LOCAL, "stack"):
        _LOCAL.stack = []
    return _LOCAL.stack


def note_replace(path: Path, data: bytes) -> None:
    """Called by low-level whole-file writers just before the replacement: journals the expected digest if a guard is active."""
    if _stack():
        _stack()[-1].expect_replace(Path(path), data)


def note_append(path: Path, data: bytes) -> None:
    if _stack():
        _stack()[-1].expect_append(Path(path), data)


def note_file(path: Path, sha256: str | None) -> None:
    if _stack():
        _stack()[-1].expect_file(Path(path), sha256)


def active_guard() -> "Guard | None":
    return _stack()[-1] if _stack() else None


def holds(target: str) -> bool:
    """Does this thread hold the guard of ``target`` (in any data root) right now? Low-level writers use it to refuse unguarded direct calls."""
    return any(key[1] == target for key in _held())


def holds_kind(kind: str) -> bool:
    """Does this thread hold any guard target of this kind (``feishu-ledger`` ...)? For writers that cannot know the exact target."""
    return any(key[1].startswith(kind + ":") for key in _held())


def runtime_of(path: Path) -> Path:
    """The ``运行记录`` folder above ``path`` (where the data root's locks and journals live), else ``path``'s parent."""
    path = Path(path)
    for parent in (path, *path.parents):
        if parent.name == "运行记录":
            return parent
    return path.parent


def require_held(target: str, what: str = "") -> "Guard":
    guard = next((g for key, g in _held().items() if key[1] == target), None)
    if guard is None:
        raise GuardRefused("GUARD_NOT_HELD", f"{what or '该写入'}没有持有目标 {target} 的同目标锁与意图：不允许绕过受管入口直接写")
    return guard


def authorise_write(target: str, *, root: Path | None, what: str = "") -> "Guard":
    """The check made at the moment a real external write is about to be sent (cloud transport): the **same data root**, the **same canonical
    target** and the **current** writer identity and generation - not merely 'some lock is held somewhere'.

    ``root`` is the runtime root of the data root the caller says the write belongs to (``None`` = the caller declared none: refused).
    A lock of another data root or another target never authorises it; a writer whose lane moved on since the lock was taken is refused
    here even though it still holds the lock."""
    if root is None:
        raise GuardRefused("TRANSPORT_ROOT_UNBOUND", f"{what or '该写入'}没有声明所属业务根：不允许绕过受管入口直接写")
    scope = str(Path(root).resolve())
    guard = _held().get((scope, target))
    if guard is None:
        raise GuardRefused("GUARD_NOT_HELD", f"{what or '该写入'}没有在业务根 {scope} 持有目标 {target} 的同目标锁：其他根、其他表或其他键的锁不授权它")
    if guard.recovery:
        raise GuardRefused("RECOVERY_READ_ONLY", "项目恢复只读回原效果，不产生任何业务写入")
    identity = current_identity() or guard.identity
    _check_identity(guard.root, identity, guard.targets, _lanes_of(guard.targets), action=guard.action)
    _same_writer(identity, [guard])
    _ticket_gate(what or "外部写入")
    return guard


# ----------------------------------------------------------------------------------------------------------------------------
# lane facts (the nightly run record is the source of the current generation)
# ----------------------------------------------------------------------------------------------------------------------------

def _nightly():
    import importlib

    return importlib.import_module(f"{__package__}.nightly" if __package__ else "nightly")


def _lane_run(root: Path, lane: str) -> dict[str, Any] | None:
    nightly = _nightly()
    return nightly._load(nightly._run_dir(root, lane) / "run.json", None)


def lanes_of_day(root: Path, day: str) -> list[str]:
    """The regular lane of a business day and every numbered manual lane recorded for it (``day@id``)."""
    base = day.partition("@")[0]
    found = [lane for lane in _nightly()._run_days(root, lanes=True) if lane == base or lane.startswith(base + "@")]
    return sorted({base, *found})


def identity_for_run_key(root: Path, lane: str, run_key: str) -> WriterIdentity | None:
    """The execution identity a file writer names with ``(lane, run_key)``, when that key belongs to an execution the lane has recorded
    (live or ended - an ended one is then refused as stale). A bare business day names the day's regular lane **and its numbered manual lanes**
    (a caller that only knows the date still presents the key of the lane that really issued it). A key that no execution carries is a plain
    label, so it names no writer."""
    if not lane or not run_key:
        return None
    nightly = _nightly()
    candidates = lanes_of_day(root, lane) if is_regular_lane(lane) else [lane]
    for candidate in candidates:
        for item in (_lane_run(root, candidate) or {}).get("executions") or []:
            if nightly.execution_key(item) == run_key:
                return WriterIdentity(lane=candidate, run_key=run_key)
    return None


def is_regular_lane(lane: str) -> bool:
    return bool(lane) and "@" not in lane


def lane_target(lane: str) -> str:
    return target_key("nightly-lane", lane)


def live_executions(run: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [item for item in (run or {}).get("executions") or [] if not item.get("endedAt")]


def execution_stopped(item: dict[str, Any]) -> bool | None:
    """Is a bound execution proven not to write any more? ended in the record, or its runner process is gone on this host."""
    if item.get("endedAt"):
        return True
    nightly = _nightly()
    alive = nightly._pid_alive(int(item.get("runnerPid") or 0), str(item.get("runner") or "claude-exec")) if item.get("runnerPid") else None
    return None if alive is None else (not alive)


def process_exists(pid: int) -> bool | None:
    """Does this process still exist on this host? ``False`` is the only proof the OS gives where the command line cannot be read (Windows python)."""
    return _process_alive(int(pid), "")


def human_started(run: dict[str, Any] | None) -> bool:
    """Is this regular-lane run of the *manual class* (first trigger ``manual``, or it carries a manual authorisation)? This only **classifies**
    the run - a caller-supplied trigger label never grants anything: every write of a manual-class run is checked against an independent
    manual authorisation (``ManualAuthority``), and a manual-class run without one is refused."""
    run = run or {}
    triggers = run.get("triggers") or []
    return bool(run.get("manualAuthorization")) or (bool(triggers) and (triggers[0] or {}).get("kind") == "manual")


def manual_class(lane: str, run: dict[str, Any] | None) -> bool:
    return bool(lane) and (not is_regular_lane(lane) or human_started(run))


def stored_grant(run: dict[str, Any] | None) -> str | None:
    grant = (run or {}).get("manualAuthorization") or {}
    return str(grant["id"]) if isinstance(grant, dict) and grant.get("id") else None


def _verify_manual(root: Path, lane: str, grant_id: str | None, action: str, targets: Sequence[str]) -> None:
    authority = _MANUAL_AUTHORITY
    if authority is None:
        raise GuardRefused("NO_MANUAL_AUTHORIZATION", "没有可用的人工授权核验：人工与手工通道的写入需要独立人工授权，不接受 manual 触发标签或自报身份")
    authority.verify(root=Path(root), lane=lane, grant_id=grant_id, action=action, targets=list(targets))


def _check_identity(root: Path, identity: WriterIdentity | None, targets: Sequence[str], lanes: Iterable[str], claim: bool = False,
                    needs_host: bool | str = False, action: str = "", manual_grant: str | None = None) -> None:
    """Generation and authority checks (``guarded`` runs them before taking the locks and again under them, and every landing again).

    ``claim`` is a writer that is not an execution yet or only closes one (``begin`` / ``bind`` / ``bind-end``): it presents no
    generation, so only the authority rule applies, and only when ``needs_host`` (the call starts or continues a regular-lane writer) or when
    it is a manual start naming an authorisation (``manual_grant``; ``""`` = a manual start without one).

    Authority: a **scheduled** regular lane needs the trusted host; a **manual-class** lane (a numbered manual run, or a regular run opened by a
    person) needs an independent manual authorisation that is valid *now* for this root, lane, action and every target - re-read on every call."""
    nightly = _nightly()
    if claim:
        lane = identity.lane if identity is not None and identity.lane else next(iter(sorted(lanes)), "")
        if manual_grant is not None:                       # a manual start: the authorisation is verified at the actual opening point
            _verify_manual(root, lane, manual_grant or None, action, targets)
            return
        if needs_host and identity is not None:
            run = _lane_run(root, identity.lane)
            if needs_host != "always" and manual_class(identity.lane, run):
                _verify_manual(root, identity.lane, stored_grant(run), action, targets)
                return
            if (needs_host == "always" and is_regular_lane(identity.lane)) or (is_regular_lane(identity.lane) and not manual_class(identity.lane, run)):
                authority = _HOST_AUTHORITY
                if authority is None:
                    raise GuardRefused("NO_HOST_AUTHORITY", "常规业务日是 T07 受信宿主范围：没有宿主原生执行证明与跨入口排他，拒绝开轮或绑定执行")
                authority.verify(identity, list(targets))
        return
    if identity is not None and identity.is_execution:
        run = _lane_run(root, identity.lane)
        state = nightly.execution_status(run, identity.lane, identity.run_key)
        if not state["ok"]:
            raise GuardRefused("STALE_GENERATION", "；".join(state["reasons"]) or "执行代次已失效")
        if manual_class(identity.lane, run):
            _verify_manual(root, identity.lane, stored_grant(run), action, targets)
        elif is_regular_lane(identity.lane):
            authority = _HOST_AUTHORITY
            if authority is None:
                raise GuardRefused("NO_HOST_AUTHORITY", "常规业务日是 T07 受信宿主范围：没有宿主原生执行证明与跨入口排他，拒绝写入")
            authority.verify(identity, list(targets))
        return
    for lane in lanes:
        live = live_executions(_lane_run(root, lane))
        if live:
            raise GuardRefused("WRITER_IDENTITY_UNKNOWN", f"通道 {lane} 有未结束的绑定执行（{nightly.execution_key(live[-1])}）：写入方必须出示该执行身份，匿名写入拒绝")


def _same_writer(identity: WriterIdentity | None, outer: Sequence["Guard"]) -> None:
    """A re-entering call must be the writer that holds the outer guard: an execution identity is never swapped for another one,
    and an outer execution is never downgraded to a different (manual) identity. The outer guard is left untouched when this refuses."""
    for guard in outer:
        mine = guard.identity
        if mine is None or not mine.is_execution or identity is None:
            continue
        if not identity.is_execution or (identity.lane, identity.run_key) != (mine.lane, mine.run_key):
            raise GuardRefused("WRITER_IDENTITY_MISMATCH", f"持锁的写入方是 {mine.label()}，重入调用以 {identity.label()} 写入：拒绝，外层状态保持不变")


# ----------------------------------------------------------------------------------------------------------------------------
# independent manual authorisation (a person at a terminal - never a label, a default or a self-declared name)
# ----------------------------------------------------------------------------------------------------------------------------

MANUAL_DIR = "人工授权"
MAX_MANUAL_TTL_SECONDS = 24 * 3600
DEFAULT_MANUAL_TTL_SECONDS = 8 * 3600


class ManualAuthority(Protocol):
    def verify(self, *, root: Path, lane: str, grant_id: str | None, action: str, targets: Sequence[str]) -> None:
        """Raise ``GuardRefused`` unless ``grant_id`` is an authorisation that is valid right now for this data root, this lane, this action
        and every one of ``targets`` (not expired, not revoked, issued by a person at an interactive terminal)."""


_MANUAL_AUTHORITY: ManualAuthority | None = None


def install_manual_authority(authority: ManualAuthority | None) -> None:
    """Trusted host code (or the unit-test stand-in). The default is this module's record verifier (``RecordManualAuthority``)."""
    global _MANUAL_AUTHORITY
    _MANUAL_AUTHORITY = authority


def manual_authority() -> ManualAuthority | None:
    return _MANUAL_AUTHORITY


_CONFIRM_TOKEN = object()


@dataclass(frozen=True)
class TerminalConfirmation:
    """A person typed the confirmation phrase at an interactive terminal (stdin and stdout are TTYs). Only ``confirm_on_terminal`` builds one."""

    lane: str
    code: str
    at: str
    _token: Any = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._token is not _CONFIRM_TOKEN:
            raise GuardRefused("MANUAL_CONFIRMATION_FORGED", "终端确认只能由 confirm_on_terminal 在交互终端上产生")


def confirm_on_terminal(lane: str, *, stdin: Any = None, stdout: Any = None) -> TerminalConfirmation:
    """Ask the person at this terminal to type ``AUTHORIZE <lane> <code>`` (the code is printed here and random every time). Refuses when stdin
    or stdout is not an interactive terminal, so a pipe, a scheduler or an agent's subprocess cannot answer."""
    import sys

    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    try:
        interactive = bool(stdin.isatty() and stdout.isatty())
    except (AttributeError, ValueError):
        interactive = False
    if not interactive:
        raise GuardRefused("MANUAL_NOT_INTERACTIVE", "人工授权只能在交互终端上签发：标准输入输出不是终端，拒绝")
    code = os.urandom(3).hex()
    stdout.write(f"确认人工授权通道 {lane}：请原样输入  AUTHORIZE {lane} {code}\n> ")
    stdout.flush()
    typed = (stdin.readline() or "").strip()
    if typed != f"AUTHORIZE {lane} {code}":
        raise GuardRefused("MANUAL_CONFIRMATION_FAILED", "确认语不符：没有签发")
    return TerminalConfirmation(lane=lane, code=code, at=_now(), _token=_CONFIRM_TOKEN)


def _grant_dir(root: Path) -> Path:
    return _guard_dir(root) / MANUAL_DIR


def _grant_digest(record: dict[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k not in ("digest", "revokedAt", "revokedBy")}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def issue_manual_authorization(root: Path, *, lane: str, operator: str, reason: str, confirmation: TerminalConfirmation,
                               ttl_seconds: int = DEFAULT_MANUAL_TTL_SECONDS, actions: Sequence[str] = ("*",), targets: Sequence[str] = ("*",)) -> dict[str, Any]:
    """Record one authorisation bound to this data root, this lane, the named action patterns and target patterns, with a short life.
    ``confirmation`` proves a person answered at a terminal for this very lane; nothing else can sign."""
    if not isinstance(confirmation, TerminalConfirmation) or confirmation.lane != lane:
        raise GuardRefused("MANUAL_CONFIRMATION_FAILED", "没有对应通道的终端确认")
    if not lane or not str(operator).strip() or not str(reason).strip():
        raise GuardRefused("MANUAL_AUTHORIZATION_INVALID", "授权需要通道、操作者和原因")
    if not 60 <= int(ttl_seconds) <= MAX_MANUAL_TTL_SECONDS:
        raise GuardRefused("MANUAL_AUTHORIZATION_INVALID", f"授权有效期须在 60 秒到 {MAX_MANUAL_TTL_SECONDS} 秒之间")
    now = datetime.now(SHANGHAI)
    record = {"id": "ma-" + os.urandom(8).hex(), "root": str(Path(root).resolve()), "lane": lane, "operator": str(operator).strip(), "reason": str(reason).strip()[:300],
              "actions": [str(a) for a in actions], "targets": [str(t) for t in targets], "issuedAt": now.isoformat(timespec="seconds"),
              "expiresAt": datetime.fromtimestamp(now.timestamp() + int(ttl_seconds), SHANGHAI).isoformat(timespec="seconds"),
              "confirmedAt": confirmation.at, "host": socket.gethostname(), "pid": os.getpid()}
    record["digest"] = _grant_digest(record)
    folder = _grant_dir(Path(root))
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{record['id']}.json"
    with path.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False, indent=1) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    return record


def load_manual_grant(root: Path, grant_id: str) -> dict[str, Any]:
    if not grant_id or "/" in grant_id or "\\" in grant_id or ".." in grant_id:
        raise GuardRefused("MANUAL_AUTHORIZATION_INVALID", "授权标识无效")
    path = _grant_dir(Path(root)) / f"{grant_id}.json"
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise GuardRefused("MANUAL_AUTHORIZATION_INVALID", f"找不到或读不出人工授权 {grant_id}") from error
    if not isinstance(record, dict) or record.get("id") != grant_id or record.get("digest") != _grant_digest(record):
        raise GuardRefused("MANUAL_AUTHORIZATION_INVALID", f"人工授权 {grant_id} 摘要不符（被改过或不是签发的原件）")
    return record


def revoke_manual_authorization(root: Path, grant_id: str, *, by: str) -> dict[str, Any]:
    """Revocation only ever narrows: anyone with the business root may revoke; the verifier refuses a revoked record from then on."""
    record = load_manual_grant(root, grant_id)
    if not record.get("revokedAt"):
        record = {**record, "revokedAt": datetime.now(SHANGHAI).isoformat(timespec="seconds"), "revokedBy": str(by)[:80]}
        path = _grant_dir(Path(root)) / f"{grant_id}.json"
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        os.replace(temp, path)
    return record


class RecordManualAuthority:
    """The record verifier: the authorisation file written by ``issue_manual_authorization`` is re-read and re-checked on every call."""

    def verify(self, *, root: Path, lane: str, grant_id: str | None, action: str, targets: Sequence[str]) -> None:
        import fnmatch

        if not grant_id:
            raise GuardRefused("NO_MANUAL_AUTHORIZATION", f"通道 {lane} 属人工通道，没有独立人工授权（--authorization）：触发标签 manual 与自报身份都不授予写权限")
        record = load_manual_grant(root, grant_id)
        if record["root"] != str(Path(root).resolve()):
            raise GuardRefused("MANUAL_AUTHORIZATION_SCOPE", "授权属于另一个业务根")
        if record["lane"] != lane:
            raise GuardRefused("MANUAL_AUTHORIZATION_SCOPE", f"授权属于通道 {record['lane']}，不是 {lane}")
        if record.get("revokedAt"):
            raise GuardRefused("MANUAL_AUTHORIZATION_REVOKED", f"授权 {grant_id} 已被撤销")
        if datetime.fromisoformat(record["expiresAt"]) <= datetime.now(SHANGHAI):
            raise GuardRefused("MANUAL_AUTHORIZATION_EXPIRED", f"授权 {grant_id} 已过期")
        family = action.split(":", 1)[0]
        if action and not any(fnmatch.fnmatchcase(family, pattern) or fnmatch.fnmatchcase(action, pattern) for pattern in record["actions"]):
            raise GuardRefused("MANUAL_AUTHORIZATION_SCOPE", f"授权不含动作 {family}")
        outside = [t for t in targets if not any(fnmatch.fnmatchcase(t, pattern) for pattern in record["targets"])]
        if outside:
            raise GuardRefused("MANUAL_AUTHORIZATION_SCOPE", f"授权不含目标 {outside[0]}")


_MANUAL_AUTHORITY = RecordManualAuthority()


# ----------------------------------------------------------------------------------------------------------------------------
# the guard
# ----------------------------------------------------------------------------------------------------------------------------

@dataclass
class Guard:
    root: Path
    targets: tuple[str, ...]
    action: str
    identity: WriterIdentity | None
    began: bool = False
    settled: bool = False
    effects: list[dict[str, Any]] = field(default_factory=list)
    owned_targets: tuple[str, ...] = ()
    recovery: bool = False

    def _write_event(self, event: dict[str, Any]) -> None:
        for target in self.owned_targets:
            _append(self.root, target, {"action": self.action, **event})

    def recheck(self) -> None:
        """Every landing re-verifies the writer: its generation is still the lane's current one (a numbered manual sub-lane included) and the
        host rule still holds. Taking the lock once at the start is not enough for a writer that outlives its generation."""
        identity = current_identity() or self.identity
        if identity is not None and identity.is_execution:
            _check_identity(self.root, identity, self.targets, _lanes_of(self.targets), action=self.action)

    def _landing(self, path: Path) -> None:
        if self.recovery:
            raise GuardRefused("RECOVERY_READ_ONLY", "项目恢复只读回原效果，不产生任何业务写入")
        self.recheck()
        _effect_hook(self, Path(path))

    def expect_replace(self, path: Path, data: bytes) -> None:
        """Journal the digest this whole-file replacement must leave behind, durably, before the replacement happens."""
        self._landing(path)
        self.began = True
        effect = {"mode": "replace", "path": str(path), "before": sha256_file(path), "after": hashlib.sha256(data).hexdigest()}
        self.effects.append(effect)
        self._write_event({"event": "expect", "effect": effect})

    def expect_append(self, path: Path, data: bytes) -> None:
        self._landing(path)
        self.began = True
        offset = path.stat().st_size if path.is_file() else 0
        effect = {"mode": "append", "path": str(path), "offset": offset, "length": len(data), "sha": hashlib.sha256(data).hexdigest()}
        self.effects.append(effect)
        self._write_event({"event": "expect", "effect": effect})

    def expect_file(self, path: Path, sha256: str | None) -> None:
        """A file that must exist with this digest afterwards (move/copy/archive result); ``None`` digest = existence only."""
        self._landing(path)
        self.began = True
        effect = {"mode": "file", "path": str(path), "sha": sha256}
        self.effects.append(effect)
        self._write_event({"event": "expect", "effect": effect})

    def started(self) -> None:
        """The first real external side effect is about to be sent (cloud write, rename, delete): no longer a cancellable intent."""
        if self.recovery:
            raise GuardRefused("RECOVERY_READ_ONLY", "项目恢复只读回原效果，不产生任何业务写入")
        _ticket_gate("外部写入")
        if not self.began:
            self._write_event({"event": "started"})          # durable: an intent that never reached the outside is told apart from one that did
        self.began = True

    def settle(self, outcome: str, evidence: str) -> None:
        """Commit the read-back result. ``APPLIED`` / ``NOT_APPLIED`` need evidence; anything else stays pending (unknown)."""
        if outcome not in ("APPLIED", "NOT_APPLIED") or not str(evidence).strip():
            raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "效果没有回读证据，意图保持待核")
        self._write_event({"event": "final", "outcome": outcome, "evidence": str(evidence)[:500]})
        self.settled = True

    def settle_from_effects(self) -> str:
        outcome, evidence = check_effects(self.effects)
        if outcome == "UNKNOWN":
            raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", f"写后回读与预期不符，意图保持待核：{evidence}")
        self.settle(outcome, evidence)
        return outcome


def check_effects(effects: Sequence[dict[str, Any]]) -> tuple[str, str]:
    """Read-only comparison of the journaled expectations with the files as they are now: APPLIED / NOT_APPLIED / UNKNOWN."""
    if not effects:
        return "UNKNOWN", "没有可回读的预期"
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    plain: list[dict[str, Any]] = []
    for effect in effects:                    # one path changed several times in one action (write, then roll back): first "before", last "after"
        if effect["mode"] == "append":
            plain.append(effect)
        elif effect["mode"] == "replace":
            key = ("replace", effect["path"])
            merged[key] = {**effect, "before": merged[key]["before"]} if key in merged else dict(effect)
        else:
            merged[("file", effect["path"])] = dict(effect)
    state: list[str] = []
    notes: list[str] = []
    for effect in [*merged.values(), *plain]:
        path = Path(effect["path"])
        mode = effect["mode"]
        if mode == "replace":
            now = sha256_file(path)
            if effect["before"] == effect["after"]:          # written and rolled back, or an identical rewrite: no difference to read back
                state.append("S" if now == effect["after"] else "?")
            else:
                state.append("A" if now == effect["after"] else "N" if now == effect["before"] else "?")
            notes.append(f"{path.name}={(now or 'absent')[:12]}")
        elif mode == "append":
            try:
                with path.open("rb") as stream:
                    stream.seek(effect["offset"])
                    block = stream.read(effect["length"])
                size_ok = len(block) == effect["length"] and hashlib.sha256(block).hexdigest() == effect["sha"]
                state.append("A" if size_ok else "N" if path.stat().st_size <= effect["offset"] else "?")
            except OSError:
                state.append("N" if not path.exists() and effect["offset"] == 0 else "?")
            notes.append(f"{path.name}+{effect['length']}@{effect['offset']}")
        else:
            now = sha256_file(path)
            exists = path.exists()
            applied = exists and (effect.get("sha") in (None, now))
            state.append("A" if applied else "N" if not exists else "?")
            notes.append(f"{path.name}={(now or ('dir' if exists else 'absent'))[:12]}")
    decisive = {x for x in state if x != "S"}
    if "?" not in state and decisive <= {"A"}:
        return "APPLIED", "; ".join(notes)
    if "?" not in state and decisive == {"N"}:
        return "NOT_APPLIED", "; ".join(notes)
    return "UNKNOWN", "; ".join(notes)


def _normalise(targets: Iterable[str]) -> tuple[str, ...]:
    result = tuple(sorted(set(targets)))
    if not result or len(result) > MAX_TARGETS or any(":" not in t for t in result):
        raise GuardRefused("TARGET_UNKNOWN", "写入目标为空、过多或不是稳定键")
    return result


def _lanes_of(targets: Sequence[str]) -> list[str]:
    return [t.split(":", 1)[1] for t in targets if t.startswith("nightly-lane:")]


@contextlib.contextmanager
def guarded(root: Path, targets: Iterable[str], *, action: str, identity: WriterIdentity | None = None,
            wait: float = DEFAULT_WAIT_SECONDS, detail: str = "", reentrant_ok: bool = True, lanes: Iterable[str] = (),
            claim: bool = False, needs_host: bool | str = False, journal: bool = True, recovery: bool = False,
            manual_grant: str | None = None) -> Iterator[Guard]:
    """Hold every target until the effect is read back and the result is committed.

    ``root`` is the runtime root of one business data root (``<业务根>/运行记录``); it carries the locks and journals of that data root.
    ``action`` is the stable intent key of this one effect: the same key is never granted twice for one target (read back instead).
    ``journal=False`` keeps lock, generation and host checks but leaves the intent journal to the caller's own ledger (the Feishu
    ledger is already a per-target intent/final/reconcile journal and stays the only judge of cloud effects).
    ``recovery=True`` is the read-only guard of a project reconcile: it takes the locks and checks the identity, never writes an intent,
    refuses every landing, and is the only mode that does not stop at an unresolved project action.
    """
    root = Path(root)
    identity = identity or current_identity()
    wanted = _normalise(targets)
    held = _held()
    scope = str(root.resolve())
    covered = [t for t in wanted if (scope, t) in held]
    outer = list({id(held[(scope, t)]): held[(scope, t)] for t in covered}.values())
    if outer and identity is None:                              # a nested call never drops to anonymous: it writes as the outer writer
        identity = next((g.identity for g in outer if g.identity is not None), None)
    check_lanes = sorted({*_lanes_of(wanted), *lanes})
    if outer:                                                   # re-entry is a new write point: same root (the key), same targets, same writer, current generation
        _check_identity(root, identity, wanted, check_lanes, claim, needs_host, action, manual_grant)
        _same_writer(identity, outer)
    if len(covered) == len(wanted) and reentrant_ok:
        yield held[(scope, covered[0])]                      # nested call inside a guard that already covers all of these targets
        return
    fresh = tuple(t for t in wanted if (scope, t) not in held)
    if not outer:
        _check_identity(root, identity, wanted, check_lanes, claim, needs_host, action, manual_grant)
    locks: list[_TargetLock] = []
    holds: list[str] = []
    owned: list[str] = []
    journal = journal and not recovery
    guard = Guard(root=root, targets=wanted, action=action, identity=identity, recovery=recovery)
    ticket = active_ticket()
    if ticket is not None and not recovery:
        _ticket_gate("新的共享子动作")                          # a project action's sub-actions start only after the shared side re-read its registration
    try:
        for target in fresh:                                  # sorted: the same order in every process, never a lock cycle
            lock = _TargetLock(_lock_path(root, target))
            if not lock.acquire(wait):
                raise GuardRefused("TARGET_BUSY", f"同目标 {target} 正被另一个写入方持有，到其读回并提交结果后才可写")
            locks.append(lock)
            _claim_hold(root, target)
            holds.append(target)
            owned.append(target)
        _check_identity(root, identity, wanted, check_lanes, claim, needs_host, action, manual_grant)      # again under the lock: the answer may have changed while waiting
        if not recovery:                                      # project actions are dateless and judged whatever the journal flag: yesterday, another generation,
            _refuse_if_project_pending(root, fresh, own=ticket.binding.key if ticket else None, what=f"目标 {', '.join(fresh)[:120]} ")   # a direct caller
        for target in fresh if journal else ():
            pending = [p for p in pending_intents(root, target) if not _project_exempt(root, target, p)]
            if pending:
                first = pending[0]
                raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", f"目标 {target} 有未核对的原动作 {first['action']}（{first.get('day', '')} {first.get('writer', '')}）：先只读回读并 reconcile，不得重放")
            if action_known(root, target, action):
                raise GuardRefused("ORIGINAL_ACTION_ALREADY_RECORDED", f"动作 {action} 已在 {target} 登记过：回读原效果，不重发")
        guard.owned_targets = tuple(owned) if journal else ()
        who = identity.label() if identity else "anonymous"
        for target in owned if journal else ():
            _append(root, target, {"event": "intent", "action": action, "day": _now()[:10], "writer": who,
                                   "lane": identity.lane if identity else "", "runKey": identity.run_key if identity else "",
                                   "actor": identity.actor if identity else "", "pid": os.getpid(), "host": socket.gethostname(),
                                   "os": os.name, "start": _start_token(os.getpid()), "detail": detail[:200],
                                   **({"project": ticket.binding.key} if ticket is not None else {})})
        if ticket is not None and not recovery and fresh:
            _record_scope(ticket, {"action": action, "targets": list(wanted)}, fresh)
        for target in fresh:
            held[(scope, target)] = guard
        _stack().append(guard)
        try:
            yield guard
        except BaseException:
            if journal and not guard.settled:
                with contextlib.suppress(Exception):
                    if not guard.began:                      # nothing reached the outside: the intent is withdrawn, not left pending
                        guard._write_event({"event": "final", "outcome": "NOT_ATTEMPTED", "evidence": "写入前失败，没有副作用"})
                        guard.settled = True
                    elif guard.effects:                      # failed after side effects: a read-back that proves a clean roll-back (or a full effect) closes it
                        outcome, evidence = check_effects(guard.effects)
                        if outcome in ("APPLIED", "NOT_APPLIED"):
                            guard.settle(outcome, "失败后回读：" + evidence)
            raise
        else:
            if not guard.settled and journal:
                if guard.effects:
                    guard.settle_from_effects()
                elif not guard.began:
                    guard._write_event({"event": "final", "outcome": "NOT_ATTEMPTED", "evidence": "没有发生写入"})
                    guard.settled = True
                else:
                    raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "已发出写入但没有回读结果：意图保持待核，不重放")
    finally:
        stack = _stack()
        if guard in stack:
            stack.remove(guard)
        for target in fresh:
            held.pop((scope, target), None)
        for target in reversed(holds):
            _drop_hold(root, target)
        for lock in reversed(locks):
            lock.release()


def reconcile(root: Path, target: str, action: str, *, stop: StopProof | None,
              readback: Callable[[dict[str, Any]], tuple[str, str]] | None = None) -> str:
    """Read-only check of one original unresolved action; the only way to clear it. Never sends a business write.

    ``readback(intent)`` returns ``(APPLIED|NOT_APPLIED|UNKNOWN, evidence)``; without it the journaled file expectations are compared.
    The original writer must be proven stopped: its process is gone on this host or its execution ended in the run record, or the
    caller passes a ``StopProof`` naming exactly that writer with parent and children stopped."""
    root = Path(root)
    lock = _TargetLock(_lock_path(root, target))
    if not lock.acquire(DEFAULT_WAIT_SECONDS):
        raise GuardRefused("TARGET_BUSY", f"同目标 {target} 正被写入方持有，不能对账")
    try:
        original = next((i for i in pending_intents(root, target) if i["action"] == action), None)
        if original is None:
            raise GuardRefused("EXACT_ORIGINAL_INTENT_NOT_FOUND", f"{target} 没有待核的原动作 {action}")
        if not _original_stopped(root, original, stop):
            raise GuardRefused("ORIGINAL_WRITER_NOT_PROVEN_STOPPED", "原写入方没有被证明停写（进程仍在、执行未结束，或停写证明不是同一写入方/缺子进程）")
        outcome, evidence = readback(original) if readback else check_effects(original["effects"])
        if outcome not in ("APPLIED", "NOT_APPLIED") or not str(evidence).strip():
            raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", f"原效果仍无法读实：{evidence}")
        _append(root, target, {"event": "final", "action": action, "outcome": outcome, "evidence": str(evidence)[:500], "reconciledBy": os.getpid()})
        return outcome
    finally:
        lock.release()


def _original_stopped(root: Path, original: dict[str, Any], proof: StopProof | None) -> bool:
    if proof is not None and proof.original == original.get("writer") and proof.parent_stopped is True and proof.children_stopped is True:
        return True
    if original.get("lane") and original.get("runKey"):
        run = _lane_run(root, original["lane"])
        for item in (run or {}).get("executions") or []:
            if _nightly().execution_key(item) == original["runKey"]:
                return execution_stopped(item) is True
        return False
    if original.get("host") == socket.gethostname() and original.get("os") == os.name:
        return _process_alive(int(original["pid"]), str(original.get("start") or "")) is False
    return False


def status(root: Path, targets: Iterable[str]) -> dict[str, Any]:
    """Read-only view of the journals of some targets."""
    return {t: {"pending": pending_intents(Path(root), t), "events": len(read_journal(Path(root), t))} for t in targets}


def guarded_call(name: str, *, layout_of: Callable[[dict[str, Any]], Any], targets_of: Callable[[dict[str, Any]], Iterable[str]],
                 wait: float = DEFAULT_WAIT_SECONDS):
    """Decorator for a public writer (called by the CLI or directly): its stable targets are held until it returns and its read-backs match.

    ``layout_of(arguments)`` gives the business layout (its ``root`` carries ``运行记录/写入保护``), ``targets_of(arguments)`` the targets.
    Arguments the writer itself would reject (no layout, no target, no such root) are passed through so its own error is reported."""
    def decorate(function):
        signature = inspect.signature(function)

        @functools.wraps(function)
        def wrapper(*args: Any, **kwargs: Any):
            try:
                bound = signature.bind(*args, **kwargs)
                bound.apply_defaults()
                runtime = Path(layout_of(bound.arguments).root) / "运行记录"
                targets = list(targets_of(bound.arguments))
            except Exception:  # noqa: BLE001 - not guardable here: the function reports its own bad arguments
                return function(*args, **kwargs)
            if not runtime.parent.is_dir() or not targets:
                return function(*args, **kwargs)
            with guarded(runtime, targets, action=f"{name}:{os.urandom(6).hex()}", wait=wait):
                try:                                                       # what the call resolves to may have changed while it waited: lock any addition too
                    more = [t for t in targets_of(bound.arguments) if t not in targets]
                except Exception:  # noqa: BLE001
                    more = []
                if more:                                                   # the mapping changed between the first resolution and the lock: it was decided on stale facts
                    raise GuardRefused("TARGET_DRIFT", f"锁内重新解析出调用之外的目标 {more[0]}（所选 RWID/案号映射在加锁期间变了）：未写入，重试即可")
                return function(*args, **kwargs)
        return wrapper
    return decorate


# ----------------------------------------------------------------------------------------------------------------------------
# project actions across days (T07 cross-day contract): the project's own durable action row and the shared effects meet here
# ----------------------------------------------------------------------------------------------------------------------------
#
# The project (01-04 ``t07_claim``) keeps one row per (period, action_key) in its own SQLite journal and is the judge of the *business
# action*. This module keeps no second verdict: it keeps, in the per-target journals that every writer already consults, the relation
#
#     project_intent -> project_confirmed -> project_sub* -> project_final
#
# keyed by the dateless targets (not by the business day), so a pending action of yesterday blocks every intersecting writer today -
# a new generation, a direct call, a manual writer, an alias key - and blocks no unrelated case. Everything the project asserts is
# re-read here through ``ProjectLedger`` (installed by the trusted host / project adapter, never supplied per call): a bare reference,
# a boolean ``StopProof`` or a self-built row unlocks nothing.

PROJECT_FILE_KIND = "file"
SHARED_FILE_KINDS = ("waterline",)           # whole-file physical locks that are not a logical scope of any one case (a case maps to ``case:<no>``)


@dataclass(frozen=True)
class ProjectBinding:
    """What a project action is bound to, fixed at registration; a later generation never overwrites it."""

    period: str
    action_key: str
    attempt_id: str
    lane: str
    run_key: str
    targets: tuple[str, ...]
    intent_digest: str

    @classmethod
    def make(cls, *, period: str, action_key: str, attempt_id: str, lane: str, run_key: str, targets: Iterable[str], intent_digest: str) -> "ProjectBinding":
        for name, value in (("period", period), ("action_key", action_key), ("attempt_id", attempt_id), ("lane", lane), ("run_key", run_key)):
            if not isinstance(value, str) or not value.strip():
                raise GuardRefused("PROJECT_BINDING_INVALID", f"绑定缺少 {name}")
        if len(action_key) > 256:
            raise GuardRefused("PROJECT_BINDING_INVALID", "action_key 过长")
        digest = str(intent_digest or "").lower()
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise GuardRefused("PROJECT_BINDING_INVALID", "intent_digest 必须是 sha256 十六进制")
        canon = _normalise(targets)
        return cls(period, action_key, attempt_id, lane, run_key, canon, digest)

    @property
    def key(self) -> str:
        return f"{self.period}|{self.action_key}"

    def identity(self) -> WriterIdentity:
        return WriterIdentity(lane=self.lane, run_key=self.run_key)

    def as_dict(self) -> dict[str, Any]:
        return {"period": self.period, "action_key": self.action_key, "attempt_id": self.attempt_id, "lane": self.lane, "run_key": self.run_key,
                "targets": list(self.targets), "intent_digest": self.intent_digest}


@dataclass(frozen=True)
class ProjectRow:
    """The project's own durable action row as the project's ledger reads it back."""

    period: str
    action_key: str
    attempt_id: str
    outcome: str                  # PENDING | APPLIED | NOT_APPLIED
    evidence: str
    intent_digest: str            # the row's own stored intent digest; required: an empty or different value never unlocks anything


@dataclass(frozen=True)
class StopEvidence:
    """Host-authenticated evidence that one original attempt and its child processes no longer write (the project's ``Recovery``)."""

    attempt_id: str
    parent_stopped: bool
    children_stopped: bool
    source: str


class ProjectLedger(Protocol):
    def read_row(self, period: str, action_key: str) -> ProjectRow | None:
        """Read the project's durable row now (its own authenticated transaction); ``None`` = no such row."""

    def read_stop_evidence(self, attempt_id: str) -> StopEvidence | None:
        """Authenticated evidence for that attempt, or ``None`` when there is none (then nothing is unlocked)."""


_PROJECT_LEDGER: ProjectLedger | None = None


def install_project_ledger(ledger: ProjectLedger | None) -> None:
    """Trusted host / project adapter only. Production has none until the real adapter exists: project actions are then refused."""
    global _PROJECT_LEDGER
    _PROJECT_LEDGER = ledger


def project_ledger() -> ProjectLedger | None:
    return _PROJECT_LEDGER


def _need_ledger() -> ProjectLedger:
    if _PROJECT_LEDGER is None:
        raise GuardRefused("PROJECT_LEDGER_NOT_INSTALLED", "没有安装可信的项目账读取器：共享侧不接受调用方自带的项目登记、提交或停写证据")
    return _PROJECT_LEDGER


@dataclass(frozen=True)
class PendingProjectAction:
    binding: ProjectBinding
    state: str                              # REGISTERED | ARMED
    sub_actions: tuple[dict[str, Any], ...]
    scope: tuple[str, ...]                  # every logical target the action is known to touch (binding targets + sub-action keys + files)
    writer: str
    at: str
    intent: dict[str, Any] = field(default_factory=dict, compare=False)

    def as_dict(self) -> dict[str, Any]:
        return {**self.binding.as_dict(), "state": self.state, "subActions": list(self.sub_actions), "scope": list(self.scope), "writer": self.writer, "at": self.at}


@dataclass(frozen=True)
class ProjectVerdict:
    outcome: str
    evidence_ref: str
    binding: ProjectBinding
    settled_sub_actions: tuple[str, ...] = ()


def _file_target(path: Path) -> str:
    return target_key(PROJECT_FILE_KIND, _digest(str(Path(path).resolve())))


def _kind(target: str) -> str:
    return target.split(":", 1)[0]


def _project_view(root: Path, target: str) -> dict[str, dict[str, Any]]:
    """Per project key, what this one target's journal says: {pkey: {intent, confirmed, subs, scopes, final}} for keys not yet seen final in it."""
    views: dict[str, dict[str, Any]] = {}
    for event in read_journal(root, target):
        kind = str(event.get("event") or "")
        if not kind.startswith("project_"):
            continue
        view = views.setdefault(event["pkey"], {"intent": None, "confirmed": None, "subs": [], "scopes": [], "final": None, "finals": [], "attempts": []})
        if kind == "project_intent":                           # a new registration after a withdrawn (NEVER_ARMED) one starts a fresh view
            view.update({"intent": event, "confirmed": None, "subs": [], "scopes": [], "final": None, "finals": [], "attempts": []})
        elif kind == "project_commit_attempt":                 # the verdict a recovery handed to the project's commit: what the project's row must carry afterwards
            text, declared = str(event.get("evidence")), event.get("evidenceChars")
            whole = (declared == len(text)) if declared is not None else len(text) < 500       # no declared length and as long as the old cut: possibly a prefix - not trusted
            view["attempts"].append((str(event.get("outcome")), text, bool(whole)))
        elif kind == "project_confirmed":
            view["confirmed"] = event
        elif kind == "project_sub":
            view["subs"].append(event["sub"])
            view["scopes"] += event.get("scopeTargets") or []
        elif kind == "project_scope":
            view["scopes"].append(target)
            view["intent"] = view["intent"] or event
        elif kind == "project_final":
            view["final"] = event
            view["finals"].append(event)
    return views


def _pending_keys(root: Path, target: str) -> list[str]:
    return [pk for pk, view in _project_view(root, target).items() if view["final"] is None and view["intent"] is not None]


def _main_view(root: Path, binding: ProjectBinding) -> dict[str, Any]:
    return _project_view(root, binding.targets[0]).get(binding.key) or {}


def _binding_of(event: dict[str, Any]) -> ProjectBinding:
    b = event["binding"]
    return ProjectBinding(b["period"], b["action_key"], b["attempt_id"], b["lane"], b["run_key"], tuple(b["targets"]), b["intent_digest"])


def _all_journals(root: Path, binding: ProjectBinding, view: dict[str, Any]) -> list[str]:
    seen = list(binding.targets)
    for scope in view.get("scopes") or []:
        if scope not in seen:
            seen.append(scope)
    return seen


def _pending_from(root: Path, binding_event: dict[str, Any]) -> PendingProjectAction | None:
    binding = _binding_of(binding_event)
    view = _main_view(root, binding)
    if not view or view.get("final") is not None or view.get("intent") is None:
        return None
    scope = tuple(_all_journals(root, binding, view))
    return PendingProjectAction(binding, "ARMED" if view.get("confirmed") else "REGISTERED", tuple(view["subs"]), scope,
                                str(view["intent"].get("writer") or ""), str(view["intent"].get("at") or ""), view["intent"])


def pending_project_actions(root: Path, targets: Iterable[str]) -> list[PendingProjectAction]:
    """Read-only: unresolved project actions whose logical scope intersects ``targets`` (any day, any generation, alias keys included)."""
    root = Path(root)
    found: dict[str, PendingProjectAction] = {}
    for target in sorted(set(targets)):
        for pkey in _pending_keys(root, target):
            if pkey in found:
                continue
            event = next((e for e in read_journal(root, target) if e.get("event") in ("project_intent", "project_scope") and e.get("pkey") == pkey), None)
            if event is None or "binding" not in event:
                continue
            pending = _pending_from(root, event)
            if pending is not None:
                found[pkey] = pending
    return sorted(found.values(), key=lambda p: (p.at, p.binding.key))


def _refuse_if_project_pending(root: Path, targets: Iterable[str], *, own: str | None = None, what: str = "") -> None:
    for pending in pending_project_actions(root, targets):
        if own is not None and pending.binding.key == own:
            continue
        b = pending.binding
        raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN",
                           f"{what}与项目未决动作相交：周期 {b.period} 动作 {b.action_key}（{pending.state}，代次 {b.attempt_id}，写入方 {pending.writer}）：先由授权的恢复只读回原效果并经项目账确认，不得重放")


def all_pending_project_actions(root: Path) -> list[PendingProjectAction]:
    """Read-only: every unresolved project action of this data root, found by scanning the journals (only for a write point that cannot name its case)."""
    folder = _guard_dir(Path(root))
    found: dict[str, PendingProjectAction] = {}
    if not folder.is_dir():
        return []
    for path in sorted(folder.glob("*.jsonl")):
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if b'"project_intent"' not in raw and b'"project_scope"' not in raw:
            continue
        for line in raw.split(b"\n"):
            if b'"project_' not in line:
                continue
            try:
                event = json.loads(line.decode("utf-8"))
            except (ValueError, UnicodeError):
                continue
            if event.get("event") in ("project_intent", "project_scope") and "binding" in event and event["pkey"] not in found:
                pending = _pending_from(Path(root), event)
                if pending is not None:
                    found[event["pkey"]] = pending
    return sorted(found.values(), key=lambda p: (p.at, p.binding.key))


def refuse_unmapped_write(root: Path, *, what: str) -> None:
    """A write point that cannot name the case it changes (a whole-file write) stops while **any** project action of this data root is unresolved:
    which case the pending action touches cannot be told, so nothing is assumed free."""
    pending = all_pending_project_actions(root)
    if pending:
        b = pending[0].binding
        raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", f"{what}无法映射到具体案号，而业务根有未决的项目动作（周期 {b.period} 动作 {b.action_key}，共 {len(pending)} 项）：先恢复，或改用带案号的入口")


# ---- tickets ----------------------------------------------------------------------------------------------------------------

def _tickets() -> list["ProjectTicket"]:
    if not hasattr(_LOCAL, "tickets"):
        _LOCAL.tickets = []
    return _LOCAL.tickets


def active_ticket() -> "ProjectTicket | None":
    return _tickets()[-1] if _tickets() else None


@dataclass(frozen=True)
class ProjectResult:
    outcome: str
    evidence_ref: str
    binding: ProjectBinding


class ProjectTicket:
    """Controlled ticket of one project action. It authorises nothing by itself: effects wait for ``confirm_registered`` (the shared side
    re-reads the project's own PENDING row), and the action stays pending until ``settle`` finds the project's committed row."""

    def __init__(self, root: Path, binding: ProjectBinding, identity: WriterIdentity, existing: ProjectResult | None):
        self.root, self.binding, self.identity, self.existing = Path(root), binding, identity, existing
        self.registered = existing is None
        self.armed = False
        self.settled = existing is not None
        self._journals: list[str] = list(binding.targets)

    # -- journal
    def _event(self, event: dict[str, Any], targets: Iterable[str] | None = None) -> None:
        for target in targets or self._journals:
            _append(self.root, target, {"pkey": self.binding.key, **event})

    def confirm_registered(self) -> None:
        """The project has committed its own PENDING row: read it back (never taken from the caller) and only then allow shared effects."""
        if self.existing is not None:
            raise GuardRefused("PROJECT_ACTION_ALREADY_SETTLED", "相同动作已结：返回既有结果，不再登记也不再产生效果")
        if self.armed:
            return
        row = _need_ledger().read_row(self.binding.period, self.binding.action_key)
        b = self.binding
        if row is None or row.outcome != "PENDING" or (row.period, row.action_key, row.attempt_id) != (b.period, b.action_key, b.attempt_id) \
                or not _row_digest_ok(row, b):
            raise GuardRefused("PROJECT_INTENT_NOT_REGISTERED", "项目账里没有读到本代、同动作、非空且相同的意图摘要且仍待核的原行：共享效果不得发出")
        self._event({"event": "project_confirmed", "row": {"period": row.period, "action_key": row.action_key, "attempt_id": row.attempt_id, "outcome": row.outcome}})
        self.armed = True

    def settle(self, outcome: str, evidence_ref: str) -> ProjectResult:
        """Close the shared side after the project committed its result. ``outcome`` / ``evidence_ref`` are only compared with the project's
        own committed row, which is read back here; they unlock nothing on their own."""
        if self.existing is not None:
            return self.existing
        if not self.armed:
            raise GuardRefused("PROJECT_INTENT_NOT_REGISTERED", "票据尚未确认登记，不能结")
        _settle_from_ledger(self.root, self.binding, outcome, evidence_ref, basis="PROJECT_COMMITTED")
        self.settled = True
        return ProjectResult(outcome, evidence_ref, self.binding)


def _final_everywhere(root: Path, binding: ProjectBinding, final: dict[str, Any]) -> None:
    view = _main_view(root, binding)
    for target in _all_journals(root, binding, view):
        if (_project_view(root, target).get(binding.key) or {}).get("final") is None:
            _append(root, target, {"pkey": binding.key, "event": "project_final", **final})


MAX_PROJECT_EVIDENCE_CHARS = 65536


def _whole_evidence(value: Any) -> str:
    """The project's evidence exactly as the project stores it. It is never shortened: what cannot be kept whole is refused (the action stays pending)."""
    text = str(value)
    if len(text) > MAX_PROJECT_EVIDENCE_CHARS:
        raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", f"证据超过 {MAX_PROJECT_EVIDENCE_CHARS} 字符，不能完整保存：保持待核，不截断")
    return text


def _row_digest_ok(row: ProjectRow, binding: ProjectBinding) -> bool:
    """The project row stores the very intent digest the action was registered with: non-empty and equal, every single read."""
    stored = str(getattr(row, "intent_digest", "") or "").strip().lower()
    return bool(stored) and stored == binding.intent_digest


def _settle_from_ledger(root: Path, binding: ProjectBinding, outcome: str, evidence_ref: str, *, basis: str) -> ProjectRow:
    if outcome not in ("APPLIED", "NOT_APPLIED") or not str(evidence_ref or "").strip():
        raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "没有终态结果或证据：项目动作保持待核")
    row = _need_ledger().read_row(binding.period, binding.action_key)
    if row is not None and (row.period, row.action_key, row.attempt_id) == (binding.period, binding.action_key, binding.attempt_id) and not _row_digest_ok(row, binding):
        raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "项目账原行缺意图摘要或与登记的意图摘要不同：保持待核，不解除")
    if row is None or (row.period, row.action_key, row.attempt_id) != (binding.period, binding.action_key, binding.attempt_id) \
            or row.outcome != outcome or row.outcome == "PENDING" or str(row.evidence) != str(evidence_ref):
        raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "项目账里没有读到同代原行的已提交终态与同一证据：项目动作保持待核（共享写成功不解项目未决）")
    shared = _whole_evidence(evidence_ref)
    project = _whole_evidence(row.evidence)
    _final_everywhere(root, binding, {"outcome": outcome, "evidence": shared, "evidenceChars": len(shared), "basis": basis, "committedRow": {
        "period": row.period, "action_key": row.action_key, "attempt_id": row.attempt_id, "outcome": row.outcome, "evidence": project, "evidenceChars": len(project)},
        "by": os.getpid(), "at": _now()})
    return row


def _result_of(root: Path, binding: ProjectBinding) -> ProjectResult | None:
    view = _main_view(root, binding)
    final = view.get("final")
    return ProjectResult(final["outcome"], final["evidence"], binding) if final else None


def _check_reentry_scope(root: Path, old: ProjectBinding, identity: WriterIdentity) -> None:
    """Re-entering an action the shared side already closed hands back its stored result, so the whole persisted scope (primary, secondary, nested sub-targets and
    file targets - not only the binding's own targets the caller happens to hold) is locked and re-read here with the same rules as the locator. Any target that
    cannot be proven (bad or conflicting evidence, a journal still without its final, a lock that cannot be had) keeps the action pending: nothing is confirmed,
    replayed or written."""
    wanted = tuple(old.targets)
    for _round in range(6):                                                     # the persisted scope may have grown since: lock the latest one in stable order
        with _recovery_locks(root, wanted, identity):
            view = _main_view(root, old)
            if view.get("intent") is None or _binding_of(view["intent"]) != old:
                raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "已结动作的持久登记在加锁期间变了：保持待核")
            need = _lock_scope(old, view)
            if any(t not in wanted for t in need):
                wanted = tuple(dict.fromkeys([*wanted, *need]))
                continue
            if _verified_closure(root, old, view, need):
                raise GuardRefused("PROJECT_ACTION_PENDING", "共享结案没有补齐到完整范围（有目标日志还缺终态）：先用 reconcile_project_action 补齐，再重入")
            return
    raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "已结动作的范围在重入期间持续变化：未取得完整范围锁，保持待核")


@contextlib.contextmanager
def project_action(root: Path, *, binding: ProjectBinding, identity: WriterIdentity | None = None) -> Iterator[ProjectTicket]:
    """Enter one project action. The caller already holds ``guarded(root, binding.targets, identity=...)`` (same root, thread and generation)."""
    root = Path(root)
    _need_ledger()
    identity = identity or current_identity()
    if identity is None or not identity.is_execution or (identity.lane, identity.run_key) != (binding.lane, binding.run_key):
        raise GuardRefused("WRITER_IDENTITY_MISMATCH", "项目动作的身份必须是绑定里的同代执行（lane 与 run_key）")
    scope = str(root.resolve())
    held = _held()
    missing = [t for t in binding.targets if (scope, t) not in held]
    if missing:
        raise GuardRefused("PROJECT_LOCK_NOT_HELD", f"调用方没有在同根同线程持有完整排序目标锁：缺 {missing[0]}")
    _check_identity(root, identity, binding.targets, _lanes_of(binding.targets), action=f"project-action:{binding.action_key}")
    _same_writer(identity, list({id(held[(scope, t)]): held[(scope, t)] for t in binding.targets}.values()))
    for ticket in _tickets():                                   # a nested entry is the same action only
        if ticket.binding == binding:
            yield ticket
            return
        if set(ticket.binding.targets) & set(binding.targets):
            raise GuardRefused("PROJECT_ACTION_PENDING", "同线程已有相交目标的项目动作在进行")
    # 1. dateless pending check under the lock: shared effects, other project actions, the very same action
    prior = _main_view(root, binding)
    if prior.get("intent") is not None:
        old = _binding_of(prior["intent"])
        withdrawn = (prior.get("final") or {}).get("basis") == "NEVER_ARMED"
        if not withdrawn:
            if (old.intent_digest, old.targets) != (binding.intent_digest, binding.targets):
                raise GuardRefused("PROJECT_DIGEST_MISMATCH", "同一周期同一动作标识已登记过不同的意图摘要或目标：旧绑定不被覆写（换代只换执行身份，不换动作内容）")
            if prior.get("final") is not None:
                _check_reentry_scope(root, old, identity)                           # the latest whole scope of the persisted registration, every real target, under its locks
                ticket = ProjectTicket(root, binding, identity, ProjectResult(prior["final"]["outcome"], prior["final"]["evidence"], binding))
                _tickets().append(ticket)
                try:
                    yield ticket
                finally:
                    _tickets().remove(ticket)
                return
            raise GuardRefused("PROJECT_ACTION_PENDING", "同一动作已登记且未决：先由授权的恢复只读回原效果，不得再登记或重发")
    _refuse_if_project_pending(root, binding.targets, what="项目动作")
    # 2. durable registration (fsync) on every dateless target journal before anything may happen
    ticket = ProjectTicket(root, binding, identity, None)
    outer = sorted({held[(scope, t)].action for t in binding.targets})
    event = {"event": "project_intent", "binding": binding.as_dict(), "root": str(root.resolve()), "writer": identity.label(), "pid": os.getpid(), "host": socket.gethostname(),
             "os": os.name, "start": _start_token(os.getpid()), "outerActions": outer, "at": _now()}
    ticket._event(event)
    _tickets().append(ticket)
    try:
        yield ticket
    except BaseException:
        _close_unarmed(ticket)
        raise
    else:
        _close_unarmed(ticket)
        if ticket.armed and not ticket.settled:
            raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "项目动作已发出共享效果但项目账未见同代原行的已提交终态：保持待核，票据不自动放行")
    finally:
        _tickets().remove(ticket)


def _close_unarmed(ticket: ProjectTicket) -> None:
    """A ticket that never got the project's registration confirmed cannot have emitted anything (every effect waits for it). It is withdrawn
    (``NEVER_ARMED`` / NOT_APPLIED) only when the project's own trusted read-back shows that it has NO row for this action. Any existing row - pending,
    terminal, of another generation, with a missing or different digest - is the project's to judge: the shared side writes nothing and the action
    stays pending until ``reconcile_project_action`` has read the row strictly (identity, digest, outcome, evidence). A failed read keeps it pending too."""
    if ticket.existing is not None or ticket.armed or ticket.settled:
        return
    with contextlib.suppress(Exception):
        row = _need_ledger().read_row(ticket.binding.period, ticket.binding.action_key)
        if row is not None:
            return
        _final_everywhere(ticket.root, ticket.binding, {"outcome": "NOT_APPLIED", "evidence": "never-armed: the project has no row and no registration was confirmed, no effect could be emitted",
                                                        "basis": "NEVER_ARMED", "by": os.getpid(), "at": _now()})
        ticket.settled = True


def _ticket_gate(what: str) -> "ProjectTicket | None":
    """Called by every shared effect point while a ticket is active: an unarmed or already-settled ticket allows nothing."""
    ticket = active_ticket()
    if ticket is None:
        return None
    if ticket.existing is not None:
        raise GuardRefused("PROJECT_ACTION_ALREADY_SETTLED", f"{what}：相同动作已结，返回既有结果，不再产生效果")
    if not ticket.armed:
        raise GuardRefused("PROJECT_INTENT_NOT_REGISTERED", f"{what}：项目尚未持久登记并经共享侧读回确认，效果不得发出")
    if ticket.settled:
        raise GuardRefused("PROJECT_ACTION_ALREADY_SETTLED", f"{what}：本票据已结，不再产生效果")
    return ticket


def _project_exempt(root: Path, target: str, intent: dict[str, Any]) -> bool:
    """A shared sub-action of a project action whose every effect is a whole-file replacement already read back decisively cannot be in
    flight (we hold the lock, so its writer is gone) and its file is exactly what it says: it must not block an unrelated case that shares
    the file (the waterline). Only the project's own final closes it in the record."""
    effects = intent.get("effects") or []
    if not effects or any(e.get("mode") != "replace" for e in effects):
        return False
    linked = bool(intent.get("project")) or any(
        intent["action"] in (v["intent"] or {}).get("outerActions", []) for v in _project_view(root, target).values() if v.get("final") is None and v.get("intent"))
    if not linked:
        return False
    return check_effects(effects)[0] in ("APPLIED", "NOT_APPLIED")


def _record_scope(ticket: ProjectTicket, sub: dict[str, Any], scope_targets: Iterable[str]) -> None:
    """Relate a shared sub-action (and the logical keys / files it touches) to the ticket so their pending state intersects the right writers."""
    extra = [t for t in dict.fromkeys(scope_targets) if t not in ticket._journals and _kind(t) not in SHARED_FILE_KINDS]
    ticket._event({"event": "project_sub", "sub": sub, "scopeTargets": extra}, ticket.binding.targets[:1])
    for target in extra:
        _append(ticket.root, target, {"pkey": ticket.binding.key, "event": "project_scope", "binding": ticket.binding.as_dict(), "writer": ticket.identity.label(),
                                      "at": _now()})
        ticket._journals.append(target)


def _effect_hook(guard: "Guard", path: Path) -> None:
    """Every file effect: with an armed ticket it joins the action's scope; otherwise it must not touch a file a pending project action owns."""
    if any(_kind(t) in SHARED_FILE_KINDS for t in guard.targets):      # the whole-file waterline: shared by every case, mapped to ``case:<no>`` targets instead
        return
    target = _file_target(path)
    ticket = _ticket_gate("文件效果")
    if ticket is not None:
        if target not in ticket._journals:
            _record_scope(ticket, {"action": guard.action, "file": str(path)}, [target])
        return
    _refuse_if_project_pending(guard.root, [target], what=f"文件 {Path(path).name} ")


# ---- recovery ---------------------------------------------------------------------------------------------------------------

def _stop_established(original: PendingProjectAction) -> str:
    """Why the original attempt and its children are known to have stopped writing - only from authenticated evidence, cross-checked here."""
    evidence = _need_ledger().read_stop_evidence(original.binding.attempt_id)
    if evidence is None or evidence.attempt_id != original.binding.attempt_id or evidence.parent_stopped is not True or evidence.children_stopped is not True \
            or not str(evidence.source or "").strip():
        raise GuardRefused("ORIGINAL_WRITER_NOT_PROVEN_STOPPED", "没有宿主认证的停写证据（原代进程及子进程）：保持待核")
    intent = original.intent or {}
    if intent.get("host") == socket.gethostname() and intent.get("os") == os.name and intent.get("pid"):
        if _process_alive(int(intent["pid"]), str(intent.get("start") or "")) is not False:
            raise GuardRefused("ORIGINAL_WRITER_NOT_PROVEN_STOPPED", "原写入进程在本机仍在或无法判定：停写证据与现场不符，保持待核")
    return evidence.source


@contextlib.contextmanager
def _recovery_locks(root: Path, targets: Sequence[str], identity: WriterIdentity) -> Iterator[None]:
    scope = str(root.resolve())
    if all((scope, t) in _held() for t in targets):
        yield
        return
    with guarded(root, targets, action=f"project-recovery:{os.urandom(6).hex()}", identity=identity, journal=False, recovery=True):
        yield


def reconcile_project_action(root: Path, *, original: PendingProjectAction, identity: WriterIdentity | None = None,
                             readback: Callable[[PendingProjectAction], Any] | None = None,
                             commit: Callable[[ProjectVerdict], Any] | None = None) -> ProjectVerdict | None:
    """Verify one original unresolved project action read-only; the only way to clear it. It never sends a business write.

    Authorisation: the caller's own identity must be a current-generation writer (regular lane: the trusted host); the original writer
    must be proven stopped by host-authenticated evidence (``ProjectLedger.read_stop_evidence``), cross-checked against the process the
    original intent recorded. The same target locks are held while reading. Outcomes are only ever APPLIED / NOT_APPLIED, and only from
    evidence: the project's committed row (re-read here), the project's real read-back, or - for a registration that was never confirmed -
    the absence of any confirmation. Missing evidence keeps the action pending. Repeated calls are harmless."""
    root = Path(root)
    identity = identity or current_identity()
    if identity is None or not identity.is_execution:
        raise GuardRefused("WRITER_IDENTITY_UNKNOWN", "恢复必须由授权的当前代执行身份发起")
    ledger = _need_ledger()
    binding = original.binding
    wanted = tuple(dict.fromkeys([*binding.targets, *original.scope]))
    for _round in range(6):                                                    # the query may be old: the latest whole scope is what must be locked
        with _recovery_locks(root, wanted, identity):
            _check_identity(root, identity, binding.targets, [], action=f"project-reconcile:{binding.action_key}")
            view = _main_view(root, binding)
            if view.get("intent") is None:
                raise GuardRefused("EXACT_ORIGINAL_INTENT_NOT_FOUND", f"没有登记过周期 {binding.period} 的动作 {binding.action_key}")
            if _binding_of(view["intent"]) != binding:                          # the registered binding is the only one: a self-built copy is not it
                raise GuardRefused("PROJECT_DIGEST_MISMATCH", "待核动作的登记绑定与传入不符")
            need = _lock_scope(binding, view)                                   # re-read under the locks: every main, scope and sub target of the journal today
            if any(t not in wanted for t in need):                              # the scope grew since the query: release, lock the whole stable order, validate again
                wanted = tuple(dict.fromkeys([*wanted, *need]))
                continue
            return _reconcile_locked(root, original, identity, ledger, binding, view, readback, commit)
    raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "待核范围在恢复期间持续变化：未取得完整范围锁，保持待核，不提交、不清账")


def _lock_scope(binding: ProjectBinding, view: dict[str, Any]) -> tuple[str, ...]:
    seen = list(binding.targets)
    for target in [*(view.get("scopes") or []), *(t for sub in view.get("subs") or [] for t in sub.get("targets") or [])]:
        if target not in seen:
            seen.append(target)
    return tuple(seen)


def _reconcile_locked(root: Path, original: PendingProjectAction, identity: WriterIdentity, ledger: ProjectLedger, binding: ProjectBinding,
                      view: dict[str, Any], readback: Callable[[PendingProjectAction], Any] | None,
                      commit: Callable[[ProjectVerdict], Any] | None) -> ProjectVerdict | None:
    """The body of a reconcile, run while the whole latest scope of the action is locked."""
    now = _pending_from(root, view["intent"])
    if now is None:                                                        # already closed: idempotent; a final that a crash left in some journals only is completed
        final = view.get("final")
        if final:
            _verified_closure(root, binding, view, _lock_scope(binding, view))                                # every journal of the whole scope must say the same whole thing before anything is completed
            _final_everywhere(root, binding, {k: v for k, v in final.items() if k not in ("event", "pkey", "target")})
        return ProjectVerdict(final["outcome"], final["evidence"], binding, _settle_subs(root, binding)) if final else None
    _stop_established(now)
    row = ledger.read_row(binding.period, binding.action_key)
    if row is not None and (row.period, row.action_key, row.attempt_id) != (binding.period, binding.action_key, binding.attempt_id):
        raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "项目账里同键的行属于另一代次：映射不明，保持待核")
    if row is not None and not _row_digest_ok(row, binding):                # missing / different digest: nothing below may run (no commit, no new effect, no clearing)
        raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "项目账原行缺意图摘要或与登记的意图摘要不同：保持待核，不解除")
    if row is not None and row.outcome in ("APPLIED", "NOT_APPLIED") and str(row.evidence).strip():       # the project already terminated it
        attempts = view.get("attempts") or []
        if any(not trusted for _o, _e, trusted in attempts):                                               # an attempt whose text is not whole (old cut / wrong declared length) cannot vouch for anything
            raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "恢复交给项目提交的尝试回执全文不可信（旧截断或声明长度与实际不符）：保持待核，不补造")
        if attempts and (row.outcome, str(row.evidence)) not in [(o, e) for o, e, _t in attempts]:        # a recovery handed the project another result: its evidence is not replaced
            raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "项目账已提交的结果或证据与恢复交给项目提交的不同：不替换证据，保持待核")
        if now.state == "REGISTERED" and row.outcome == "APPLIED":                                          # never confirmed => nothing could have been emitted: an APPLIED text alone is no proof
            proven = _unpack(readback(now)) if readback is not None else ("", "")
            if proven[0] != "APPLIED" or str(proven[1]) != str(row.evidence):
                raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "从未确认的登记不能凭项目行的 APPLIED 文本解除：须可信读回原效果且证据与项目行一致，保持待核")
        if now.state == "REGISTERED" and now.sub_actions:
            raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "未确认的登记却带共享子动作：映射矛盾，保持待核")
        _settle_from_ledger(root, binding, row.outcome, row.evidence, basis="PROJECT_COMMITTED")
        return ProjectVerdict(row.outcome, row.evidence, binding, _settle_subs(root, binding))
    if now.state == "REGISTERED":                                          # shared registration without confirmation: nothing could have been emitted
        verdict = ProjectVerdict("NOT_APPLIED", "never-armed: no project registration was confirmed, no effect could be emitted", binding)
        if row is not None and row.outcome != "PENDING":                   # a terminal row that the checks above could not accept (no evidence ...): never written over as "not applied"
            raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "项目账已有终态原行但缺证据，不能当作从未确认：保持待核，不倒写未执行")
        if row is not None and row.outcome == "PENDING":                   # the project did register its row: it must close its own row first
            if commit is None:
                return verdict
            _record_commit_attempt(root, binding, verdict)
            _call_commit(commit, verdict)
            row = ledger.read_row(binding.period, binding.action_key)           # the read right after the project's commit: the very row, intent, result and evidence asked for
            if row is None or (row.period, row.action_key, row.attempt_id) != (binding.period, binding.action_key, binding.attempt_id) or not _row_digest_ok(row, binding) \
                    or row.outcome != "NOT_APPLIED" or str(row.evidence) != verdict.evidence_ref:
                raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "项目账未提交同一代、同一意图摘要、同一未执行结果与证据：保持待核，不替换证据")
            _settle_from_ledger(root, binding, "NOT_APPLIED", verdict.evidence_ref, basis="NEVER_ARMED_PROJECT_COMMITTED")
        else:
            whole = _whole_evidence(verdict.evidence_ref)
            _final_everywhere(root, binding, {"outcome": "NOT_APPLIED", "evidence": whole, "evidenceChars": len(whole), "basis": "NEVER_ARMED", "by": os.getpid(), "at": _now()})
        return ProjectVerdict("NOT_APPLIED", verdict.evidence_ref, binding, _settle_subs(root, binding))
    if readback is None:
        raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "没有可信读回：项目动作保持待核")
    outcome, evidence = _unpack(readback(now))
    if outcome not in ("APPLIED", "NOT_APPLIED") or not str(evidence or "").strip():
        raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "原效果仍无法读实或缺证据：保持待核")
    verdict = ProjectVerdict(outcome, str(evidence), binding)
    if commit is None:                                                    # verify-only: nothing is cleared until the project commits and the row reads back
        return verdict
    _record_commit_attempt(root, binding, verdict)
    _call_commit(commit, verdict)
    _settle_from_ledger(root, binding, outcome, str(evidence), basis="READBACK_THEN_COMMIT")
    return ProjectVerdict(outcome, str(evidence), binding, _settle_subs(root, binding))


@dataclass(frozen=True)
class SettledProjectAction:
    """What the shared journals durably say about one project action whose shared side is already closed (read-only; see ``locate_settled_project_action``)."""

    binding: ProjectBinding
    outcome: str                              # APPLIED | NOT_APPLIED
    evidence_ref: str
    basis: str                                # PROJECT_COMMITTED | READBACK_THEN_COMMIT | NEVER_ARMED | NEVER_ARMED_PROJECT_COMMITTED
    armed: bool                               # the shared side had confirmed the project's registration before any effect
    sub_actions: tuple[dict[str, Any], ...]
    scope: tuple[str, ...]
    writer: str                               # the original writer of the registration
    registered_at: str
    settled_at: str
    committed_row: dict[str, Any] | None      # the project row the shared side read when it settled; ``None`` = the project had no row (never armed)
    unclosed: tuple[str, ...]                 # scope targets whose journal still lacks the final (a crashed settle): a reconcile completes them idempotently

    def project_row(self) -> ProjectRow | None:
        """The row the project's own ``t07_actions`` must carry for this action (what to restore in the project's own transaction), or ``None``."""
        if self.committed_row is None:
            return None
        row = self.committed_row
        return ProjectRow(row["period"], row["action_key"], row["attempt_id"], row["outcome"], row["evidence"], self.binding.intent_digest)


def locate_settled_project_action(root: Path, *, binding: ProjectBinding, identity: WriterIdentity | None = None) -> SettledProjectAction:
    """Read-only, locked locator for a project action that the shared side already closed while the project has not (or no longer) confirmed it.

    ``binding`` is the project's own persisted binding (all seven fields) and must equal the one registered in the journal; nothing is taken from a
    cache or from a hand-made pending object, and no business effect is run. Authority is the reconcile one (a current-generation writer of the lane,
    trusted host / manual authorisation as for any write). The latest whole scope is locked in stable order and the journals are re-read under the locks.
    Refused, with the action kept as it is: not registered here (``EXACT_ORIGINAL_INTENT_NOT_FOUND``), another binding for the key
    (``PROJECT_DIGEST_MISMATCH``), registered under another data root (``PROJECT_ROOT_MISMATCH``), not yet closed (``PROJECT_ACTION_PENDING`` - use
    ``reconcile_project_action``), journals that disagree or a missing / invalid result or evidence (``ORIGINAL_EFFECT_UNKNOWN``)."""
    root = Path(root)
    identity = identity or current_identity()
    if identity is None or not identity.is_execution:
        raise GuardRefused("WRITER_IDENTITY_UNKNOWN", "定位已结项目动作必须由授权的当前代执行身份发起")
    wanted = tuple(binding.targets)
    for _round in range(6):
        with _recovery_locks(root, wanted, identity):
            _check_identity(root, identity, binding.targets, [], action=f"project-locate:{binding.action_key}")
            view = _main_view(root, binding)
            if view.get("intent") is None:
                raise GuardRefused("EXACT_ORIGINAL_INTENT_NOT_FOUND", f"没有登记过周期 {binding.period} 的动作 {binding.action_key}")
            if _binding_of(view["intent"]) != binding:
                raise GuardRefused("PROJECT_DIGEST_MISMATCH", "传入的项目持久绑定与共享侧登记的原绑定不同（期别、动作、代次、通道、运行键、目标或意图摘要）")
            if view["intent"].get("root") != str(root.resolve()):
                raise GuardRefused("PROJECT_ROOT_MISMATCH", "该动作登记在另一个业务数据根（或旧记录没有根标记）：不在这里定位")
            need = _lock_scope(binding, view)
            if any(t not in wanted for t in need):
                wanted = tuple(dict.fromkeys([*wanted, *need]))
                continue
            return _locate_locked(root, binding, view, need)
    raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", "待核范围在定位期间持续变化：未取得完整范围锁，保持原状")


def _require_whole(record: dict[str, Any], key: str, what: str) -> None:
    """A stored evidence text is trusted only when it is whole: a record that states its length must match it, and an old record (no length) that is as long as
    the former 500-character cut may be a truncated copy of a longer original - its original value was never verified, so it stays pending (nothing is invented)."""
    text = str(record.get(key) or "")
    declared = record.get(key + "Chars")
    if declared is None:
        if len(text) >= 500:
            raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", f"{what}的证据是旧版记载且长度达到旧截断上限（500 字符），原值未核实：保持待核，不补造")
    elif declared != len(text):
        raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", f"{what}的证据长度与记载不符（可能被截断）：保持待核")


def _closed_record(binding: ProjectBinding, final: dict[str, Any], *, where: str, view: dict[str, Any] | None = None) -> tuple[Any, ...]:
    """The one validation every closed record goes through, whichever journal (primary, secondary or sub-scope target) it sits in: result, whole evidence with a true
    length, and - unless the action was withdrawn before it was ever armed - the committed project row (binding, outcome, whole evidence, same text). Returns the
    exact tuple all journals must agree on. ``view`` (the primary one only) also lets the withdrawn case refuse a row, confirmation or sub-action."""
    outcome, evidence, basis = str(final.get("outcome")), str(final.get("evidence") or ""), str(final.get("basis") or "")
    if outcome not in ("APPLIED", "NOT_APPLIED") or not evidence.strip():
        raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", f"{where}的共享终态缺少有效的结果或证据：保持待核")
    _require_whole(final, "evidence", f"{where}的共享终态")
    row = final.get("committedRow")
    if basis == "NEVER_ARMED":
        if row is not None or (view is not None and (view.get("confirmed") or view.get("subs"))):
            raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", f"{where}：从未确认的撤销却带有项目行、确认或子动作：冲突，保持待核")
    else:
        if not isinstance(row, dict) or (row.get("period"), row.get("action_key"), row.get("attempt_id")) != (binding.period, binding.action_key, binding.attempt_id) \
                or row.get("outcome") != outcome or not str(row.get("evidence") or "").strip():
            raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", f"{where}的共享终态没有与原绑定、结果一致的项目已提交行快照：保持待核")
        _require_whole(row, "evidence", f"{where}的项目已提交行快照")
        if str(row["evidence"]) != evidence:
            raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", f"{where}的共享终态证据与项目已提交行快照证据不同：保持待核")
    # lengths were checked against the text just above, so equal texts mean equal lengths; an old record without a length stays comparable with a new one
    return (outcome, evidence, basis, tuple(str(row.get(k)) for k in ("period", "action_key", "attempt_id", "outcome", "evidence")) if isinstance(row, dict) else None)


def _verified_closure(root: Path, binding: ProjectBinding, view: dict[str, Any], need: tuple[str, ...]) -> tuple[str, ...]:
    """Under the complete scope locks: check the closed record of every target journal with the same rules and require them to be identical. Returns the
    targets whose journal has no final yet (a crashed settle; a reconcile completes them). Nothing is written and no historical final is ever rewritten."""
    signatures: dict[str, tuple[Any, ...]] = {}
    unclosed: list[str] = []
    for target in dict.fromkeys([binding.targets[0], *need]):
        other = view if target == binding.targets[0] else _project_view(root, target).get(binding.key)
        if other and other.get("intent") is not None and _binding_of(other["intent"]) != binding:
            raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", f"目标 {target} 的日志里同键登记了另一份绑定：多解或冲突，保持待核")
        if not other or other.get("final") is None:
            if target == binding.targets[0]:
                raise GuardRefused("PROJECT_ACTION_PENDING", "共享侧尚未结：这是待核动作，请用 reconcile_project_action（授权、停写证据、可信读回与项目自己的提交）")
            unclosed.append(target)
            continue
        if len({json.dumps(f, sort_keys=True, ensure_ascii=False) for f in other.get("finals") or []}) > 1:
            raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", f"目标 {target} 的日志里有多份不同的终态：冲突，保持待核")
        signatures[target] = _closed_record(binding, other["final"], where=f"目标 {target}", view=view if target == binding.targets[0] else None)
    first = next(iter(signatures.values()))
    for target, sig in signatures.items():
        if sig != first:
            raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", f"目标 {target} 的终态与主日志不同（结果、全文、长度、依据或项目行快照）：冲突，保持待核")
    return tuple(unclosed)


def _locate_locked(root: Path, binding: ProjectBinding, view: dict[str, Any], need: tuple[str, ...]) -> SettledProjectAction:
    unclosed = _verified_closure(root, binding, view, need)
    final = view["final"]
    outcome, evidence, basis = str(final.get("outcome")), str(final.get("evidence") or ""), str(final.get("basis") or "")
    row = final.get("committedRow")
    intent = view["intent"]
    return SettledProjectAction(binding, outcome, evidence, basis, bool(view.get("confirmed")), tuple(view.get("subs") or ()), need,
                                str(intent.get("writer") or ""), str(intent.get("at") or ""), str(final.get("at") or ""),
                                dict(row) if isinstance(row, dict) else None, unclosed)


def _record_commit_attempt(root: Path, binding: ProjectBinding, verdict: ProjectVerdict) -> None:
    """Durably note which result and evidence the project is asked to commit, so a later recovery never accepts other persisted evidence for it."""
    _append(root, binding.targets[0], {"pkey": binding.key, "event": "project_commit_attempt", "outcome": verdict.outcome, "evidence": _whole_evidence(verdict.evidence_ref),
                                      "evidenceChars": len(verdict.evidence_ref), "by": os.getpid(), "at": _now()})


def _call_commit(commit: Callable[[ProjectVerdict], Any], verdict: ProjectVerdict) -> None:
    commit(verdict)


def _unpack(value: Any) -> tuple[str, str]:
    if isinstance(value, tuple) and len(value) == 2:
        return str(value[0]), str(value[1])
    return str(getattr(value, "outcome", "UNKNOWN")), str(getattr(value, "evidence_ref", getattr(value, "evidence", "")))


def _settle_subs(root: Path, binding: ProjectBinding) -> tuple[str, ...]:
    """Idempotently complete shared sub-actions whose project action is final: read the files back, only APPLIED / NOT_APPLIED close them."""
    settled: list[str] = []
    view = _main_view(root, binding)
    outer_actions = (view.get("intent") or {}).get("outerActions", [])
    subs = [*(view.get("subs") or []), *({"action": a, "targets": list(binding.targets)} for a in outer_actions)]
    for sub in subs:
        action = sub.get("action")
        for target in sub.get("targets") or []:
            for intent in pending_intents(root, target):
                if intent["action"] != action or (intent.get("project") != binding.key and action not in outer_actions):
                    continue
                outcome, evidence = check_effects(intent["effects"])
                if outcome == "UNKNOWN" and not intent["effects"] and not intent.get("started"):
                    outcome, evidence = "NOT_ATTEMPTED", "没有任何预期记录且从未发出外部写入：原动作在落盘前中断"
                if outcome in ("APPLIED", "NOT_APPLIED", "NOT_ATTEMPTED"):
                    _append(root, target, {"event": "final", "action": action, "outcome": outcome, "evidence": "项目动作终结后补齐：" + evidence[:400], "reconciledBy": os.getpid()})
                    settled.append(f"{target}#{action}")
    return tuple(settled)

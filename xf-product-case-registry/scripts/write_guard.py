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
import re
import socket
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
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


HOST_SOURCES = ("scheduled", "manual")


@dataclass(frozen=True)
class HostRecord:
    """r9: what the trusted host hands back for every credential it vouches for - the record the independent verifier reads back.
    ``record_id`` is the host's own number of the authorisation or execution record, ``source`` is ``scheduled`` (a schedule-started run) or
    ``manual`` (a person's authorisation), ``message_id`` the message that carried it and ``generation`` the generation it was issued for.
    A verifier that answers anything else (nothing, a bare ``True``, an incomplete record) is refused ``HOST_RECORD_INCOMPLETE``."""

    record_id: str
    source: str
    message_id: str
    generation: str

    def problems(self) -> list[str]:
        out = [f"缺 {name}" for name, value in (("record_id", self.record_id), ("message_id", self.message_id), ("generation", self.generation))
               if not isinstance(value, str) or not value.strip()]
        if self.source not in HOST_SOURCES:
            out.append(f"source 须是 {'/'.join(HOST_SOURCES)}")
        return out

    def as_dict(self) -> dict[str, str]:
        return {"recordId": self.record_id, "source": self.source, "messageId": self.message_id, "generation": self.generation}


class HostAuthority(Protocol):
    def verify(self, identity: WriterIdentity, targets: Sequence[str]) -> "HostRecord":
        """Raise ``GuardRefused`` unless the trusted host proves this writer is the only live native T07 execution and holds the
        cross-entry exclusion for ``targets`` until the guarded block ends. Return the host's ``HostRecord`` (source ``scheduled``)."""

    def verify_authorization(self, *, root: Path, lane: str, grant_id: str | None, action: str, targets: Sequence[str]) -> "HostRecord":
        """r9: a person's authorisation is only ever the host's record. Raise ``GuardRefused`` unless ``grant_id`` is a record the host issued
        (never one typed at a terminal) that is valid right now for this data root, lane, action and every target; return its ``HostRecord``
        (source ``manual``). May be provided by ``install_manual_authority`` instead of this method."""


_HOST_AUTHORITY: HostAuthority | None = None
RETIRED_ACTIONS = {"feishu-run": "feishu-sync-run（创建/更新）/ feishu-scope-retire-run（删除）"}     # r5: one name used to cover sync and delete
_IDENTITY: contextvars.ContextVar[WriterIdentity | None] = contextvars.ContextVar("write_guard_identity", default=None)
_LOCAL = threading.local()


def _records() -> list[dict[str, str]]:
    records = getattr(_LOCAL, "records", None)
    if records is None:
        records = _LOCAL.records = []
    return records


def _accept_record(result: Any, source: str, what: str) -> HostRecord:
    """r9: a verifier that returns no complete record vouched for nothing the independent verifier could read back: refused."""
    if isinstance(result, dict):
        result = HostRecord(str(result.get("recordId", "")), str(result.get("source", "")), str(result.get("messageId", "")), str(result.get("generation", "")))
    problems = ["宿主没有返回 HostRecord"] if not isinstance(result, HostRecord) else result.problems()
    if not problems and result.source != source:
        problems = [f"source 是 {result.source}，此处须是 {source}"]
    if problems:
        raise GuardRefused("HOST_RECORD_INCOMPLETE", f"{what}：宿主出具的记录不完整（{'；'.join(problems)}），没有授权记录号/来源/消息号/代次就不放行，未写入")
    _records().append(result.as_dict())
    return result


def last_host_record(source: str) -> dict[str, str] | None:
    """The most recent host record of ``source`` accepted on this thread (what ``nightly begin`` stores beside the run it opened)."""
    return next((dict(r) for r in reversed(_records()) if r.get("source") == source), None)


def _host_verify(identity: WriterIdentity, targets: Sequence[str], why: str) -> HostRecord:
    authority = _HOST_AUTHORITY
    if authority is None:
        raise GuardRefused("NO_HOST_AUTHORITY", f"{why}：没有安装 HostAuthority，T07 写入一律拒绝（接口缺省不放行）")
    return _accept_record(authority.verify(identity, list(targets)), "scheduled", why)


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


MAINTENANCE_LANE = "maintenance"      # r8: the one fixed manual-authorisation lane of a person's own maintenance writes (archive, amendment, intake ...)
_AUTHORIZATION: contextvars.ContextVar[str | None] = contextvars.ContextVar("write_guard_maintenance_authorization", default=None)
_ROUND: contextvars.ContextVar[str | None] = contextvars.ContextVar("write_guard_maintenance_round", default=None)      # r8: one ``authorized`` block = one round


@contextlib.contextmanager
def authorized(grant_id: str | None) -> Iterator[None]:
    """r8: every guarded write inside this block that is not made by a bound execution presents the maintenance authorisation ``grant_id``
    (``write-guard authorize-manual --lane maintenance``). The grant is only *presented* here: it is re-read and re-checked at the guard's entry,
    again under the lock and at every landing, so a grant that expires, is revoked or does not cover the action / target stops the write.

    r8 (架构裁决): a maintenance grant is good for **one round on one business day**: the first landing under it records the round (this block, i.e. one
    command invocation) in ``<id>.round``; a different block presenting the same grant is refused ``MANUAL_AUTHORIZATION_CONSUMED``, and a grant of an
    earlier business day ``MANUAL_AUTHORIZATION_EXPIRED``."""
    grant = str(grant_id).strip() if grant_id else None
    nested = grant is not None and _AUTHORIZATION.get() == grant and _ROUND.get() is not None       # the same grant inside its own block is the same round
    token = _AUTHORIZATION.set(grant)
    round_token = _ROUND.set(_ROUND.get() if nested else (os.urandom(8).hex() if grant else None))
    try:
        yield
    finally:
        _ROUND.reset(round_token)
        _AUTHORIZATION.reset(token)


def current_authorization() -> str | None:
    return _AUTHORIZATION.get()


_BOOTSTRAP: contextvars.ContextVar[str | None] = contextvars.ContextVar("write_guard_bootstrap_root", default=None)


@contextlib.contextmanager
def bootstrapping(runtime: Path) -> Iterator[None]:
    """r8: the first configuration of a business root that holds no production state yet (no ``运行记录``) lays down its folders and an empty waterline;
    inside this block the guards of exactly this runtime root need no authorisation - there is nothing to protect until the root has state."""
    token = _BOOTSTRAP.set(str(Path(runtime).resolve()))
    try:
        yield
    finally:
        _BOOTSTRAP.reset(token)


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


WIN_MS = "win-ms:"            # r10: the Windows start-time token ``win-ms:<creation time, ms since the Unix epoch>`` (same text the 01-04 host adapter wrote)
START_TOLERANCE_MS = 2                  # a creation time read twice may differ by the rounding of the float seconds some readers (psutil) report
START_MS_MIN = 946_684_800_000          # 2000-01-01: no process of this host was created before; a recorded value outside the range is a damaged record
START_MS_MAX = 253_402_300_799_999      # 9999-12-31
_FILETIME_TO_UNIX_100NS = 116444736000000000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _windows_start_ms(kernel32: Any, ctypes_module: Any, handle: Any) -> int | None:
    """The creation time of an opened process in ms since the Unix epoch, or ``None`` when the OS would not say (denied, any failure)."""
    created, exited, kernel, user = (ctypes_module.c_ulonglong() for _ in range(4))
    if not kernel32.GetProcessTimes(handle, ctypes_module.byref(created), ctypes_module.byref(exited), ctypes_module.byref(kernel), ctypes_module.byref(user)):
        return None
    return int(round((int(created.value) - _FILETIME_TO_UNIX_100NS) / 10000))


def _windows_start_token(kernel32: Any, ctypes_module: Any, pid: int) -> str:
    """``win-ms:<ms>`` for a running process of this host, ``""`` when it cannot be read (no process, denied, any failure): a record without a token is judged
    as before - a running pid is alive."""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return ""
    try:
        started = _windows_start_ms(kernel32, ctypes_module, handle)
        return f"{WIN_MS}{started}" if started is not None else ""
    finally:
        kernel32.CloseHandle(handle)


def _recorded_start_ms(token: str) -> int | None:
    """The creation time a ``win-ms:`` token records; ``None`` for no token, another kind of token, or a damaged one (all judged as "no token").
    r10 fix: only plain ASCII digits within a plausible range (2000-01-01 .. 9999-12-31) are a creation time. ``int()`` alone also takes full-width
    digits, signs, blanks, underscores and any length - a damaged record must never read as "another process" and so as a proven stop."""
    if not isinstance(token, str) or not token.startswith(WIN_MS):
        return None
    digits = token[len(WIN_MS):]
    if not re.fullmatch(r"[0-9]{12,15}", digits):
        return None
    value = int(digits)
    return value if START_MS_MIN <= value <= START_MS_MAX else None


def _start_token(pid: int) -> str:
    try:
        if on_windows():
            import ctypes

            return _windows_start_token(ctypes.windll.kernel32, ctypes, int(pid))
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError, ValueError, AttributeError):
        return ""


ERROR_INVALID_PARAMETER = 87            # what OpenProcess reports for a pid that no process has: the only "does not exist" the OS gives
STILL_ACTIVE = 259


def _windows_process_state(kernel32: Any, last_error: Any, ctypes_module: Any, pid: int, token: str = "") -> bool | None:
    """``True`` (running), ``False`` (the OS says there is no such process, it has exited, or - r10 - the pid now belongs to a process created at another
    time than the recorded ``win-ms:`` token), ``None`` (the query itself failed - access denied, any other error). Only "no such process"
    (``ERROR_INVALID_PARAMETER``), a read exit code other than ``STILL_ACTIVE`` and a *readable* creation time that differs from the recorded one mean
    stopped; a denied or failed query never does (r7), and a record without a creation time (an older record, another kind of token) or a creation time
    that cannot be read keeps the refusing answer: a running pid is alive. ``kernel32`` / ``last_error`` are injectable so the failures can be tested."""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return False if last_error() == ERROR_INVALID_PARAMETER else None
    try:
        code = ctypes_module.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes_module.byref(code)):
            return None
        if code.value != STILL_ACTIVE:
            return False
        recorded = _recorded_start_ms(token)
        if recorded is None:
            return True
        current = _windows_start_ms(kernel32, ctypes_module, handle)
        if current is None:
            return True                                      # running, but its creation time cannot be read: not proven to be another process
        return abs(current - recorded) <= START_TOLERANCE_MS
    finally:
        kernel32.CloseHandle(handle)


def on_windows() -> bool:
    """Is the process-state question answered by the Win32 API (Windows python has no ``/proc``)? One seam, so the API's failures can be stood in for."""
    return os.name == "nt"


def _process_alive(pid: int, token: str) -> bool | None:
    """True/False for a process of this host; None when this interpreter cannot tell, or the query failed or was denied (r7: a failed query
    is never "the process is gone")."""
    pid = int(pid)
    if pid <= 0:
        return None
    if on_windows():
        import ctypes

        return _windows_process_state(ctypes.windll.kernel32, ctypes.GetLastError, ctypes, pid, token)      # GetLastError right after the failed call, same thread
    if not Path("/proc").is_dir():
        return None
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return False
    except OSError:                       # PermissionError and anything else: the process table could not be read
        return None
    try:
        current = stat.rsplit(")", 1)[1].split()[19]
    except IndexError:
        return None
    if not token or token.startswith(WIN_MS):                      # no token, or a Windows token that a POSIX reader cannot compare: judged as "no token"
        return True
    return current == token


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
            if not isinstance(other, dict):                         # r7: a hold that parses but is not an owner record is unknown, not "a dead holder's"
                raise GuardRefused("TARGET_BUSY", f"目标 {target} 的跨端持有标记不是持有者记录（读不清持有者），拒绝") from None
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
    try:
        owner = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise GuardRefused("TARGET_BUSY", f"{target} 的持有标记读不清，无法核对持有者是否已停写，保持原状") from error
    if not isinstance(owner, dict):
        raise GuardRefused("TARGET_BUSY", f"{target} 的持有标记不是持有者记录，无法核对持有者是否已停写，保持原状")
    label = f"{owner.get('os')}/{owner.get('host')}#{owner.get('pid')}"
    if stop is None or stop.original != label or stop.parent_stopped is not True or stop.children_stopped is not True:
        raise GuardRefused("ORIGINAL_WRITER_NOT_PROVEN_STOPPED", f"持有者 {label} 没有被证明停写（停写证明须点名它，且父子进程都已停）")
    path.unlink()
    return owner


def read_journal(root: Path, target: str) -> list[dict[str, Any]]:
    """All durable events of one target. A torn last line is an append that never became durable and is ignored; any other damage refuses."""
    path = _journal_path(root, target)
    try:
        if not path.is_file():
            return []
        lines = path.read_bytes().split(b"\n")
    except OSError as error:                           # r7: a journal that exists but cannot be read says nothing about the original effect
        raise GuardRefused("JOURNAL_UNREADABLE", f"{path.name} 读不出（{error.__class__.__name__}），不能判断原动作效果，须人工对账") from error
    events: list[dict[str, Any]] = []
    for index, raw in enumerate(lines):
        if not raw.strip():
            continue
        try:
            event = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeError) as error:
            if index == len(lines) - 1:
                continue
            raise GuardRefused("JOURNAL_UNREADABLE", f"{path.name} 第 {index + 1} 行损坏，不能判断原动作效果，须人工对账") from error
        if not isinstance(event, dict):
            raise GuardRefused("JOURNAL_UNREADABLE", f"{path.name} 第 {index + 1} 行不是事件记录，不能判断原动作效果，须人工对账")
        events.append(event)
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
            if not isinstance(event.get("action"), str) or not event["action"]:
                raise GuardRefused("JOURNAL_UNREADABLE", f"目标 {target} 的日志里有缺 action 的意图记录，不能判断原动作效果，须人工对账")
            open_[event["action"]] = {**event, "effects": []}
        elif event.get("event") == "expect" and event.get("action") in open_:
            if "effect" not in event:
                raise GuardRefused("JOURNAL_UNREADABLE", f"目标 {target} 的日志里有缺 effect 的预期记录，不能判断原动作效果，须人工对账")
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


def note_moved(source: Path, destination: Path) -> None:
    """r8: a directory (or file) is being moved as part of the action: every guard of this thread learns it, so what an *earlier* step of the same
    action wrote under ``source`` is read back at ``destination`` (an archive moves the work folder that holds the verification file the same
    action just wrote; reading it back at the old place would always say "absent")."""
    stack = list(_stack())
    for guard in stack:
        guard.expect_moved(Path(source), Path(destination), owner=guard is stack[-1])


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


def authorise_write(target: str, *, root: Path | None, what: str = "", kinds: Iterable[str] | None = None) -> "Guard":
    """The check made at the moment a real external write is about to be sent (cloud transport): the **same data root**, the **same canonical
    target** and the **current** writer identity and generation - not merely 'some lock is held somewhere'.

    ``root`` is the runtime root of the data root the caller says the write belongs to (``None`` = the caller declared none: refused).
    A lock of another data root or another target never authorises it; a writer whose lane moved on since the lock was taken is refused
    here even though it still holds the lock.

    ``kinds`` (r5) names the action families the write may run under (the part of the guard's action before the first ``:``): a delete is only
    authorised under the delete action and a create/update only under the sync action, so one grant cannot cover both."""
    if root is None:
        raise GuardRefused("TRANSPORT_ROOT_UNBOUND", f"{what or '该写入'}没有声明所属业务根：不允许绕过受管入口直接写")
    scope = str(Path(root).resolve())
    guard = _held().get((scope, target))
    if guard is None:
        raise GuardRefused("GUARD_NOT_HELD", f"{what or '该写入'}没有在业务根 {scope} 持有目标 {target} 的同目标锁：其他根、其他表或其他键的锁不授权它")
    if guard.recovery:
        raise GuardRefused("RECOVERY_READ_ONLY", "项目恢复只读回原效果，不产生任何业务写入")
    identity = current_identity() or guard.identity
    if identity is None or not identity.is_execution:
        # r5: an external (cloud) write is never anonymous. The cloud targets carry no lane, so the lane-based refusal below cannot see a live
        # scheduled execution next to them: the writer must name its execution (``--run-key`` + lane / manual run), which is then
        # generation- and authority-checked at every landing.
        raise GuardRefused("WRITER_IDENTITY_UNKNOWN", f"{what or '该外部写入'}没有出示执行身份（--run-key 与所属通道）：匿名写入拒绝，不论该通道有无未结束的执行")
    if kinds is not None:
        family = guard.action.split(":", 1)[0]
        if family not in kinds:
            raise GuardRefused("ACTION_KIND_MISMATCH", f"{what or '该外部写入'}属于动作 {family}，不在该写入允许的动作 {sorted(kinds)} 内：同步与删除是不同授权动作，不互相覆盖")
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


def _state_unknown(why: str) -> "GuardRefused":
    return GuardRefused("EXECUTION_STATE_UNKNOWN", f"业务根内在途执行的记录无法确认（{why}）：不能由“读不出/不完整/读到一半被改”推出“没有”，写入按未知拒绝；先修复/核对运行记录")


def _lane_run(root: Path, lane: str) -> dict[str, Any] | None:
    """The lane's run record (``None`` only for a lane that has no ``run.json``). One that is unreadable, not a well-formed record, or changed
    while it was read is *unknown* and refuses (``EXECUTION_STATE_UNKNOWN``) - never "no execution" (r7)."""
    nightly = _nightly()
    try:
        return nightly.load_run(root, lane)
    except nightly.RunRecordUnknown as error:
        raise _state_unknown(str(error)) from error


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
        for item in live_executions(_lane_run(root, candidate), ended=True):
            if nightly.execution_key(item) == run_key:
                return WriterIdentity(lane=candidate, run_key=run_key)
    return None


def is_regular_lane(lane: str) -> bool:
    return bool(lane) and "@" not in lane


def lane_target(lane: str) -> str:
    return target_key("nightly-lane", lane)


def live_executions(run: dict[str, Any] | None, *, ended: bool = False) -> list[dict[str, Any]]:
    """The unfinished executions of a run record (all of them with ``ended``). A run without an ``executions`` field has none bound yet; a field
    that is present but is not a list of execution records is *unknown*, not "none" (r7)."""
    if run is None:
        return []
    executions = run.get("executions") if isinstance(run, dict) else 0
    if isinstance(run, dict) and "executions" not in run:
        return []
    if not isinstance(executions, list) or any(_nightly().execution_problems(item) for item in executions):
        raise _state_unknown("运行记录的执行条目缺失、残缺或不是列表")
    return [item for item in (run or {}).get("executions") or [] if ended or not item.get("endedAt")]


def execution_stopped(item: dict[str, Any]) -> bool | None:
    """Is a bound execution proven not to write any more? ended in the record, or its runner process is gone on this host."""
    if item.get("endedAt"):
        return True
    nightly = _nightly()
    alive = nightly._pid_alive(int(item.get("runnerPid") or 0), str(item.get("runner") or "claude-exec")) if item.get("runnerPid") else None
    start = str(item.get("runnerStart") or "")
    if start and item.get("runnerPid") and alive is not False and _process_alive(int(item["runnerPid"]), start) is False:
        return True               # r10: the pid is recorded with its creation time and the OS shows no process, or another one, there now
    return None if alive is None else (not alive)


def process_exists(pid: int, token: str = "") -> bool | None:
    """Does this process still exist on this host? ``False`` is the only proof the OS gives where the command line cannot be read (Windows python).
    r10: with the ``win-ms:`` creation time recorded for the pid, a pid now held by a process created at another time is gone too."""
    return _process_alive(int(pid), token)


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


SOURCE_TARGET_KINDS = frozenset({"case", "source-case", "source-batch", "waterline"})      # source / intake / history writes: their targets name no lane


def _file_signature(path: Path) -> tuple[int, int, int, int]:
    stat = path.stat()
    return (stat.st_size, stat.st_mtime_ns, stat.st_ino, stat.st_ctime_ns)


def _lane_dirs(root: Path) -> list[Path]:
    nightly = _nightly()
    directory = Path(root) / nightly.RUNS_DIR
    if not directory.exists():
        return []
    lanes = [p for p in directory.iterdir() if p.is_dir() and p.name != nightly.MANUAL_DIR]
    manual = directory / nightly.MANUAL_DIR
    if manual.exists():
        lanes += [p for p in manual.iterdir() if p.is_dir()]
    return sorted(lanes)


def _root_live(root: Path) -> list[tuple[str, str]]:
    """Every unfinished bound execution of any lane of this data root as ``(lane, run key)``, read **fresh from this call's own bytes**.

    r8: no cache stands behind a decision that permits a write. A cache keyed by file identity (size, mtime, inode, ctime) can answer "nothing in
    flight" for a record whose identity happens to equal the cached one while an execution is live; so every scan reads and parses every lane's
    ``run.json`` again, and the answer is only as old as this scan.

    Fail closed (r6, r7): "no execution" is only concluded from records that were really read **and are well-formed**. A run directory that
    cannot be listed, a lane without a readable ``run.json``, a record that is not valid JSON, or that is not a complete run record of its lane
    (empty object, ``executions`` that is not a list, a date that is not the lane's, an incomplete execution entry) - all are *unknown* and
    refuse (``EXECUTION_STATE_UNKNOWN``). The scan must also be *stable*: after the last record was read the lanes are listed again and every
    record's file identity and content digest compared with what was read - a record that changed or appeared meanwhile makes the scan unknown,
    so the answer is never "none" for a version that is no longer there. A root that has no run directory at all has no executions."""
    nightly = _nightly()
    try:
        lanes = _lane_dirs(root)
    except OSError as error:
        raise _state_unknown(f"运行目录无法列举：{error.__class__.__name__}") from error
    found: list[tuple[str, str]] = []
    seen: dict[str, tuple[int, int, int, int]] = {}
    digests: dict[str, str] = {}                            # the content digest of every record read in this scan
    for lane_dir in lanes:
        path = lane_dir / "run.json"
        try:
            run, read_signature, digest = nightly.read_run_record(root, lane_dir.name)
            if run is None:
                raise ValueError("通道目录里没有 run.json")
            keys = [nightly.execution_key(item) for item in live_executions(run)]
        except (OSError, ValueError, KeyError, TypeError, AttributeError, nightly.NightlyError) as error:      # JSONDecodeError is a ValueError
            raise _state_unknown(f"通道 {lane_dir.name} 的 run.json 读不出或不是完整合法的运行记录：{error}") from error
        seen[str(path)] = read_signature
        digests[str(path)] = digest
        found += [(lane_dir.name, key) for key in keys]
    try:
        stable = [str(p / "run.json") for p in _lane_dirs(root)] == list(seen) and all(_file_signature(Path(name)) == signature for name, signature in seen.items())
        stable = stable and all(hashlib.sha256(Path(name).read_bytes()).hexdigest() == digest for name, digest in digests.items())
    except OSError as error:
        raise _state_unknown(f"复核运行记录时出错：{error.__class__.__name__}") from error
    if not stable:
        raise _state_unknown("运行记录在扫描期间被改写或有通道增减（前后读取不一致）")
    return found


def verify_trusted_closer(root: Path, lane: str, run_key: str, action: str, targets: Sequence[str]) -> None:
    """Who may end an execution whose stop is **not proven** by the operating system, presenting only that execution's own run key (r6).

    The run key is a selector, not a credential: it is readable in ``run.json``. It therefore proves neither who the caller is nor that the
    runner stopped. Without an OS-proven stop the closer must be vouched for by the same trust the lane's writes need: the trusted host
    for a regular scheduled lane (``NO_HOST_AUTHORITY`` while none is installed - production today), the independent manual authorisation
    recorded for a manual-class lane."""
    run = _lane_run(root, lane)
    identity = WriterIdentity(lane=lane, run_key=run_key)
    if manual_class(lane, run):
        _verify_manual(root, lane, stored_grant(run), action, targets)
        return
    _host_verify(identity, targets, "结束执行时其派发进程的停写没有被系统证明，而运行键只是选择器、证明不了调用者身份：常规业务日须受信宿主证明")


def _verify_manual(root: Path, lane: str, grant_id: str | None, action: str, targets: Sequence[str]) -> HostRecord:
    """r9: a person's authorisation is only what the trusted host vouches for. Nothing installed -> ``NO_HOST_AUTHORITY`` whatever the grant id says
    (a record file, a terminal confirmation or a label is not a credential); the answer must be a complete ``HostRecord`` of source ``manual``."""
    host = _HOST_AUTHORITY
    verifier = getattr(host, "verify_authorization", None) if host is not None else None
    if verifier is not None:
        result = verifier(root=Path(root), lane=lane, grant_id=grant_id, action=action, targets=list(targets))
    elif _MANUAL_AUTHORITY is not None:
        result = _MANUAL_AUTHORITY.verify(root=Path(root), lane=lane, grant_id=grant_id, action=action, targets=list(targets))
    else:
        raise GuardRefused("NO_HOST_AUTHORITY", "人工授权只认宿主出具的 HostAuthority 记录：没有安装 HostAuthority，T07 写入一律拒绝（终端键入确认语、授权文件和 manual 标签都不是凭据）")
    record = _accept_record(result, "manual", f"人工授权 {grant_id or '（未出示）'}")
    if lane != MAINTENANCE_LANE and record.record_id in _lane_ended_authorizations(root, lane)[0]:
        raise GuardRefused("MANUAL_AUTHORIZATION_ENDED", f"授权记录 {record.record_id} 所属的这一轮（通道 {lane}）已 bind-end，授权随之失效；再办须另取授权记录、另开一轮")
    return record


def add_writer_options(parser: Any) -> None:
    """r8: the options a standalone writing script offers so its guarded writes can be made by a bound execution or under a maintenance grant."""
    parser.add_argument("--run-key", default="", help="受管执行的运行键（nightly bind 返回），与 --date/--manual-run 一起确定运行通道")
    parser.add_argument("--date", help="运行日期 YYYY-MM-DD；省略取当前上海日期")
    parser.add_argument("--manual-run", help="同日手工运行编号")
    parser.add_argument("--maintenance-authorization", default=None, metavar="ID", help="人工维护授权 id（write-guard authorize-manual --lane maintenance 签发）")


@contextlib.contextmanager
def writer_session(args: Any) -> Iterator[None]:
    """Run a standalone script's writes as the execution ``--run-key`` names (or anonymously) and under ``--maintenance-authorization``."""
    identity = None
    run_key = getattr(args, "run_key", "") or ""
    if run_key:
        nightly = _nightly()
        day = getattr(args, "date", None) or datetime.now(SHANGHAI).date().isoformat()
        identity = WriterIdentity(lane=nightly.lane_key(day, getattr(args, "manual_run", None) or ""), run_key=run_key)
    with session(identity), authorized(getattr(args, "maintenance_authorization", None)):
        yield


HOW_TO_AUTHORIZE = ("人工维护写入只认宿主（网关）出具的 HostAuthority 授权记录：经宿主取得针对该动作与目标的授权记录号（一次一轮、仅签发当日有效），"
                    "再在该命令加 --maintenance-authorization <授权记录号>；终端键入确认语的自签已关闭（任何代理都能自己键入）。受管执行写入则出示执行身份（--run-key，--date，--manual-run）")


def require_managed_writer(root: Path, identity: WriterIdentity | None, targets: Sequence[str], action: str, *, claim: bool = False) -> None:
    """r8 (事项5 乙): a real write of production state is made **only** by a bound execution (its generation re-checked) or under a maintenance
    authorisation a person signed at a terminal - in **every** circumstance, also when no execution is in flight and nothing is pending. A bare CLI
    call, a direct call, an actor name and a ``manual`` label authorise nothing. Refused here, before any lock, journal or file is touched."""
    if identity is not None and identity.is_execution:
        return
    scope = str(Path(root).resolve())
    if _BOOTSTRAP.get() == scope:
        return
    outer = next((g for g in _stack() if g.maintenance and str(g.root.resolve()) == scope), None)
    if outer is not None:                  # a write inside an authorised write (archive -> waterline lock, ...) is covered by the grant of the outermost write point
        action, targets = outer.action, outer.targets
    grant = current_authorization()
    try:
        record = _verify_manual(root, MAINTENANCE_LANE, grant, action, targets)
        _spend_round(root, record.record_id, _ROUND.get(), claim=claim)
    except GuardRefused as error:
        if not grant:
            raise GuardRefused("WRITER_IDENTITY_UNKNOWN", f"写入方既不是受管执行（缺执行身份 --run-key），也没有出示人工维护授权：无论当时有无在途执行，匿名写入一律拒绝，未写入。{HOW_TO_AUTHORIZE}") from error
        raise GuardRefused(error.code, f"人工维护授权 {grant} 不能用于本次写入（{error.message or error.code}），未写入。{HOW_TO_AUTHORIZE}") from error


def require_maintenance_credential(root: Path, action: str, targets: Sequence[str]) -> None:
    """r8: the commands that change the guard's own state (``write-guard reconcile`` / ``release-hold``) take the same two credentials as a write:
    this lane's grant for exactly this action and target (one round), nothing else - a self-reported stop proof is evidence, not a credential."""
    grant = current_authorization()
    try:
        record = _verify_manual(root, MAINTENANCE_LANE, grant, action, targets)
        _spend_round(root, record.record_id, _ROUND.get(), claim=True)
    except GuardRefused as error:
        if not grant:
            raise GuardRefused("WRITER_IDENTITY_UNKNOWN", f"{action} 会改变写入保护状态，须先出示人工维护授权（动作 {action}，目标 {', '.join(targets)}），未改动。{HOW_TO_AUTHORIZE}") from error
        raise GuardRefused(error.code, f"人工维护授权 {grant} 不能用于 {action}（{error.message or error.code}），未改动。{HOW_TO_AUTHORIZE}") from error


def _check_identity(root: Path, identity: WriterIdentity | None, targets: Sequence[str], lanes: Iterable[str], claim: bool = False,
                    needs_host: bool | str = False, action: str = "", manual_grant: str | None = None, root_wide: bool = True) -> None:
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
                _host_verify(identity, targets, "常规业务日是 T07 受信宿主范围，开轮或绑定执行须宿主原生执行证明与跨入口排他")
        return
    if identity is not None and identity.is_execution:
        run = _lane_run(root, identity.lane)
        state = nightly.execution_status(run, identity.lane, identity.run_key)
        if not state["ok"]:
            raise GuardRefused("STALE_GENERATION", "；".join(state["reasons"]) or "执行代次已失效")
        if manual_class(identity.lane, run):
            _verify_manual(root, identity.lane, stored_grant(run), action, targets)
        elif is_regular_lane(identity.lane):
            _host_verify(identity, targets, "常规业务日是 T07 受信宿主范围，写入须宿主原生执行证明与跨入口排他")
        return
    for lane in lanes:
        live = live_executions(_lane_run(root, lane))
        if live:
            raise GuardRefused("WRITER_IDENTITY_UNKNOWN", f"通道 {lane} 有未结束的绑定执行（{nightly.execution_key(live[-1])}）：写入方必须出示该执行身份，匿名写入拒绝")
    if root_wide and any(str(t).split(":", 1)[0] in SOURCE_TARGET_KINDS for t in targets):
        # r5: the targets of a source / intake / history write (case, batch, RWID, ...) carry no lane, so the lane rule above cannot see that
        # someone else is executing in this data root. A writer that names no execution (a bare CLI, a direct call) is refused, for source / intake / history targets (``SOURCE_TARGET_KINDS``), while ANY lane of
        # the root has an unfinished bound execution; the ways in are the execution's own identity or a numbered manual lane under a manual authorisation.
        found = _root_live(root)
        if found:
            lane, key = found[0]
            raise GuardRefused("WRITER_IDENTITY_UNKNOWN", f"业务根内通道 {lane} 有未结束的绑定执行（{key}）：缺执行身份（--run-key）或人工授权的写入拒绝；人工维护须走带独立人工授权的手工运行")
    if root_wide:
        require_managed_writer(root, identity, targets, action)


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
    def verify(self, *, root: Path, lane: str, grant_id: str | None, action: str, targets: Sequence[str]) -> "HostRecord":
        """Same contract as ``HostAuthority.verify_authorization`` (the trusted host's slot when it does not provide that method): raise
        ``GuardRefused`` unless ``grant_id`` is a record the host issued that is valid right now for this data root, lane, action and every one
        of ``targets``; return its ``HostRecord`` (source ``manual``)."""


_MANUAL_AUTHORITY: ManualAuthority | None = None


def install_manual_authority(authority: ManualAuthority | None) -> None:
    """Trusted host code (or the unit-test stand-in). The default is this module's record verifier (``RecordManualAuthority``)."""
    global _MANUAL_AUTHORITY
    _MANUAL_AUTHORITY = authority


def manual_authority() -> ManualAuthority | None:
    return _MANUAL_AUTHORITY


def confirm_on_terminal(lane: str, *, stdin: Any = None, stdout: Any = None) -> Any:
    """r9: closed. A phrase typed at a terminal proves nothing about who typed it: any agent that can run a command can type it (a pty is enough),
    which makes the agent the signer of its own authorisation. T07 writes therefore never accept a terminal-typed confirmation; a person's
    authorisation is only what the trusted host issues (``HostAuthority.verify_authorization`` / ``HostRecord``)."""
    raise GuardRefused("MANUAL_SELF_SIGN_CLOSED", "终端键入确认语的自签授权已关闭：任何能跑命令的代理都能自己键入，等于代理自签；人工授权只认宿主出具的 HostAuthority 记录")


@dataclass(frozen=True)
class HostIssuance:
    """What the trusted host supplies when it issues a record (reference implementation / test host only): where the authorisation came from
    (``source``), the message that carried it and the generation it was issued for. Not reachable from any command."""

    source: str
    message_id: str
    generation: str


def _grant_dir(root: Path) -> Path:
    return _guard_dir(root) / MANUAL_DIR


def _grant_digest(record: dict[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k not in ("digest", "revokedAt", "revokedBy")}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


_GLOB = "*?[]!"


def _literal_prefix(pattern: str) -> str:
    out = ""
    for char in pattern.strip():
        if char in _GLOB:
            break
        out += char
    return out


def _too_broad_action(pattern: str) -> bool:
    """An action pattern must start with at least three literal characters (``organize.*`` is a family, ``*``, ``?*``, ``l*`` and ``[!z]*`` are not)."""
    return len(_literal_prefix(pattern)) < 3


def _too_broad_target(pattern: str) -> bool:
    """A target pattern is ``kind:name``: the kind is literal and the name starts with a literal character (``case:*``, ``*:*``, ``c*`` and ``?*`` are not)."""
    kind, colon, name = pattern.strip().partition(":")
    return not colon or not kind or any(c in _GLOB for c in kind) or not name or name[0] in _GLOB


def issue_manual_authorization(root: Path, *, lane: str, operator: str, reason: str, issuance: HostIssuance,
                               ttl_seconds: int = DEFAULT_MANUAL_TTL_SECONDS, actions: Sequence[str] = ("*",), targets: Sequence[str] = ("*",)) -> dict[str, Any]:
    """Reference record writer of a trusted host (r9: no terminal, no command reaches it). Records one authorisation bound to this data root, this
    lane, the named action patterns and target patterns, with a short life, **and the host's own record fields** (``source``, ``messageId``,
    ``generation``) that the independent verifier reads back. The digest is an integrity check, not a signature."""
    if not isinstance(issuance, HostIssuance):
        raise GuardRefused("MANUAL_SELF_SIGN_CLOSED", "授权记录只能由宿主出具（HostIssuance）：终端键入确认语不再被接受")
    fields = HostRecord("x", issuance.source, issuance.message_id, issuance.generation).problems()
    if fields:
        raise GuardRefused("HOST_RECORD_INCOMPLETE", f"宿主出具授权记录须带来源、消息号、代次：{'；'.join(fields)}")
    if not lane or not str(operator).strip() or not str(reason).strip():
        raise GuardRefused("MANUAL_AUTHORIZATION_INVALID", "授权需要通道、操作者和原因")
    if lane == MAINTENANCE_LANE:
        broad = [str(a) for a in actions if _too_broad_action(str(a))] + [str(t) for t in targets if _too_broad_target(str(t))]
        if not actions or not targets or broad:
            raise GuardRefused("MANUAL_AUTHORIZATION_INVALID", "维护授权必须写明具体动作（如 local.verify-and-archive，或 organize.* 这样带三个以上字面字符前缀的动作族）"
                                                              "和具体目标（如 case:<项目号>：目标类别与名称前缀都要有字面字符），不签发全部动作或全部目标的通配"
                                                              + (f"：{', '.join(broad[:3])}" if broad else ""))
    if not 60 <= int(ttl_seconds) <= MAX_MANUAL_TTL_SECONDS:
        raise GuardRefused("MANUAL_AUTHORIZATION_INVALID", f"授权有效期须在 60 秒到 {MAX_MANUAL_TTL_SECONDS} 秒之间")
    now = datetime.now(SHANGHAI)
    day_end = (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp()      # r8: an authorisation never outlives its business day
    expires = min(now.timestamp() + int(ttl_seconds), day_end)
    record = {"id": "ma-" + os.urandom(8).hex(), "root": str(Path(root).resolve()), "lane": lane, "operator": str(operator).strip(), "reason": str(reason).strip()[:300],
              "actions": [str(a) for a in actions], "targets": [str(t) for t in targets], "issuedAt": now.isoformat(timespec="seconds"), "issuedAtNs": time.time_ns(),
              "businessDay": now.date().isoformat(), "rounds": 1 if lane == MAINTENANCE_LANE else None,
              "source": issuance.source, "messageId": issuance.message_id, "generation": issuance.generation,
              "expiresAt": datetime.fromtimestamp(expires, SHANGHAI).isoformat(timespec="seconds"),
              "confirmedAt": now.isoformat(timespec="seconds"), "host": socket.gethostname(), "pid": os.getpid()}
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


def _lane_ended_authorizations(root: Path, lane: str) -> tuple[set[str], list[int]]:
    """What the lane's run record says about rounds that are over (r9): the ids of the authorisations a ``bind-end`` closed, and the instants (ns) at
    which executions ended. Unreadable records answer nothing here - their readers refuse them."""
    try:
        run = _lane_run(root, lane)
    except (GuardRefused, OSError, ValueError):
        return set(), []
    if not isinstance(run, dict):
        return set(), []
    ids = {str(x) for x in (run.get("endedAuthorizations") or []) if isinstance(x, str)}
    ends = [item["endedAtNs"] for item in (run.get("executions") or []) if isinstance(item, dict) and isinstance(item.get("endedAtNs"), int) and not isinstance(item.get("endedAtNs"), bool)]
    return ids, ends


def _round_file(root: Path, record_id: str) -> Path:
    import re

    name = record_id if re.fullmatch(r"[A-Za-z0-9._-]{1,80}", record_id) and not record_id.startswith(".") else hashlib.sha256(record_id.encode("utf-8")).hexdigest()[:40]
    return _grant_dir(Path(root)) / f"{name}.round"


def _spend_round(root: Path, record_id: str, token: str | None, *, claim: bool) -> None:
    """r8/r9: one maintenance authorisation covers one round (one ``authorized`` block). ``<record id>.round`` holds the token of the block that used it
    first: another block is refused ``MANUAL_AUTHORIZATION_CONSUMED``. ``claim`` writes the token (first landing); without it only a foreign token refuses.
    Keyed by the **host record's id**, so the rule does not depend on whose records they are."""
    if not record_id or token is None:
        return
    path = _round_file(root, record_id)
    try:
        used = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        used = ""
    except OSError as error:
        raise GuardRefused("MANUAL_AUTHORIZATION_INVALID", f"授权 {record_id} 的使用记录读不出，按已用处理：{error.__class__.__name__}") from error
    if used:
        if used != token:
            raise GuardRefused("MANUAL_AUTHORIZATION_CONSUMED", f"授权 {record_id} 一次只办一轮，已被另一次操作使用；再办须重新签发")
        return
    if not claim:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as stream:
            stream.write(token + "\n")
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        if path.read_text(encoding="utf-8").strip() != token:      # lost the race: the winner's token decides
            raise GuardRefused("MANUAL_AUTHORIZATION_CONSUMED", f"授权 {record_id} 一次只办一轮，已被另一次操作使用；再办须重新签发") from None


class RecordManualAuthority:
    """The record verifier: the authorisation file written by ``issue_manual_authorization`` is re-read and re-checked on every call."""

    def verify(self, *, root: Path, lane: str, grant_id: str | None, action: str, targets: Sequence[str]) -> HostRecord:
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
        day = datetime.now(SHANGHAI).date().isoformat()
        if record.get("businessDay") != day:        # r8: valid on the business day it was signed, not after its end (a record without the field is not one r8 issued)
            raise GuardRefused("MANUAL_AUTHORIZATION_EXPIRED", f"授权 {grant_id} 属于业务日 {record.get('businessDay') or '（未记载）'}，当日结束即失效，今天是 {day}")
        if lane != MAINTENANCE_LANE:      # r9: by the authorisation's own number, and by a strict microsecond-or-finer order - never by whole seconds
            ended_ids, ended_ns = _lane_ended_authorizations(root, lane)
            issued_ns = record.get("issuedAtNs")
            if str(record["id"]) in ended_ids or (isinstance(issued_ns, int) and any(end > issued_ns for end in ended_ns)):
                raise GuardRefused("MANUAL_AUTHORIZATION_ENDED", f"授权 {grant_id} 所属的这一轮（通道 {lane}）已有执行 bind-end，授权随之失效；再办须另签授权、另开一轮")
        family = action.split(":", 1)[0]
        if action and not any(fnmatch.fnmatchcase(family, pattern) or fnmatch.fnmatchcase(action, pattern) for pattern in record["actions"]):
            raise GuardRefused("MANUAL_AUTHORIZATION_SCOPE", f"授权不含动作 {family}")
        outside = [t for t in targets if not any(fnmatch.fnmatchcase(t, pattern) for pattern in record["targets"])]
        if outside:
            raise GuardRefused("MANUAL_AUTHORIZATION_SCOPE", f"授权不含目标 {outside[0]}")
        return HostRecord(str(record["id"]), str(record.get("source", "")), str(record.get("messageId", "")), str(record.get("generation", "")))


_MANUAL_AUTHORITY = None            # r9: no default verifier - a person's authorisation exists only where the trusted host installs its verifier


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
    maintenance: bool = False          # r8: a non-execution writer of production state: its authorisation is re-verified at every landing

    def _write_event(self, event: dict[str, Any]) -> None:
        for target in self.owned_targets:
            _append(self.root, target, {"action": self.action, **event})

    def recheck(self) -> None:
        """Every landing re-verifies the writer: its generation is still the lane's current one (a numbered manual sub-lane included) and the
        host rule still holds. Taking the lock once at the start is not enough for a writer that outlives its generation."""
        identity = current_identity() or self.identity
        if identity is not None and identity.is_execution:
            _check_identity(self.root, identity, self.targets, _lanes_of(self.targets), action=self.action)
        elif self.maintenance:
            require_managed_writer(self.root, identity, self.targets, self.action, claim=True)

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

    def expect_moved(self, source: Path, destination: Path, *, owner: bool = True) -> None:
        """Journal that ``source`` becomes ``destination`` (durably, before the move): earlier effects under ``source`` are judged at ``destination``.
        Only the guard that journals the move's own expectation (the innermost, ``owner``) counts the move as a write of its own; an outer guard
        only learns where its earlier files went."""
        if self.recovery:
            raise GuardRefused("RECOVERY_READ_ONLY", "项目恢复只读回原效果，不产生任何业务写入")
        self.recheck()
        self.began = self.began or owner
        effect = {"mode": "moved", "from": str(source), "to": str(destination)}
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

    def own_effects(self) -> bool:
        """Does this guard hold an expectation of a write of its own (the ``moved`` records of an outer guard only say where its files went)?"""
        return any(effect.get("mode") != "moved" for effect in self.effects)

    def settle_from_effects(self) -> str:
        outcome, evidence = check_effects(self.effects)
        if outcome == "UNKNOWN":
            raise GuardRefused("ORIGINAL_EFFECT_UNKNOWN", f"写后回读与预期不符，意图保持待核：{evidence}")
        self.settle(outcome, evidence)
        return outcome


def _resolve_moves(effects: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """r8: apply the ``moved`` records in order: an effect journaled *before* a move of its folder is read back at the place the folder was moved to.
    The move itself is read back through the destination's own expectation (the ``file`` effect the mover journals for it)."""
    resolved: list[dict[str, Any]] = []
    for effect in effects:
        if effect.get("mode") != "moved":
            resolved.append(dict(effect))
            continue
        source, destination = str(effect["from"]), str(effect["to"])
        for earlier in resolved:
            path = str(earlier["path"])
            if path == source or path.startswith(source.rstrip("/\\") + os.sep) or path.startswith(source.rstrip("/\\") + "/"):
                earlier["alt"] = [*earlier.get("alt", []), path]          # a move that was rolled back leaves the file where it was written: both places count
                earlier["path"] = destination + path[len(source):]
    return resolved


def check_effects(effects: Sequence[dict[str, Any]]) -> tuple[str, str]:
    """Read-only comparison of the journaled expectations with the files as they are now: APPLIED / NOT_APPLIED / UNKNOWN."""
    if not effects:
        return "UNKNOWN", "没有可回读的预期"
    effects = _resolve_moves(effects)
    if not effects:
        return "UNKNOWN", "只有移动记录，没有可回读的预期"
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    plain: list[dict[str, Any]] = []
    for effect in effects:                    # one path changed several times in one action (write, then roll back): first "before", last "after"
        if effect["mode"] == "append":
            plain.append(effect)
            continue
        key = ("path", effect["path"])        # r8: whichever mode (a new file, then replaced by the next step of the same action) - the last expectation of a path is what must read back
        earlier = merged.get(key)
        if effect["mode"] == "replace":
            if earlier is None:
                merged[key] = dict(effect)
            else:                              # the before-state is the first one: a file this action created has none
                merged[key] = {**effect, "before": earlier["before"] if earlier["mode"] == "replace" else None}
        else:
            merged[key] = dict(effect)
    state: list[str] = []
    notes: list[str] = []
    for effect in [*merged.values(), *plain]:
        path = Path(effect["path"])
        mode = effect["mode"]
        alt = [Path(a) for a in effect.get("alt", [])]
        if mode == "replace":
            now = sha256_file(path)
            for other in alt if now is None else ():
                now = sha256_file(other)
                if now is not None:
                    break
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
            for other in alt if not exists else ():
                if other.exists():
                    path, now, exists = other, sha256_file(other), True
                    break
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


def _covering_guards(root: Path, wanted: Sequence[str]) -> tuple[list[str], list["Guard"]]:
    """The targets of ``wanted`` that a guard of this thread already holds on this data root, and those guards (each once)."""
    held = _held()
    scope = str(Path(root).resolve())
    covered = [t for t in wanted if (scope, t) in held]
    return covered, list({id(held[(scope, t)]): held[(scope, t)] for t in covered}.values())


def _outer_identity(outer: Sequence["Guard"]) -> WriterIdentity | None:
    """The writer a nested call stands for: the first identified writer of the guards that already hold its targets."""
    return next((g.identity for g in outer if g.identity is not None), None)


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
    if not _stack():
        _LOCAL.records = []                                     # r9: the host records collected for the outermost guard start from nothing
    mark = len(_records())
    if action.split(":", 1)[0] in RETIRED_ACTIONS:
        raise GuardRefused("ACTION_RENAMED", f"授权动作名 {action.split(':', 1)[0]} 已停用，拆为 {RETIRED_ACTIONS[action.split(':', 1)[0]]}：旧名不再被接受，请换用新名并重新签发授权")
    identity = identity or current_identity()
    wanted = _normalise(targets)
    held = _held()
    scope = str(root.resolve())
    covered, outer = _covering_guards(root, wanted)
    if outer and identity is None:                              # a nested call never drops to anonymous: it writes as the outer writer
        identity = _outer_identity(outer)
    check_lanes = sorted({*_lanes_of(wanted), *lanes})
    if outer:                                                   # re-entry is a new write point: same root (the key), same targets, same writer, current generation
        _check_identity(root, identity, wanted, check_lanes, claim, needs_host, action, manual_grant, root_wide=not recovery)
        _same_writer(identity, outer)
    if len(covered) == len(wanted) and reentrant_ok:
        yield held[(scope, covered[0])]                      # nested call inside a guard that already covers all of these targets
        return
    fresh = tuple(t for t in wanted if (scope, t) not in held)
    if not outer:
        _check_identity(root, identity, wanted, check_lanes, claim, needs_host, action, manual_grant, root_wide=not recovery)
    locks: list[_TargetLock] = []
    holds: list[str] = []
    owned: list[str] = []
    journal = journal and not recovery
    guard = Guard(root=root, targets=wanted, action=action, identity=identity, recovery=recovery,
                  maintenance=not claim and not recovery and not (identity is not None and identity.is_execution))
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
        _check_identity(root, identity, wanted, check_lanes, claim, needs_host, action, manual_grant, root_wide=not recovery)      # again under the lock: the answer may have changed while waiting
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
                                   "authority": list({tuple(sorted(r.items())): r for r in _records()[mark:]}.values()),      # r9: the host's records this write rests on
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
                    elif guard.own_effects():                # failed after side effects: a read-back that proves a clean roll-back (or a full effect) closes it
                        outcome, evidence = check_effects(guard.effects)
                        if outcome in ("APPLIED", "NOT_APPLIED"):
                            guard.settle(outcome, "失败后回读：" + evidence)
            raise
        else:
            if not guard.settled and journal:
                if guard.own_effects():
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


def preflight(root: Path, targets: Iterable[str], *, action: str, identity: WriterIdentity | None = None) -> None:
    """Refuse *now*, with no lock taken and nothing written, a writer that ``guarded`` would refuse at entry (identity / generation / authority /
    unknown in-flight state). For a long operation whose reads and waiting are outside the lock and whose only write is the later guarded
    persist: the refusal must come before the operation does anything else, and the persist guard re-checks everything again under the lock."""
    root = Path(root)
    if action.split(":", 1)[0] in RETIRED_ACTIONS:
        raise GuardRefused("ACTION_RENAMED", f"授权动作名 {action.split(':', 1)[0]} 已停用")
    wanted = _normalise(targets)
    identity = identity or current_identity()
    _, outer = _covering_guards(root, wanted)
    if outer and identity is None:        # r11: judge the same writer the later guarded persist writes as. A command entry that names no execution
        identity = _outer_identity(outer)    # (``registry_cli`` opens ``session(None)``) shadows the session of the gateway guard around it; ``guarded`` falls
                                             # back to that outer guard's writer for the targets it holds, and so does this check - no further than ``guarded`` does
    _check_identity(root, identity, wanted, sorted({*_lanes_of(wanted)}), False, False, action, None)
    if outer:
        _same_writer(identity, outer)     # the same re-entry rule as ``guarded``: never another execution than the one that holds the targets


GUARDED_CALLS: dict[str, list[Callable[..., Any]]] = {}      # r8: every public writer decorated with ``guarded_call``, by action name (the policy tests walk it)


def guarded_call(name: str, *, layout_of: Callable[[dict[str, Any]], Any], targets_of: Callable[[dict[str, Any]], Iterable[str]],
                 wait: float = DEFAULT_WAIT_SECONDS):
    """Decorator for a public writer (called by the CLI or directly): its stable targets are held until it returns and its read-backs match.

    ``layout_of(arguments)`` gives the business layout (its ``root`` carries ``运行记录/写入保护``), ``targets_of(arguments)`` the targets.
    Arguments the writer itself would reject (no layout, no target, no such root) are passed through so its own error is reported."""
    takes_locked = "locked" in inspect.signature(targets_of).parameters      # a resolver that distinguishes the first (tolerant) resolution from the one under the lock

    def decorate(function):
        signature = inspect.signature(function)

        @functools.wraps(function)
        def wrapper(*args: Any, **kwargs: Any):
            try:
                bound = signature.bind(*args, **kwargs)
                bound.apply_defaults()
                runtime = Path(layout_of(bound.arguments).root) / "运行记录"
                targets = list(targets_of(bound.arguments))
            except GuardRefused:
                raise
            except OSError as error:       # r8: the first resolution met an I/O failure: the call's scope is unknown, so no write function is started without its lock
                raise GuardRefused("TARGET_DRIFT", f"无法解析本次调用要写的目标（{error.__class__.__name__}）：范围未知，不启动写入、不放行，重试即可") from error
            except Exception:  # noqa: BLE001 - not guardable here: bad arguments (missing / ill-typed / unknown layout): the function reports its own error before any write
                return function(*args, **kwargs)
            if not runtime.parent.is_dir() or not targets:
                return function(*args, **kwargs)
            with guarded(runtime, targets, action=f"{name}:{os.urandom(6).hex()}", wait=wait):
                try:                                                       # what the call resolves to may have changed while it waited: lock any addition too
                    resolved = targets_of(bound.arguments, locked=True) if takes_locked else targets_of(bound.arguments)
                except GuardRefused:
                    raise
                except Exception as error:  # noqa: BLE001 - r7: what the call targets can no longer be resolved under the lock: unknown, not "unchanged"
                    raise GuardRefused("TARGET_DRIFT", f"锁内无法重新解析本次调用的目标（{error.__class__.__name__}）：按未知拒绝，未写入，重试即可") from error
                more = [t for t in resolved if t not in targets]
                if more:                                                   # the mapping changed between the first resolution and the lock: it was decided on stale facts
                    raise GuardRefused("TARGET_DRIFT", f"锁内重新解析出调用之外的目标 {more[0]}（所选 RWID/案号映射在加锁期间变了）：未写入，重试即可")
                return function(*args, **kwargs)
        wrapper.guarded_call_name = name
        GUARDED_CALLS.setdefault(name, []).append(wrapper)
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
        except OSError as error:           # r8: a journal that cannot be read may hold the pending action this scan exists to find - never "none"
            raise GuardRefused("JOURNAL_UNREADABLE", f"{path.name} 读不出（{error.__class__.__name__}），不能判断是否有项目未决动作，须人工对账") from error
        if b'"project_intent"' not in raw and b'"project_scope"' not in raw:
            continue
        pieces = raw.split(b"\n")
        for number, line in enumerate(pieces):
            if b'"project_' not in line:
                continue
            try:
                event = json.loads(line.decode("utf-8"))
            except (ValueError, UnicodeError) as error:
                if number == len(pieces) - 1:                 # a torn last line is an append that never became durable (as in ``read_journal``)
                    continue
                raise GuardRefused("JOURNAL_UNREADABLE", f"{path.name} 第 {number + 1} 行损坏，不能判断是否有项目未决动作，须人工对账") from error
            if not isinstance(event, dict):
                raise GuardRefused("JOURNAL_UNREADABLE", f"{path.name} 第 {number + 1} 行不是事件记录，不能判断是否有项目未决动作，须人工对账")
            if event.get("event") in ("project_intent", "project_scope") and ("binding" not in event or "pkey" not in event):
                raise GuardRefused("JOURNAL_UNREADABLE", f"{path.name} 第 {number + 1} 行是缺 binding/pkey 的项目记录，不能判断是否有项目未决动作，须人工对账")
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

"""r10 (消防业务请求): the stop judgement of an original writer survives a reused pid.

On Windows the guard used to record no process start time (``_start_token`` read ``/proc``), so after the writer exited any process that was handed its pid
passed for it and a settlement was refused (``ORIGINAL_WRITER_NOT_PROVEN_STOPPED``). r10 records ``win-ms:<creation time, ms since the Unix epoch>`` (the text the
01-04 host adapter already wrote) and judges the original stopped only when the OS shows that the pid now has no process, or a process created at another time.
A record without a creation time, a process that cannot be read and a denied query keep the refusing answer.

Groups: Q  the Win32 reading (stand-ins for the API), S  the stop judgement through ``_stop_established`` (stand-in on POSIX hosts, real processes on Windows),
        X  execution records (``runnerStart``) and ``execution_stopped``.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

import scripts.nightly as nightly
import scripts.write_guard as wg

EPOCH_100NS = 116444736000000000
CREATED_MS = 1_797_900_000_123                 # an arbitrary creation time (ms since the Unix epoch)
MIN_MS, MAX_MS = 946_684_800_000, 253_402_300_799_999        # 2000-01-01 and 9999-12-31 (ms since the Unix epoch): the plausible range of a recorded creation time


def _filetime(ms: int) -> int:
    return ms * 10000 + EPOCH_100NS


def _kernel32(*, handle=1, open_error=0, exit_ok=True, exit_code=259, created_ms=CREATED_MS, times_ok=True):
    log: list[str] = []

    def OpenProcess(access, inherit, pid):          # noqa: N802 - Win32 name
        log.append(f"open:{access:#x}")
        return handle

    def GetExitCodeProcess(h, ref):                 # noqa: N802
        ref._obj.value = exit_code
        return 1 if exit_ok else 0

    def GetProcessTimes(h, created, exited, kernel, user):      # noqa: N802
        log.append("times")
        if not times_ok or created_ms is None:
            return 0
        created._obj.value = _filetime(created_ms)
        return 1

    def CloseHandle(h):                             # noqa: N802
        log.append("close")
        return 1

    return SimpleNamespace(OpenProcess=OpenProcess, GetExitCodeProcess=GetExitCodeProcess, GetProcessTimes=GetProcessTimes, CloseHandle=CloseHandle, log=log), (lambda: open_error)


def _state(token, **kwargs):
    kernel32, last_error = _kernel32(**kwargs)
    result = wg._windows_process_state(kernel32, last_error, ctypes, 1234, token)
    if kwargs.get("handle", 1):
        assert kernel32.log[-1] == "close"            # an opened handle is always released
    return result


# ---------------------------------------------------------------------------------------------------------------------------------------- Q

def test_q1_a_running_pid_is_the_original_only_when_the_creation_time_matches():
    token = f"{wg.WIN_MS}{CREATED_MS}"
    assert _state(token) is True                                                       # the same process
    assert _state(f"{wg.WIN_MS}{CREATED_MS + 2}") is True and _state(f"{wg.WIN_MS}{CREATED_MS - 2}") is True        # float-second rounding of other readers
    assert _state(f"{wg.WIN_MS}{CREATED_MS + 3}") is False and _state(f"{wg.WIN_MS}{CREATED_MS - 1000}") is False  # the pid now belongs to another process


DAMAGED = ["", "12345678", "win-ms:", "win-ms:abc", "win-ms:1.5", "posix:7", "WIN-MS:1", "win-ms:1",
           "win-ms:１７９７９００００００１２３",                     # full-width digits: int() reads them, a creation time is not written like that
           "win-ms:" + "9" * 40, "win-ms:" + "1" * 16,               # absurdly long integers
           "win-ms:-1797900000123", "win-ms:+1797900000123", "win-ms: 1797900000123", "win-ms:1797900000123 ", "win-ms:1797900000123\n",
           "win-ms:1_797_900_000_123", "win-ms:0x1a2b3c4d5e6f", "win-ms:٣٤٥٦٧٨٩٠١٢٣٤٥",         # sign, blanks, underscores, hex, Arabic-Indic digits
           "win-ms:0", "win-ms:000000000000", "win-ms:" + str(MIN_MS - 1), "win-ms:" + str(MAX_MS + 1)]   # outside 2000-01-01 .. 9999-12-31


@pytest.mark.parametrize("token", DAMAGED)
def test_q2_a_record_without_a_usable_creation_time_is_judged_as_before(token):
    assert _state(token) is True                                                       # the old record of a running pid: alive, refusing


@pytest.mark.parametrize("token", DAMAGED)
def test_q2b_a_damaged_record_is_no_creation_time_at_all(token):
    assert wg._recorded_start_ms(token) is None


def test_q2c_only_plain_ascii_digits_in_the_plausible_range_are_a_creation_time():
    assert wg._recorded_start_ms(f"{wg.WIN_MS}{CREATED_MS}") == CREATED_MS
    assert wg._recorded_start_ms(f"{wg.WIN_MS}{MIN_MS}") == MIN_MS and wg._recorded_start_ms(f"{wg.WIN_MS}{MAX_MS}") == MAX_MS
    for bad in (None, 5, b"win-ms:1797900000123", ["win-ms:1797900000123"]):
        assert wg._recorded_start_ms(bad) is None


def test_q3_a_creation_time_that_cannot_be_read_never_proves_another_process():
    assert _state(f"{wg.WIN_MS}{CREATED_MS + 999}", times_ok=False) is True            # running, creation time unreadable: not "another process"


@pytest.mark.parametrize(("kwargs", "expected"), [
    (dict(handle=0, open_error=87), False),                       # no such process
    (dict(exit_code=0), False),                                   # exited
    (dict(exit_code=3), False),
    (dict(handle=0, open_error=5), None),                         # access denied
    (dict(handle=0, open_error=1), None),
    (dict(exit_ok=False), None),                                  # the exit code cannot be read
])
def test_q4_gone_and_denied_are_unchanged_with_a_recorded_creation_time(kwargs, expected):
    assert _state(f"{wg.WIN_MS}{CREATED_MS}", **kwargs) is expected


def test_q5_the_token_is_written_in_the_form_the_host_adapter_uses():
    kernel32, _ = _kernel32(created_ms=CREATED_MS)
    assert wg._windows_start_token(kernel32, ctypes, 42) == f"win-ms:{CREATED_MS}"
    assert wg._windows_start_token(*(lambda k: (k[0], ctypes))(_kernel32(handle=0)), 42) == ""            # no process / denied: no token
    assert wg._windows_start_token(*(lambda k: (k[0], ctypes))(_kernel32(times_ok=False)), 42) == ""
    kernel32, _ = _kernel32()
    assert kernel32.log == [] and wg._windows_start_token(kernel32, ctypes, 42) and kernel32.log[-1] == "close"


def _as_windows(monkeypatch, kernel32, last_error):
    monkeypatch.setattr(wg, "on_windows", lambda: True)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(kernel32=kernel32), raising=False)
    monkeypatch.setattr(ctypes, "GetLastError", last_error, raising=False)


@pytest.mark.skipif(os.name == "nt", reason="the stand-in replaces the Win32 API on a POSIX host; Windows runs the real-process tests")
def test_q6_start_token_and_process_alive_use_the_windows_branch_on_windows(monkeypatch):
    kernel32, last_error = _kernel32()
    _as_windows(monkeypatch, kernel32, last_error)
    assert wg._start_token(os.getpid()) == f"win-ms:{CREATED_MS}"
    assert wg._owner()["start"] == f"win-ms:{CREATED_MS}"
    assert wg._process_alive(os.getpid(), f"win-ms:{CREATED_MS}") is True
    assert wg._process_alive(os.getpid(), f"win-ms:{CREATED_MS + 9}") is False
    assert wg.process_exists(os.getpid(), f"win-ms:{CREATED_MS + 9}") is False and wg.process_exists(os.getpid()) is True


@pytest.mark.skipif(os.name == "nt", reason="the Linux process table")
def test_q7_a_windows_token_is_not_compared_by_a_posix_reader():
    assert wg._process_alive(os.getpid(), f"win-ms:{CREATED_MS}") is True              # judged as "no token", never "another process"
    assert wg._process_alive(os.getpid(), wg._start_token(os.getpid())) is True
    assert wg._process_alive(os.getpid(), "1") is False                                # a POSIX token that differs: another process (unchanged)


# ---------------------------------------------------------------------------------------------------------------------------------------- S

class _Ledger:
    def __init__(self, attempt):
        self.attempt = attempt

    def read_stop_evidence(self, attempt_id):
        return wg.StopEvidence(attempt_id, True, True, "host-evidence")


def _pending(pid, start, host=None):
    import socket

    intent = {"host": host or socket.gethostname(), "os": os.name, "pid": pid, "start": start}
    return SimpleNamespace(binding=SimpleNamespace(attempt_id="attempt-1"), intent=intent)


@pytest.fixture()
def ledger():
    wg.install_project_ledger(_Ledger("attempt-1"))
    yield
    wg.install_project_ledger(None)


def _refused(pending):
    try:
        return wg._stop_established(pending)
    except wg.GuardRefused as error:
        return error.code


@pytest.mark.skipif(os.name == "nt", reason="the stand-in replaces the Win32 API on a POSIX host; Windows runs the real-process tests")
def test_s1_the_original_is_stopped_only_when_the_os_shows_no_process_or_another_one(monkeypatch, ledger):
    live = f"win-ms:{CREATED_MS}"
    for label, token, kwargs, expected in (
            ("the original is still running", live, dict(), "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"),
            ("an old record without a creation time", "", dict(), "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"),
            ("the same pid taken by another process", f"win-ms:{CREATED_MS - 5000}", dict(), "host-evidence"),
            ("no process has the pid", live, dict(handle=0, open_error=87), "host-evidence"),
            ("the original exited", live, dict(exit_code=0), "host-evidence"),
            ("the query is denied", live, dict(handle=0, open_error=5), "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"),
            ("the exit code cannot be read", live, dict(exit_ok=False), "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"),
            ("running, creation time unreadable", f"win-ms:{CREATED_MS - 5000}", dict(times_ok=False), "ORIGINAL_WRITER_NOT_PROVEN_STOPPED")):
        kernel32, last_error = _kernel32(**kwargs)
        with monkeypatch.context() as patch:
            _as_windows(patch, kernel32, last_error)
            assert _refused(_pending(4321, token)) == expected, label


def _child():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    time.sleep(0.2)
    return child


@pytest.mark.skipif(os.name != "nt", reason="the real Win32 API")
def test_s2_windows_real_processes_pid_reuse_is_told_from_the_original(ledger):
    child = _child()
    try:
        token = wg._start_token(child.pid)
        assert token.startswith(wg.WIN_MS)
        assert wg._start_token(child.pid) == token and wg._start_token(os.getpid()).startswith(wg.WIN_MS)
        assert wg._process_alive(child.pid, token) is True
        assert _refused(_pending(child.pid, token)) == "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"                  # the original is running
        assert _refused(_pending(child.pid, "")) == "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"                     # an old record
        other = f"{wg.WIN_MS}{int(token[len(wg.WIN_MS):]) - 60_000}"
        assert wg._process_alive(child.pid, other) is False
        assert _refused(_pending(child.pid, other)) == "host-evidence"                                      # the same pid, another creation time
    finally:
        child.kill()
        child.wait()
    assert wg._process_alive(child.pid, token) is False                                                      # no process, or another one, holds the pid
    assert _refused(_pending(child.pid, token)) == "host-evidence"
    assert wg._process_alive(child.pid, wg._start_token(child.pid)) is False                                 # an exited process whose handle is still open reads its old creation time, but is not running


@pytest.mark.skipif(os.name == "nt", reason="the Linux process table")
def test_s3_linux_the_same_rule_with_the_proc_start_tick(ledger):
    child = _child()
    try:
        token = wg._start_token(child.pid)
        assert token and not token.startswith(wg.WIN_MS)
        assert _refused(_pending(child.pid, token)) == "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"
        assert _refused(_pending(child.pid, "")) == "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"
        assert _refused(_pending(child.pid, str(int(token) + 1))) == "host-evidence"                         # the same pid, another start tick
    finally:
        child.kill()
        child.wait()
    assert _refused(_pending(child.pid, token)) == "host-evidence"


# ---------------------------------------------------------------------------------------------------------------------------------------- X

def _item(pid, start=None, runner="claude-exec"):
    item = {"sessionId": "s", "receipt": "r", "runnerPid": pid, "runner": runner, "boundAt": "2026-12-23T00:00:00+08:00"}
    if start is not None:
        item["runnerStart"] = start
    return item


def test_x1_a_recorded_runner_start_makes_a_reused_runner_pid_a_stopped_execution(monkeypatch):
    child = _child()
    try:
        token = wg._start_token(child.pid)
        monkeypatch.setattr(nightly, "_pid_alive", lambda pid, runner: None)          # this interpreter cannot read the command line (Windows python)
        assert wg.execution_stopped(_item(child.pid, token)) is None                   # the very runner is running: unproven, as before
        assert wg.execution_stopped(_item(child.pid)) is None                          # an old record: unproven, as before
        other = f"{wg.WIN_MS}{int(token[len(wg.WIN_MS):]) - 60_000}" if token.startswith(wg.WIN_MS) else str(int(token) + 1)
        assert wg.execution_stopped(_item(child.pid, other)) is True                   # the pid now belongs to another process
        monkeypatch.setattr(nightly, "_pid_alive", lambda pid, runner: True)           # a command line that still looks like the runner's does not outvote the start time
        assert wg.execution_stopped(_item(child.pid, other)) is True
        assert wg.execution_stopped(_item(child.pid, token)) is False
    finally:
        child.kill()
        child.wait()
    monkeypatch.undo()
    assert wg.execution_stopped(_item(child.pid, token)) is True                       # gone altogether


def test_x1b_a_damaged_runner_start_never_proves_a_stop_and_a_given_one_is_as_trusted_as_the_runner_pid(monkeypatch):
    child = _child()
    try:
        token = wg._start_token(child.pid)
        monkeypatch.setattr(nightly, "_pid_alive", lambda pid, runner: None)
        for damaged in DAMAGED:
            if damaged.startswith(wg.WIN_MS):                                                  # (a Linux tick token that differs is, as in r9, another process)
                assert wg.execution_stopped(_item(child.pid, damaged)) is None, damaged          # running runner, damaged record: unproven, never "stopped"
        # the binder names the runner's pid and its creation time; the record is not checked against the process, so a creation time that is
        # wrong for a running runner reads as "the pid was reused" - the same trust the runner pid itself has (a dead pid given at bind reads as stopped)
        wrong = f"{wg.WIN_MS}{int(token[len(wg.WIN_MS):]) - 60_000}" if token.startswith(wg.WIN_MS) else str(int(token) + 1)
        assert wg.execution_stopped(_item(child.pid, wrong)) is True                   # documented: not checked against the process at bind time
        assert wg.execution_stopped(_item(child.pid, token)) is None                   # the right one never proves a stop of a running runner
    finally:
        child.kill()
        child.wait()


def test_x2_the_runner_start_is_kept_with_the_execution_and_is_well_formed():
    assert nightly.execution_problems(_item(77, "win-ms:1")) == [] and nightly.execution_problems(_item(77)) == []
    assert nightly.execution_problems(_item(77, "")) and nightly.execution_problems({**_item(77), "runnerStart": 5})


def test_x3_bind_records_the_given_runner_start_and_reads_only_this_very_process(tmp_path):
    from datetime import datetime

    at = datetime.fromisoformat("2026-11-13T02:00:00+08:00")

    def bind(name, **kwargs):
        root = tmp_path / name
        nightly.begin(root, now=at)
        return root, nightly.bind(root, "2026-11-13", session_id=f"s-{name}", receipt=f"/runs/{name}.json", now=at, **kwargs)["execution"]

    root, given = bind("given", runner_pid=11, runner_start="win-ms:1797900000123")
    assert given["runnerStart"] == "win-ms:1797900000123" and nightly.execution_problems(given) == []
    assert nightly.load_run(root, "2026-11-13")["executions"][0]["runnerStart"] == "win-ms:1797900000123"
    _, plain = bind("plain", runner_pid=12)
    assert "runnerStart" not in plain                                                  # another process: never guessed across process namespaces
    _, mine = bind("mine", runner_pid=os.getpid())
    assert mine.get("runnerStart", "") == wg._start_token(os.getpid())                  # this very process: read where the pid is meaningful


def test_x4_bind_end_of_a_windows_execution_whose_pid_was_reused_needs_no_authorisation_but_a_running_one_does(tmp_path, monkeypatch):
    """Windows python cannot read the command line; with the recorded creation time the OS can tell the reused pid from the runner."""
    from datetime import datetime

    at = datetime.fromisoformat("2026-11-13T02:00:00+08:00")
    nightly.begin(tmp_path, now=at)
    child = _child()
    try:
        token = wg._start_token(child.pid)
        other = f"{wg.WIN_MS}{int(token[len(wg.WIN_MS):]) - 60_000}" if token.startswith(wg.WIN_MS) else str(int(token) + 1)
        monkeypatch.setattr(nightly, "_pid_alive", lambda pid, runner: None)
        for session, start in (("run", token), ("reused", other)):
            bound = nightly.bind(tmp_path, "2026-11-13", session_id=session, receipt=f"/runs/{session}.json", runner_pid=child.pid, runner_start=start, now=at)["execution"]
            if session == "run":
                with pytest.raises(wg.GuardRefused) as refused:                         # the runner itself is still there
                    nightly.bind_end(tmp_path, "2026-11-13", receipt=bound["receipt"], state="LOST", run_key=nightly.execution_key(bound))
                assert refused.value.code in ("ORIGINAL_WRITER_NOT_PROVEN_STOPPED", "WRITER_IDENTITY_UNKNOWN")
                nightly._atomic(nightly._run_dir(tmp_path, "2026-11-13") / "run.json", {**nightly.load_run(tmp_path, "2026-11-13"), "executions": []})
            else:
                result = nightly.bind_end(tmp_path, "2026-11-13", receipt=bound["receipt"], state="LOST", run_key=nightly.execution_key(bound))
                assert result["status"] != "ALREADY_ENDED" and result["execution"]["endState"] == "LOST"
    finally:
        child.kill()
        child.wait()

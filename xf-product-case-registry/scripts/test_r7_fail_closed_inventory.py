"""r7 (independent acceptance of r6): the three open holes and the systematic inventory behind them.

Every read of a state, parse of a record, query of a process and decision after a re-read on the 02-25 shared side is *fail closed*: a read that
failed, a record that is parseable but incomplete, a record that changed while it was read, and a query that was denied are all **unknown** - they
refuse, they never read as "nothing in flight" or "the process is gone" - and what is decided under a lock is decided on what was re-read under it.

Test groups (the inventory table in the r7 report names the same ids):
  P  process queries (Windows API stand-ins, Linux process table)
  R  run-record structure (well-formed / absent / incomplete / unknown), in the root-wide scan and in the single-lane readers
  D  drift (the record or the lane set changed while it was read), before the lock and inside it
  J  journal and hold records
  W  Windows end of a run (``bind-end``) with unknown process state
(The await-download rebinding group, C, is next to the other ``await_download`` tests in ``test_workspace_source.py``.)
Real project functions, temporary synthetic data roots, stand-ins only for the Win32 API; nothing external.
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import scripts.nightly as nightly
import scripts.workspace_state as ws
import scripts.write_guard as wg
from scripts.testlib_manual import bound_writer

DAY = "2026-12-22"
CASE = "99999999T202600001"
UNKNOWN = "EXECUTION_STATE_UNKNOWN"


def _code(work):
    try:
        work()
    except wg.GuardRefused as error:
        return error.code
    return "OK"


def _layout(tmp_path):
    return ws.ensure_workspace_layout(ws.BusinessLayout.from_root(tmp_path / "work"))


def _anonymous_source_write(layout):
    return _code(lambda: ws.upsert_case(layout, CASE, state="DISCOVERED"))


def _business_files(layout):
    return {str(p.relative_to(layout.root)): p.read_bytes() for p in sorted(layout.root.rglob("*")) if p.is_file() and "运行记录" not in p.relative_to(layout.root).parts}


def _dead_pid() -> int:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


# ----------------------------------------------------------------------------------------------------------------------------------- P

def _kernel32(*, handle=1, open_error=0, exit_ok=True, exit_code=259):
    log = []

    def OpenProcess(access, inherit, pid):          # noqa: N802 - Win32 name
        log.append("open")
        return handle

    def GetExitCodeProcess(h, ref):                 # noqa: N802
        log.append("exit")
        ref._obj.value = exit_code
        return 1 if exit_ok else 0

    def CloseHandle(h):                             # noqa: N802
        log.append("close")
        return 1

    return SimpleNamespace(OpenProcess=OpenProcess, GetExitCodeProcess=GetExitCodeProcess, CloseHandle=CloseHandle, log=log), (lambda: open_error)


@pytest.mark.parametrize(("name", "kwargs", "expected"), [
    ("still running", dict(exit_code=259), True),
    ("exited", dict(exit_code=0), False),
    ("exited with another code", dict(exit_code=3), False),
    ("no such process (ERROR_INVALID_PARAMETER)", dict(handle=0, open_error=87), False),
    ("OpenProcess access denied (Win32 error 5)", dict(handle=0, open_error=5), None),
    ("OpenProcess failed for another reason", dict(handle=0, open_error=1), None),
    ("OpenProcess failed with no error code", dict(handle=0, open_error=0), None),
    ("GetExitCodeProcess access denied (Win32 error 5)", dict(exit_ok=False, exit_code=0), None),
])
def test_p1_the_windows_query_distinguishes_gone_alive_and_unreadable(name, kwargs, expected):
    kernel32, last_error = _kernel32(**kwargs)
    assert wg._windows_process_state(kernel32, last_error, ctypes, 1234) is expected, name
    if kwargs.get("handle", 1):
        assert kernel32.log[-1] == "close"                                      # an opened handle is always released


def _as_windows(monkeypatch, kernel32, last_error):
    """``process_exists`` through its real Windows branch with the Win32 API replaced by a stand-in (Linux test hosts)."""
    monkeypatch.setattr(wg, "on_windows", lambda: True)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(kernel32=kernel32), raising=False)
    monkeypatch.setattr(ctypes, "GetLastError", last_error, raising=False)


@pytest.mark.skipif(os.name == "nt", reason="the stand-in replaces the Win32 API on a POSIX host; Windows runs the real-process test below")
def test_p2_process_exists_on_windows_never_reads_a_denied_query_as_an_exited_process(monkeypatch):
    for kwargs, expected in ((dict(handle=0, open_error=5), None), (dict(exit_ok=False, exit_code=0), None), (dict(handle=0, open_error=87), False),
                             (dict(exit_code=0), False), (dict(exit_code=259), True)):
        kernel32, last_error = _kernel32(**kwargs)
        with monkeypatch.context() as patch:
            _as_windows(patch, kernel32, last_error)
            assert wg.process_exists(4321) is expected, kwargs
    for pid in (0, -5):
        assert wg.process_exists(pid) is None                                      # not a process id: the OS cannot answer, so neither can we


@pytest.mark.skipif(os.name != "nt", reason="the real Win32 API")
def test_p2_windows_real_processes():
    assert wg.process_exists(os.getpid()) is True
    assert wg.process_exists(_dead_pid()) is False
    assert wg.process_exists(0) is None
    assert wg.process_exists(4) is not False                                       # the System process: alive, or unreadable here - never "gone"


@pytest.mark.skipif(os.name == "nt", reason="the Linux process table")
def test_p3_linux_a_process_table_that_cannot_be_read_is_unknown_not_gone(monkeypatch):
    assert wg._process_alive(os.getpid(), "") is True
    assert wg._process_alive(_dead_pid(), "") is False
    real_read = Path.read_text

    def denied(self, *args, **kwargs):
        if self.as_posix().startswith("/proc/") and self.name == "stat":
            raise PermissionError("synthetic EACCES")
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", denied)
    assert wg._process_alive(os.getpid(), "") is None                              # r6: "" (no start token) read as False = gone
    assert wg.process_exists(os.getpid()) is None
    monkeypatch.undo()

    def garbled(self, *args, **kwargs):
        if self.as_posix().startswith("/proc/") and self.name == "stat":
            return "1 (x) S"                                                       # too short to carry a start time
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", garbled)
    assert wg._process_alive(os.getpid(), "") is None
    monkeypatch.undo()
    assert wg._process_alive(0, "") is None and wg._process_alive(-1, "") is None


@pytest.mark.skipif(os.name == "nt", reason="the Linux process table")
def test_p4_nightly_pid_alive_reads_eperm_and_unreadable_cmdlines_as_unknown(monkeypatch):
    assert nightly._pid_alive(os.getpid(), "python") is True or nightly._pid_alive(os.getpid(), "python") is False
    assert nightly._pid_alive(_dead_pid(), "claude-exec") is False                 # really gone
    real_kill = os.kill

    def eperm(pid, sig):
        raise PermissionError("synthetic EPERM")                                   # a process of another user: it exists

    monkeypatch.setattr(os, "kill", eperm)
    assert nightly._pid_alive(os.getpid(), "claude-exec") is None                  # r6: False = gone
    monkeypatch.setattr(os, "kill", real_kill)
    real_bytes = Path.read_bytes

    def cmdline_denied(self, *args, **kwargs):
        if self.name == "cmdline":
            raise PermissionError("synthetic EACCES")
        return real_bytes(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_bytes", cmdline_denied)
    assert nightly._pid_alive(os.getpid(), "python") is None
    monkeypatch.undo()
    for pid in (0, -1, "x", None):
        assert nightly._pid_alive(pid, "claude-exec") is None                      # os.kill(0, ...) would signal a whole process group


# ----------------------------------------------------------------------------------------------------------------------------------- R

def _good_run(tmp_path):
    layout = _layout(tmp_path)
    runtime = layout.root / "运行记录"
    writer = bound_writer(runtime, DAY)
    path = nightly._run_dir(runtime, DAY) / "run.json"
    return layout, runtime, writer, path, json.loads(path.read_text(encoding="utf-8"))


def _live_item(run):
    return dict(run["executions"][0])


def _variants(run):
    """Parseable records that hide (or cannot show) the live execution the good record has: each must read as *unknown*."""
    live = _live_item(run)
    base = {k: v for k, v in run.items() if k != "executions"}
    out = {
        "empty object": {},
        "executions null": {**base, "executions": None},
        "executions is an object": {**base, "executions": {"a": live}},
        "executions is a string": {**base, "executions": "none"},
        "date is not the lane's": {**base, "date": "2026-12-21", "executions": [live]},
        "date missing": {k: v for k, v in run.items() if k != "date"},
        "date malformed": {**run, "date": "yesterday"},
        "status missing": {k: v for k, v in run.items() if k != "status"},
        "regular lane carries a manual lane declaration": {**run, "lane": {"kind": "manual", "id": "m1", "businessDate": DAY}},
        "triggers is not a list": {**run, "triggers": "scheduled"},
        "entry is not an object": {**base, "executions": ["e1"]},
        "entry is null": {**base, "executions": [None]},
        "entry without sessionId": {**base, "executions": [{k: v for k, v in live.items() if k != "sessionId"}]},
        "entry with empty receipt": {**base, "executions": [{**live, "receipt": ""}]},
        "entry without boundAt": {**base, "executions": [{k: v for k, v in live.items() if k != "boundAt"}]},
        "entry with unparsable boundAt": {**base, "executions": [{**live, "boundAt": "sometime"}]},
        "entry with a string runnerPid": {**base, "executions": [{**live, "runnerPid": "4000007"}]},
        "entry with a zero runnerPid": {**base, "executions": [{**live, "runnerPid": 0}]},
        "entry ended without a state": {**base, "executions": [{**live, "endedAt": "2026-12-22T03:00:00+08:00"}]},
        "entry ended with an unknown state": {**base, "executions": [{**live, "endedAt": "2026-12-22T03:00:00+08:00", "endState": "GONE"}]},
        "entry with an unparsable endedAt": {**base, "executions": [{**live, "endedAt": "later", "endState": "ENDED"}]},
        "entry with a state but no end time": {**base, "executions": [{**live, "endState": "ENDED"}]},
    }
    return out


def test_r1_a_parseable_but_incomplete_run_record_is_unknown_for_the_root_wide_scan(tmp_path):
    layout, runtime, writer, path, run = _good_run(tmp_path)
    assert _anonymous_source_write(layout) == "WRITER_IDENTITY_UNKNOWN"          # the intact record: a live execution, seen
    failures = []
    before = _business_files(layout)
    for name, record in _variants(run).items():
        path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        if _anonymous_source_write(layout) != UNKNOWN:
            failures.append(name)
    assert not failures, failures
    assert _business_files(layout) == before                                         # every refused write left the business files as they were


def test_r2_the_legitimate_shapes_stay_legitimate(tmp_path):
    layout, runtime, writer, path, run = _good_run(tmp_path)
    fresh = {k: v for k, v in run.items() if k != "executions"}                    # a run that was just opened: no ``executions`` field yet
    path.write_text(json.dumps(fresh), encoding="utf-8")
    assert _anonymous_source_write(layout) == "OK"
    ended = {**run, "executions": [{**_live_item(run), "endedAt": "2026-12-22T03:00:00+08:00", "endState": "ENDED"}]}
    path.write_text(json.dumps(ended), encoding="utf-8")
    assert _anonymous_source_write(layout) == "OK"                                  # a finished execution is not in flight
    path.write_text(json.dumps({**run, "executions": []}), encoding="utf-8")
    assert _anonymous_source_write(layout) == "OK"
    path.write_text(json.dumps(run), encoding="utf-8")
    assert _anonymous_source_write(layout) == "WRITER_IDENTITY_UNKNOWN"


def test_r3_a_manual_lane_record_must_say_which_lane_it_is(tmp_path):
    from scripts.testlib_manual import bound_manual_writer

    layout = _layout(tmp_path)
    runtime = layout.root / "运行记录"
    writer = bound_manual_writer(runtime, "2026-12-21", number="m1")
    path = nightly._run_dir(runtime, writer.lane) / "run.json"
    run = json.loads(path.read_text(encoding="utf-8"))
    assert nightly.run_problems(run, writer.lane) == []
    for record in ({**run, "lane": None}, {**run, "lane": {"kind": "manual", "id": "other", "businessDate": "2026-12-21"}},
                   {**run, "lane": {"kind": "manual", "id": "m1", "businessDate": "2026-12-20"}}, {**run, "date": "2026-12-20"}):
        assert nightly.run_problems(record, writer.lane), record
        path.write_text(json.dumps(record), encoding="utf-8")
        assert _anonymous_source_write(layout) == UNKNOWN


def test_r4_the_single_lane_readers_do_not_turn_an_incomplete_record_into_no_execution(tmp_path):
    layout, runtime, writer, path, run = _good_run(tmp_path)
    for name, record in _variants(run).items():
        path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        assert _code(lambda: wg._lane_run(runtime, DAY)) == UNKNOWN, name                        # the lane loop of every guard check
        assert _code(lambda: wg.identity_for_run_key(runtime, DAY, writer.run_key)) == UNKNOWN, name     # naming an execution by its key
        assert _code(lambda: wg.verify_trusted_closer(runtime, DAY, writer.run_key, "nightly.bind-end:x", [wg.lane_target(DAY)])) == UNKNOWN, name
        for reader in (lambda: nightly.open_executions(runtime), lambda: nightly.run_view(runtime, DAY), lambda: nightly.write_evidence(runtime, DAY, writer.run_key)):
            with pytest.raises(nightly.RunRecordUnknown) as unknown:
                reader()
            assert unknown.value.code == UNKNOWN
        with pytest.raises(wg.GuardRefused):                                                      # a guarded write that names the lane
            with wg.session(writer):
                ws.upsert_case(layout, CASE, state="DISCOVERED")
    for bad in ({**run, "executions": {"a": 1}}, {**run, "executions": ["x"]}, {**run, "executions": [{"sessionId": "s"}]}):
        assert nightly.execution_status(bad, DAY, writer.run_key)["ok"] is False                 # never "ok" on a record that is not a record
    assert wg.live_executions(wg._lane_run(runtime, "2099-01-01")) == []                          # a lane nobody opened: really none
    # a lane that has no record at all is "none" for that lane (it was never opened); the root-wide scan treats a directory without record as unknown (r6)
    assert wg.live_executions(None) == []
    assert wg.live_executions({"date": DAY, "status": "RUNNING"}) == []
    for bad in ({"executions": None}, {"executions": {}}, {"executions": ["x"]}, {"executions": [{"sessionId": "s"}]}, ["not a run"]):
        assert _code(lambda: wg.live_executions(bad)) == UNKNOWN, bad


def test_r5_bind_and_bind_end_refuse_an_incomplete_record_and_leave_it_alone(tmp_path):
    layout, runtime, writer, path, run = _good_run(tmp_path)
    for name, record in _variants(run).items():
        text = json.dumps(record, ensure_ascii=False)
        path.write_text(text, encoding="utf-8")
        with pytest.raises((wg.GuardRefused, nightly.NightlyError)) as bind:
            nightly.bind(runtime, DAY, session_id="other", receipt="other.json", runner_pid=_dead_pid())
        assert bind.value.code == UNKNOWN, name
        with pytest.raises((wg.GuardRefused, nightly.NightlyError)) as end:
            nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED", run_key=writer.run_key)
        assert end.value.code == UNKNOWN, name
        assert path.read_text(encoding="utf-8") == text, name                                    # the damaged record is kept as it is
    # begin does not resume (and re-open) a damaged run either
    path.write_text(json.dumps({**run, "executions": None}), encoding="utf-8")
    before = path.read_text(encoding="utf-8")
    with pytest.raises((wg.GuardRefused, nightly.NightlyError)) as begun:
        nightly.begin(runtime, now=nightly._parse_time(DAY + "T03:00:00+08:00"))
    assert begun.value.code == UNKNOWN
    assert path.read_text(encoding="utf-8") == before


# ----------------------------------------------------------------------------------------------------------------------------------- D

def test_d1_a_record_replaced_while_it_was_read_is_unknown_not_the_version_that_was_read(tmp_path, monkeypatch):
    layout, runtime, writer, path, run = _good_run(tmp_path)
    ended = {**run, "executions": [{**_live_item(run), "endedAt": "2026-12-22T03:00:00+08:00", "endState": "ENDED"}]}
    path.write_text(json.dumps(ended), encoding="utf-8")
    assert _anonymous_source_write(layout) == "OK"                                    # the version that is read says: nothing in flight
    real = nightly.read_run_record

    def replaced_after_the_read(root, lane):
        result = real(root, lane)
        path.write_text(json.dumps({**run, "executions": [_live_item(run), {**_live_item(run), "receipt": "again.json", "sessionId": "again", "boundAt": "2026-12-22T04:00:00+08:00"}]}), encoding="utf-8")
        return result

    monkeypatch.setattr(nightly, "read_run_record", replaced_after_the_read)
    assert _anonymous_source_write(layout) == UNKNOWN                                   # the preflight/pre-lock scan
    monkeypatch.undo()
    assert _anonymous_source_write(layout) == "WRITER_IDENTITY_UNKNOWN"                # the replacement really is a live execution


def test_d2_a_record_replaced_during_the_scan_inside_the_lock_is_unknown(tmp_path, monkeypatch):
    layout, runtime, writer, path, run = _good_run(tmp_path)
    ended = {**run, "executions": [{**_live_item(run), "endedAt": "2026-12-22T03:00:00+08:00", "endState": "ENDED"}]}
    path.write_text(json.dumps(ended), encoding="utf-8")
    real = nightly.read_run_record
    scans = {"n": 0}

    def clean_then_replaced(root, lane):
        scans["n"] += 1
        result = real(root, lane)
        if scans["n"] >= 2:                                                             # the scan under the lock (the pre-check passed)
            path.write_text(json.dumps(run), encoding="utf-8")                          # the execution came back to life / a new one was bound
        return result

    monkeypatch.setattr(nightly, "read_run_record", clean_then_replaced)
    wg.preflight(runtime, [wg.target_key("case", CASE)], action="await-download")      # the pre-check (scan 1) is clean and passes
    assert scans["n"] == 1
    assert _code(lambda: ws.upsert_case(layout, CASE, state="DISCOVERED")) == UNKNOWN   # the in-lock scan read a record that was then replaced
    assert scans["n"] == 2
    monkeypatch.undo()
    assert not list(layout.root.rglob(f"*{CASE}*"))                                     # nothing of the refused write exists


def test_d3_a_single_lane_read_that_changed_while_reading_is_unknown(tmp_path, monkeypatch):
    layout, runtime, writer, path, run = _good_run(tmp_path)
    real_read = Path.read_bytes
    swap = {"n": 0}

    def rewrites_after_reading(self, *args, **kwargs):
        data = real_read(self, *args, **kwargs)
        if self.name == "run.json":
            swap["n"] += 1
            if swap["n"] == 1:                                                          # replaced between the bytes that were parsed and the second read
                self.write_text(json.dumps({**run, "status": "RUNNING", "note": "changed-" + os.urandom(3).hex()}), encoding="utf-8")
        return data

    monkeypatch.setattr(Path, "read_bytes", rewrites_after_reading)
    assert _code(lambda: wg._lane_run(runtime, DAY)) == UNKNOWN
    swap["n"] = 0
    with pytest.raises(nightly.RunRecordUnknown):
        nightly.load_run(runtime, DAY)
    monkeypatch.undo()
    assert wg._lane_run(runtime, DAY)["date"] == DAY


def test_d4_a_lane_that_appears_or_vanishes_during_the_scan_is_unknown(tmp_path, monkeypatch):
    layout, runtime, writer, path, run = _good_run(tmp_path)
    ended = {**run, "executions": [{**_live_item(run), "endedAt": "2026-12-22T03:00:00+08:00", "endState": "ENDED"}]}
    path.write_text(json.dumps(ended), encoding="utf-8")
    real = nightly.read_run_record
    newcomer = nightly._run_dir(runtime, "2026-12-23")

    def a_lane_opens(root, lane):
        result = real(root, lane)
        newcomer.mkdir(parents=True, exist_ok=True)
        (newcomer / "run.json").write_text(json.dumps({**run, "date": "2026-12-23"}), encoding="utf-8")
        return result

    monkeypatch.setattr(nightly, "read_run_record", a_lane_opens)
    assert _anonymous_source_write(layout) == UNKNOWN
    monkeypatch.undo()
    assert _anonymous_source_write(layout) == "WRITER_IDENTITY_UNKNOWN"                 # the newcomer carries the live execution: the next scan sees it


def test_d5_the_scan_cache_does_not_hide_a_change(tmp_path):
    layout, runtime, writer, path, run = _good_run(tmp_path)
    ended = {**run, "executions": [{**_live_item(run), "endedAt": "2026-12-22T03:00:00+08:00", "endState": "ENDED"}]}
    path.write_text(json.dumps(ended), encoding="utf-8")
    assert _code(lambda: ws.upsert_case(layout, CASE, state="DISCOVERED")) == "OK"       # primes the cache with "nothing in flight"
    path.write_text(json.dumps(run), encoding="utf-8")                                  # a live execution again (size/mtime/inode/ctime differ)
    assert _code(lambda: ws.upsert_case(layout, CASE, state="DISCOVERED")) == "WRITER_IDENTITY_UNKNOWN"      # no clearing of the cache in between


# ----------------------------------------------------------------------------------------------------------------------------------- J

def test_j1_journal_records_that_are_not_event_records_refuse_as_unreadable(tmp_path):
    runtime = tmp_path / "运行记录"
    target = wg.target_key("case", CASE)
    path = wg._journal_path(runtime, target)
    path.parent.mkdir(parents=True)
    cases = {
        "a line that is valid JSON but not an object": b'[1, 2]\n{"event": "final", "action": "a"}\n',
        "a number line": b'7\n',
        "an intent without an action": b'{"event": "intent"}\n',
        "an intent with an empty action": b'{"event": "intent", "action": ""}\n',
        "an expectation without its effect": b'{"event": "intent", "action": "a"}\n{"event": "expect", "action": "a"}\n',
        "damage in the middle": b'{"event": "intent", "action": "a"}\n{broken\n{"event": "final", "action": "a"}\n',
    }
    for name, content in cases.items():
        path.write_bytes(content)
        assert _code(lambda: wg.pending_intents(runtime, target)) == "JOURNAL_UNREADABLE", name
    path.write_bytes(b'{"event": "intent", "action": "a"}\n{"event": "final", "ac')       # a torn last line is an append that never became durable
    assert [i["action"] for i in wg.pending_intents(runtime, target)] == ["a"]
    path.write_bytes(b'{"event": "intent", "action": "a"}\n{"event": "final", "action": "a"}\n')
    assert wg.pending_intents(runtime, target) == []


def test_j2_a_journal_that_cannot_be_read_is_unreadable_not_empty(tmp_path, monkeypatch):
    runtime = tmp_path / "运行记录"
    target = wg.target_key("case", CASE)
    path = wg._journal_path(runtime, target)
    path.parent.mkdir(parents=True)
    path.write_bytes(b'{"event": "intent", "action": "a"}\n')
    real = Path.read_bytes

    def denied(self, *args, **kwargs):
        if self.suffix == ".jsonl":
            raise PermissionError("synthetic")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_bytes", denied)
    assert _code(lambda: wg.read_journal(runtime, target)) == "JOURNAL_UNREADABLE"
    assert _code(lambda: wg.action_known(runtime, target, "a")) == "JOURNAL_UNREADABLE"
    assert _code(lambda: wg.pending_intents(runtime, target)) == "JOURNAL_UNREADABLE"


def test_j3_a_hold_marker_that_is_not_an_owner_record_is_busy_not_a_dead_holders(tmp_path):
    runtime = tmp_path / "运行记录"
    target = wg.target_key("case", CASE)
    hold = wg._hold_path(runtime, target)
    hold.parent.mkdir(parents=True)
    for content in (b"[]", b"7", b'"x"', b"null", b"{ torn"):
        hold.write_bytes(content)
        assert _code(lambda: wg._claim_hold(runtime, target)) == "TARGET_BUSY", content
        assert hold.read_bytes() == content                                              # not taken over, not removed
        assert _code(lambda: wg.clear_foreign_hold(runtime, target, None)) == "TARGET_BUSY", content
    hold.write_bytes(json.dumps({"host": "elsewhere", "os": "posix-other", "pid": 1}).encode())
    assert _code(lambda: wg._claim_hold(runtime, target)) == "TARGET_BUSY"              # a foreign owner, unchanged behaviour


# ----------------------------------------------------------------------------------------------------------------------------------- W

@pytest.mark.real_host_authority
@pytest.mark.skipif(os.name == "nt", reason="stands in for the Win32 API on a POSIX host")
def test_w1_a_denied_process_query_does_not_end_a_run_on_the_run_key_alone(tmp_path, monkeypatch):
    """r6 end-to-end hole: on Windows python the process state cannot be read from a command line, and ``bind-end`` took ``process_exists(...) is False``
    for the proof. A denied OpenProcess or GetExitCodeProcess answered ``False`` there, so the run key alone recorded ENDED. Now both answer unknown."""
    runtime = tmp_path / "运行记录"
    wg.install_host_authority(__import__("scripts.testlib_manual", fromlist=["x"]).inert_host())
    writer = bound_writer(runtime, DAY)
    wg.install_host_authority(None)                                                      # production today: no trusted host
    path = nightly._run_dir(runtime, DAY) / "run.json"
    before = path.read_bytes()
    monkeypatch.setattr(wg, "execution_stopped", lambda item: None)                      # Windows python: no /proc, the supervisor passes nothing
    for label, kwargs in (("OpenProcess denied", dict(handle=0, open_error=5)), ("GetExitCodeProcess denied", dict(exit_ok=False, exit_code=0))):
        kernel32, last_error = _kernel32(**kwargs)
        with monkeypatch.context() as patch:
            _as_windows(patch, kernel32, last_error)
            for state in ("ENDED", "ENDED_ERROR", "LOST"):
                assert _code(lambda: nightly.bind_end(runtime, DAY, receipt="writer.json", state=state, run_key=writer.run_key)) in ("NO_HOST_AUTHORITY", "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"), (label, state)
        assert path.read_bytes() == before, label                                         # the record is untouched
    kernel32, last_error = _kernel32(handle=0, open_error=87)                              # the OS says "no such process": a real proof, unchanged
    with monkeypatch.context() as patch:
        _as_windows(patch, kernel32, last_error)
        assert nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED", run_key=writer.run_key)["status"] == "RECORDED"


def test_r6_the_silence_statistic_over_history_skips_a_record_it_cannot_trust(tmp_path):
    """A statistic is not a safety decision: one damaged historic record is no sample, not a crash of the supervision view."""
    layout, runtime, writer, path, run = _good_run(tmp_path)
    path.write_text(json.dumps({**run, "executions": None}), encoding="utf-8")
    result = nightly.silence_threshold(runtime, nightly._parse_time("2026-12-23T03:00:00+08:00"))
    assert result["minutes"] == 30                                                   # fewer than the sample count: the default


@pytest.mark.real_host_authority
@pytest.mark.skipif(os.name != "nt", reason="the real Win32 API")
def test_w2_windows_a_real_process_that_cannot_be_queried_does_not_let_the_run_key_alone_end_the_run(tmp_path):
    """On a real Windows host the System process (pid 4) always exists and a non-elevated ``OpenProcess`` on it is answered ``ERROR_ACCESS_DENIED``
    (measured 2026-12-22): its state is unreadable, which r6 took for "gone" and so let the run key alone record ENDED. Elevated, it is simply alive.
    Either way the answer is never "gone", and the run key alone cannot end the run."""
    runtime = tmp_path / "运行记录"
    wg.install_host_authority(__import__("scripts.testlib_manual", fromlist=["x"]).inert_host())
    from datetime import datetime

    at = datetime.fromisoformat(DAY + "T02:00:00+08:00")
    nightly.begin(runtime, now=at)
    item = nightly.bind(runtime, DAY, session_id="system-session", receipt="system.json", runner_pid=4, now=at)["execution"]
    wg.install_host_authority(None)                                                     # production today: no trusted host
    key = nightly.execution_key(item)
    path = nightly._run_dir(runtime, DAY) / "run.json"
    before = path.read_bytes()
    for state in ("ENDED", "ENDED_ERROR", "LOST"):
        assert _code(lambda: nightly.bind_end(runtime, DAY, receipt="system.json", state=state, run_key=key)) in ("NO_HOST_AUTHORITY", "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"), state
    assert path.read_bytes() == before

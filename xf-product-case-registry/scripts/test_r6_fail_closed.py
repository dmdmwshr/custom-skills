"""r6 (independent acceptance of r5): the two shared-side holes that were still open and how they are closed.

1. An in-flight record that cannot be read is *unknown*, never "nothing in flight": the anonymous source / intake guard refuses
   (``EXECUTION_STATE_UNKNOWN``) instead of letting the write in.
2. An execution's own run key is a selector, not a credential: with no OS-proven stop it ends the execution only when the lane's trusted
   authority (the host for a regular lane, the recorded manual authorisation for a manual lane) vouches for the closer.

(The ``await-download`` ordering fix has its test next to the other ``await_download`` tests in ``test_workspace_source.py``.)
Real project functions, temporary synthetic data roots; nothing external.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import scripts.nightly as nightly
import scripts.workspace_state as ws
import scripts.write_guard as wg
from scripts.testlib_manual import bound_manual_writer, bound_writer, grant

DAY = "2026-12-22"
CASE = "99999999T202600001"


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


# ------------------------------------------------------------------------------------------------------------------ 1 unknown in-flight state fails closed

def test_an_unreadable_in_flight_record_is_unknown_and_refuses_the_anonymous_source_write(tmp_path, monkeypatch):
    layout = _layout(tmp_path)
    runtime = layout.root / "运行记录"
    bound_writer(runtime, DAY)
    real_read, real_bytes = Path.read_text, Path.read_bytes

    def unreadable(self, *args, **kwargs):
        if self.name == "run.json":
            raise OSError("synthetic I/O failure")
        return real_read(self, *args, **kwargs)

    def unreadable_bytes(self, *args, **kwargs):
        if self.name == "run.json":
            raise OSError("synthetic I/O failure")
        return real_bytes(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", unreadable)
    monkeypatch.setattr(Path, "read_bytes", unreadable_bytes)
    assert _anonymous_source_write(layout) == "EXECUTION_STATE_UNKNOWN"                    # before r6 the read error was skipped: "nothing in flight" -> let in
    monkeypatch.undo()
    assert _anonymous_source_write(layout) == "WRITER_IDENTITY_UNKNOWN"                    # readable again: the live execution is seen and refuses


def test_a_corrupt_missing_or_unlistable_run_record_is_unknown_not_empty(tmp_path, monkeypatch):
    layout = _layout(tmp_path)
    runtime = layout.root / "运行记录"
    assert _anonymous_source_write(layout) == "OK"                                        # a root with no run directory at all: really nothing in flight
    bound_writer(runtime, DAY)
    path = nightly._run_dir(runtime, DAY) / "run.json"
    good = path.read_bytes()
    path.write_bytes(b'{"executions": [')                                                  # corrupt
    assert _anonymous_source_write(layout) == "EXECUTION_STATE_UNKNOWN"
    path.write_bytes(b'["not", "a", "run"]')                                               # valid JSON, not a run record
    assert _anonymous_source_write(layout) == "EXECUTION_STATE_UNKNOWN"
    path.write_bytes(b'{"executions": {"a": 1}}')                                          # does not say what its executions are
    assert _anonymous_source_write(layout) == "EXECUTION_STATE_UNKNOWN"
    path.unlink()                                                                          # a lane directory whose record is gone
    assert _anonymous_source_write(layout) == "EXECUTION_STATE_UNKNOWN"
    path.write_bytes(good)
    real_iterdir = Path.iterdir

    def cannot_list(self):
        if self.name == nightly.RUNS_DIR:
            raise PermissionError("synthetic listing failure")
        return real_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", cannot_list)                                      # the run directory cannot be listed
    assert _anonymous_source_write(layout) == "EXECUTION_STATE_UNKNOWN"
    monkeypatch.undo()
    assert _anonymous_source_write(layout) == "WRITER_IDENTITY_UNKNOWN"


def test_unknown_in_flight_state_does_not_block_the_execution_itself_or_the_read_only_recovery_guard(tmp_path):
    layout = _layout(tmp_path)
    runtime = layout.root / "运行记录"
    writer = bound_writer(runtime, DAY)
    other = nightly._run_dir(runtime, "2026-12-23")
    other.mkdir(parents=True)
    (other / "run.json").write_bytes(b"{")                                                 # an unrelated lane with a corrupt record
    assert _anonymous_source_write(layout) == "EXECUTION_STATE_UNKNOWN"
    with wg.session(writer):                                                               # a named execution is judged by its own lane, not by the root-wide scan
        assert _code(lambda: ws.upsert_case(layout, CASE, state="DISCOVERED")) == "OK"
    with wg.guarded(runtime, [wg.target_key("case", "99999999T202600009")], action="recover", journal=False, recovery=True):
        pass                                                                               # read-only: never writes


# ------------------------------------------------------------------------------------------------------------------ 2 the run key alone does not close an unproven runner

@pytest.fixture
def unknown_stop(monkeypatch):
    monkeypatch.setattr(wg, "execution_stopped", lambda item: None)                       # alive-or-gone cannot be read on this host
    monkeypatch.setattr(wg, "process_exists", lambda pid: None)                           # (nor can the OS be asked on Windows python)


def _run_json(runtime, lane):
    return (nightly._run_dir(runtime, lane) / "run.json").read_bytes()


@pytest.mark.real_host_authority
def test_the_run_key_alone_does_not_end_a_regular_lane_execution_without_proof_of_stop_or_the_host(tmp_path, unknown_stop):
    runtime = tmp_path / "运行记录"
    wg.install_host_authority(__import__("scripts.testlib_manual", fromlist=["x"]).inert_host())     # only to bind the synthetic execution
    writer = bound_writer(runtime, DAY)
    wg.install_host_authority(None)                                                        # production today: no trusted host
    before = _run_json(runtime, DAY)
    for state in ("ENDED", "ENDED_ERROR", "LOST"):
        assert _code(lambda: nightly.bind_end(runtime, DAY, receipt="writer.json", state=state, run_key=writer.run_key)) in ("NO_HOST_AUTHORITY", "ORIGINAL_WRITER_NOT_PROVEN_STOPPED")
    assert _code(lambda: nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED", run_key=writer.run_key)) == "NO_HOST_AUTHORITY"
    assert _run_json(runtime, DAY) == before                                               # zero effect
    wg.install_host_authority(__import__("scripts.testlib_manual", fromlist=["x"]).inert_host())   # a host that vouches for the closer accepts it
    assert nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED", run_key=writer.run_key)["status"] == "RECORDED"
    wg.install_host_authority(None)


@pytest.mark.real_host_authority
def test_an_os_proven_stop_still_lets_the_executions_own_key_end_it_without_the_host(tmp_path):
    runtime = tmp_path / "运行记录"
    wg.install_host_authority(__import__("scripts.testlib_manual", fromlist=["x"]).inert_host())
    writer = bound_writer(runtime, DAY)                                                    # synthetic runner pid 4000007: provably not running on this host
    wg.install_host_authority(None)
    assert nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED", run_key=writer.run_key)["status"] == "RECORDED"


@pytest.mark.real_manual_authority
def test_the_run_key_alone_does_not_end_a_manual_lane_execution_without_its_recorded_manual_authorisation(tmp_path, unknown_stop):
    runtime = tmp_path / "运行记录"
    writer = bound_manual_writer(runtime, "2026-12-21")                                    # numbered manual lane opened with a real grant
    lane = writer.lane
    stored = nightly._load(nightly._run_dir(runtime, lane) / "run.json", {})["manualAuthorization"]["id"]
    wg.revoke_manual_authorization(runtime, stored, by="test")
    before = _run_json(runtime, lane)
    assert _code(lambda: nightly.bind_end(runtime, lane, receipt="writer.json", state="ENDED", run_key=writer.run_key)) == "MANUAL_AUTHORIZATION_REVOKED"
    assert _run_json(runtime, lane) == before
    # an independent authorisation presented by the caller is its own authority (unchanged from r5)
    permit = grant(runtime, lane, actions=("nightly.bind-end",))["id"]
    assert nightly.bind_end(runtime, lane, receipt="writer.json", state="ENDED", authorization=permit)["status"] == "RECORDED"


@pytest.mark.skipif(os.name == "nt", reason="exercised through the patched process table above")
def test_a_running_runner_is_still_never_closed_by_its_key(tmp_path, monkeypatch):
    runtime = tmp_path / "运行记录"
    writer = bound_writer(runtime, DAY)
    monkeypatch.setattr(wg, "execution_stopped", lambda item: False)
    before = _run_json(runtime, DAY)
    assert _code(lambda: nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED", run_key=writer.run_key)) == "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"
    assert _run_json(runtime, DAY) == before

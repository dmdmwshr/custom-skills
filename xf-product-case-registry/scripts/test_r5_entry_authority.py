"""r5: the entries that used to cross the guard without saying who they are (joint test of the 01-04 adaptation, handoff section 6, and the
independent acceptance that found the same bytes still open): an anonymous cloud write, an anonymous ``bind-end``, an anonymous
``finish --refresh-stats``, an anonymous source / intake write, and the one ``feishu-run`` action name that covered both sync and delete.

Every case here is a *refusal with zero effect* plus the legitimate way in that must keep working. Real project functions, temporary synthetic
data roots, a capture-only stand-in for the external service; nothing here touches a formal root, a login, a real cloud or the 01-04 project.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import scripts.feishu_source_sync as sync
import scripts.nightly as nightly
import scripts.workspace_state as ws
import scripts.write_guard as wg
from scripts.test_nightly import T, _night
from scripts.testlib_manual import bound_writer, grant

BASE, TABLE, ROW = "bascSynthetic", "tblSynthetic", "recSYNTHETIC0001"
DAY = "2026-12-22"


def _code(work):
    try:
        work()
    except wg.GuardRefused as error:
        return error.code
    return "OK"


class _Runner:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, **_):
        self.calls.append(list(argv))
        return SimpleNamespace(returncode=0, stdout=json.dumps({"ok": True, "data": {"record": {"record_id": ROW}}}), stderr="")


def _transport(runner):
    return sync.LarkCliTransport("/x/unused-cli", "synthetic", "user", runner=runner)


def _run_json(runtime, lane):
    return (nightly._run_dir(runtime, lane) / "run.json").read_bytes()


# ------------------------------------------------------------------------------------------------------------------ 1 anonymous cloud write

def _send(runtime, transport, who=None, *, kind=sync.SYNC_ACTION):
    ledger = sync.Ledger(runtime / "ledger")
    key = ledger.target_key(BASE, TABLE, ROW)
    with (wg.session(who) if who is not None else wg.session(None)):
        with ledger.locks([key], "r5", kind=kind), sync.write_scope(ledger.root):
            transport.upsert(BASE, TABLE, ROW, {"label": "x"})


def test_a_cloud_write_without_an_execution_identity_is_refused_next_to_a_live_scheduled_execution_and_alone(tmp_path):
    runtime = tmp_path / "运行记录"
    runner = _Runner()
    transport = _transport(runner)
    writer = bound_writer(runtime, DAY)                                                      # a live scheduled execution is in this root
    assert _code(lambda: _send(runtime, transport)) == "WRITER_IDENTITY_UNKNOWN"             # the bare CLI of the joint test: no run key
    assert _code(lambda: _send(runtime, transport, wg.WriterIdentity(actor="someone"))) == "WRITER_IDENTITY_UNKNOWN"   # a self-declared actor is not an execution
    assert _code(lambda: _send(runtime, transport, wg.WriterIdentity(lane=DAY, run_key="e-not-a-key"))) == "STALE_GENERATION"   # a key no execution carries
    assert runner.calls == []                                                                # nothing reached the service
    assert _code(lambda: _send(runtime, transport, writer)) == "OK"                          # the named, current execution still writes
    assert len(runner.calls) == 1
    alone = tmp_path / "another" / "运行记录"                                                 # a root with no run at all: anonymous is refused there as well
    assert _code(lambda: _send(alone, transport)) == "WRITER_IDENTITY_UNKNOWN"
    assert len(runner.calls) == 1


def test_a_cloud_write_by_an_ended_execution_is_refused(tmp_path):
    runtime = tmp_path / "运行记录"
    runner = _Runner()
    transport = _transport(runner)
    writer = bound_writer(runtime, DAY)
    nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED", run_key=writer.run_key)
    assert _code(lambda: _send(runtime, transport, writer)) == "STALE_GENERATION"
    assert runner.calls == []


# ------------------------------------------------------------------------------------------------------------------ 2 anonymous bind-end

def test_bind_end_without_the_executions_own_key_or_a_manual_authorisation_is_refused_and_writes_nothing(tmp_path):
    runtime = tmp_path / "运行记录"
    mine = bound_writer(runtime, DAY)
    theirs = bound_writer(runtime, "2026-12-23", name="other")                                 # an execution of another lane: its key is no identity for this one
    before = _run_json(runtime, DAY)
    assert _code(lambda: nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED")) == "WRITER_IDENTITY_UNKNOWN"          # anonymous
    assert _code(lambda: nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED", run_key=theirs.run_key)) == "WRITER_IDENTITY_UNKNOWN"   # another execution's key
    assert _code(lambda: nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED", run_key="e-guess")) == "WRITER_IDENTITY_UNKNOWN"
    assert _run_json(runtime, DAY) == before                                                  # zero effect
    assert nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED", run_key=mine.run_key)["status"] == "RECORDED"      # its own key, runner provably gone
    # a finished or paused lane still accepts the key: the scheduled host closes the binding after the run was finished
    assert nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED", run_key=mine.run_key)["status"] == "ALREADY_ENDED"
    assert _code(lambda: nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED")) == "WRITER_IDENTITY_UNKNOWN"      # even a no-op is not answered anonymously


@pytest.mark.real_manual_authority
def test_a_running_runner_is_never_closed_with_or_without_the_key_or_the_grant(tmp_path, monkeypatch):
    runtime = tmp_path / "运行记录"
    writer = bound_writer(runtime, DAY)
    permit = grant(runtime, DAY, actions=("nightly.bind-end",))["id"]
    before = _run_json(runtime, DAY)
    monkeypatch.setattr(wg, "execution_stopped", lambda item: False)                          # the runner process is provably still running
    for state in ("ENDED", "ENDED_ERROR", "LOST"):
        assert _code(lambda: nightly.bind_end(runtime, DAY, receipt="writer.json", state=state, run_key=writer.run_key)) == "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"
        assert _code(lambda: nightly.bind_end(runtime, DAY, receipt="writer.json", state=state, authorization=permit)) == "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"
    assert _run_json(runtime, DAY) == before
    monkeypatch.setattr(wg, "execution_stopped", lambda item: None)                           # unreadable (Windows python): the key / the grant decide who may ask, the host's stop evidence is the host's
    if os.name != "nt":                                                                       # (Windows python asks the OS and finds the synthetic pid gone)
        assert _code(lambda: nightly.bind_end(runtime, DAY, receipt="writer.json", state="LOST", authorization=permit)) == "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"   # LOST still needs the OS to say the process is gone
    assert nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED", authorization=permit)["status"] == "RECORDED"


@pytest.mark.real_manual_authority
def test_bind_end_by_someone_else_needs_a_valid_manual_authorisation_for_exactly_this_lane_and_action(tmp_path):
    runtime = tmp_path / "运行记录"
    bound_writer(runtime, DAY)
    before = _run_json(runtime, DAY)
    with pytest.raises(wg.GuardRefused):                                                       # a grant id the record store does not know
        nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED", authorization="no-such-grant")
    wrong_action = grant(runtime, DAY, actions=("nightly.finish",))["id"]
    wrong_lane = grant(runtime, "2026-12-23", actions=("nightly.bind-end",))["id"]
    assert _code(lambda: nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED", authorization=wrong_action)) == "MANUAL_AUTHORIZATION_SCOPE"
    assert _code(lambda: nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED", authorization=wrong_lane)) == "MANUAL_AUTHORIZATION_SCOPE"
    assert _run_json(runtime, DAY) == before
    good = grant(runtime, DAY, actions=("nightly.bind-end",))["id"]
    assert nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED", authorization=good)["status"] == "RECORDED"


# ------------------------------------------------------------------------------------------------------------------ 3 anonymous history re-statistics

@pytest.mark.real_manual_authority
def test_finish_refresh_stats_needs_a_manual_authorisation_and_the_normal_finish_does_not(tmp_path):
    runtime = tmp_path / "运行记录"
    _night(runtime, DAY)                                                                      # a finished night
    before = _run_json(runtime, DAY)
    assert _code(lambda: nightly.finish(runtime, DAY, refresh_stats=True, now=T(DAY + "T04:00:00"))) == "NO_MANUAL_AUTHORIZATION"
    assert _code(lambda: nightly.finish(runtime, DAY, refresh_stats=True, authorization=grant(runtime, DAY, actions=("nightly.bind-end",))["id"])) == "MANUAL_AUTHORIZATION_SCOPE"
    assert _run_json(runtime, DAY) == before                                                  # zero effect: no statistics revision
    assert nightly.finish(runtime, DAY)["status"] == "ALREADY_FINISHED"                       # the normal finish of a finished run needs nothing
    good = grant(runtime, DAY, actions=("nightly.finish",))["id"]
    assert nightly.finish(runtime, DAY, refresh_stats=True, authorization=good, now=T(DAY + "T04:00:00"))["status"] == "STATS_REFRESHED"
    assert len(nightly._load(nightly._run_dir(runtime, DAY) / "run.json", {})["statsRevisions"]) == 1


# ------------------------------------------------------------------------------------------------------------------ 4 anonymous source / intake writes

def test_a_source_or_history_write_that_names_no_execution_is_refused_while_the_root_has_a_live_execution(tmp_path):
    layout = ws.ensure_workspace_layout(ws.BusinessLayout.from_root(tmp_path / "work"))
    runtime = layout.root / "运行记录"
    case = "99999999T202600001"
    assert ws.upsert_case(layout, case, state="DISCOVERED")["projectNo"] == case              # no execution anywhere in the root: a person's own write is unchanged
    writer = bound_writer(runtime, DAY)
    assert _code(lambda: ws.upsert_case(layout, case, state="DISCOVERED")) == "WRITER_IDENTITY_UNKNOWN"      # the bare CLI of the joint test
    with wg.session(wg.WriterIdentity(actor="someone")):
        assert _code(lambda: ws.upsert_case(layout, case, state="DISCOVERED")) == "WRITER_IDENTITY_UNKNOWN"
    for kind, name in (("case", case), ("source-batch", "B1"), ("source-case", "RW1"), ("waterline", "case-waterline")):
        assert _code(lambda: wg.guarded(runtime, [wg.target_key(kind, name)], action="probe", journal=False).__enter__()) == "WRITER_IDENTITY_UNKNOWN", kind
    with wg.session(writer):
        assert ws.upsert_case(layout, case, state="DISCOVERED")["projectNo"] == case          # the execution itself
    nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED", run_key=writer.run_key)
    assert ws.upsert_case(layout, case, state="DISCOVERED")["projectNo"] == case              # nobody is executing any more: the same bare call is not refused


def test_the_read_only_recovery_guard_and_the_other_kinds_of_target_are_not_swept_up(tmp_path):
    runtime = tmp_path / "运行记录"
    bound_writer(runtime, DAY)
    with wg.guarded(runtime, [wg.target_key("synthetic", "maintenance")], action="other-kind", journal=False):      # not a source / intake / history target
        pass
    with wg.guarded(runtime, [wg.target_key("case", "99999999T202600009")], action="recover", journal=False, recovery=True):   # read-only: never writes
        pass


# ------------------------------------------------------------------------------------------------------------------ 5 sync and delete are different grants

def test_the_old_action_name_is_retired_and_sync_and_delete_cannot_stand_in_for_each_other(tmp_path):
    runtime = tmp_path / "运行记录"
    runner = _Runner()
    transport = _transport(runner)
    writer = bound_writer(runtime, DAY)
    ledger = sync.Ledger(runtime / "ledger")
    key = ledger.target_key(BASE, TABLE, ROW)
    assert _code(lambda: ledger.locks([key], "old", kind="feishu-run").__enter__()) == "ACTION_RENAMED"          # the one old name is refused, not silently mapped
    assert _code(lambda: wg.guarded(runtime, [wg.target_key("feishu-ledger", key)], action="feishu-run:x", identity=writer, journal=False).__enter__()) == "ACTION_RENAMED"
    assert _code(lambda: ledger.locks([key], "odd", kind="feishu-anything").__enter__()) == "ACTION_UNKNOWN"
    with wg.session(writer):
        with ledger.locks([key], "sync", kind=sync.SYNC_ACTION), sync.write_scope(ledger.root):
            assert _code(lambda: transport.delete_records(BASE, TABLE, [ROW])) == "ACTION_KIND_MISMATCH"       # the sync grant does not delete
            assert _code(lambda: transport.upsert(BASE, TABLE, ROW, {"f": 1})) == "OK"
        assert len(runner.calls) == 1
        with ledger.locks([key, ledger.target_key(BASE, TABLE, "create:s")], "retire", kind=sync.RETIRE_ACTION), sync.write_scope(ledger.root, stable="s", key_field="f"):
            assert _code(lambda: transport.upsert(BASE, TABLE, ROW, {"f": 1})) == "ACTION_KIND_MISMATCH"       # the delete grant does not update
            assert _code(lambda: transport.create_record(BASE, TABLE, {"f": "s"})) == "ACTION_KIND_MISMATCH"   # ... nor create
            assert len(runner.calls) == 1
            assert _code(lambda: transport.delete_records(BASE, TABLE, [ROW])) == "OK"
    assert len(runner.calls) == 2


@pytest.mark.real_manual_authority
def test_a_manual_grant_names_the_sync_action_or_the_retire_action_separately(tmp_path):
    runtime = tmp_path / "运行记录"
    lane = "2026-12-22@m1"
    sync_only = grant(runtime, lane, actions=(sync.SYNC_ACTION,))["id"]
    retire_only = grant(runtime, lane, actions=(sync.RETIRE_ACTION,))["id"]
    old_name = grant(runtime, lane, actions=("feishu-run",))["id"]
    targets = [wg.target_key("feishu-ledger", "k")]
    verify = wg._MANUAL_AUTHORITY.verify
    assert verify(root=runtime, lane=lane, grant_id=sync_only, action=f"{sync.SYNC_ACTION}:r1", targets=targets).source == "manual"
    assert verify(root=runtime, lane=lane, grant_id=retire_only, action=f"{sync.RETIRE_ACTION}:r1", targets=targets).source == "manual"
    for permit, action in ((sync_only, sync.RETIRE_ACTION), (retire_only, sync.SYNC_ACTION), (old_name, sync.SYNC_ACTION), (old_name, sync.RETIRE_ACTION)):
        with pytest.raises(wg.GuardRefused) as refused:
            verify(root=runtime, lane=lane, grant_id=permit, action=f"{action}:r1", targets=targets)
        assert refused.value.code == "MANUAL_AUTHORIZATION_SCOPE", (permit, action)

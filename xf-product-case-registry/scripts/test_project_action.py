"""Cross-day project actions (T07 cross-day contract): real subprocess exits at five points, two rounds, a simulated project ledger.

The project's own durable row lives in a SQLite file played by ``FileProject`` (what ``t07_actions`` plus ``Recovery`` are in the project).
Nothing here touches the formal data root, a login, the formal ledger or a real cloud.
"""

from __future__ import annotations

import hashlib
import json
import multiprocessing as mp
import os
import sqlite3
from pathlib import Path

import pytest

import scripts.nightly as nightly
import scripts.write_guard as wg

from scripts.test_nightly import T, _night, end_run
from scripts.testlib_manual import grant

CTX = mp.get_context("spawn")
LINE = b"applied\n"
POINTS = ["none", "shared_registered", "project_registered", "armed", "written", "committed"]


class FileProject:
    """The project's own durable action row and its authenticated stop evidence, shared between processes through one SQLite file."""

    def __init__(self, path):
        self.path = str(path)
        with self._db() as db:
            db.execute("create table if not exists rows(period text, action_key text, attempt_id text, outcome text, evidence text, digest text, primary key(period, action_key))")
            db.execute("create table if not exists stops(attempt_id text primary key, parent integer, children integer, source text)")

    def _db(self):
        return sqlite3.connect(self.path, timeout=30)

    def read_row(self, period, action_key):
        with self._db() as db:
            row = db.execute("select period, action_key, attempt_id, outcome, evidence, digest from rows where period=? and action_key=?", (period, action_key)).fetchone()
        return wg.ProjectRow(*row) if row else None

    def read_stop_evidence(self, attempt_id):
        with self._db() as db:
            row = db.execute("select attempt_id, parent, children, source from stops where attempt_id=?", (attempt_id,)).fetchone()
        return wg.StopEvidence(row[0], bool(row[1]), bool(row[2]), row[3]) if row else None

    def register(self, binding):
        with self._db() as db:
            db.execute("insert into rows values(?,?,?,?,?,?)", (binding.period, binding.action_key, binding.attempt_id, "PENDING", "", binding.intent_digest))

    def commit(self, binding, outcome, evidence):
        with self._db() as db:
            db.execute("update rows set outcome=?, evidence=? where period=? and action_key=? and attempt_id=?", (outcome, evidence, binding.period, binding.action_key, binding.attempt_id))

    def stopped(self, attempt_id, parent=True, children=True, source="host-test"):
        with self._db() as db:
            db.execute("insert or replace into stops values(?,?,?,?)", (attempt_id, int(parent), int(children), source))


def _digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _binding(day, key, case, *, action="claim-1", period="2026-12", digest=None):
    return wg.ProjectBinding.make(period=period, action_key=f"{action}:{case}", attempt_id=f"attempt-{key}", lane=day, run_key=key,
                                  targets=[wg.target_key("case", case), wg.target_key("t07-period", period)], intent_digest=digest or _digest(f"{action}:{case}"))


def _crash(label, point):
    if label == point:
        os._exit(83)


def perform(runtime, project, ident, binding, effect, point=None):
    """What one project entry does: register under the locks, the project's short transaction, one real effect, the project's commit, settle."""
    with wg.guarded(runtime, binding.targets, action=f"do:{binding.key}:{os.urandom(4).hex()}", identity=ident) as guard:
        with wg.project_action(runtime, binding=binding, identity=ident) as ticket:
            if ticket.existing is not None:
                return ticket.existing
            _crash("shared_registered", point)
            project.register(binding)
            _crash("project_registered", point)
            ticket.confirm_registered()
            _crash("armed", point)
            guard.expect_append(effect, LINE)
            with effect.open("ab") as stream:
                stream.write(LINE)
                stream.flush()
                os.fsync(stream.fileno())
            _crash("written", point)
            project.commit(binding, "APPLIED", "evidence-1")
            _crash("committed", point)
            return ticket.settle("APPLIED", "evidence-1")


def _child(runtime, db, day, key, case, effect, point, action="claim-1"):
    wg.install_host_authority(__import__("scripts.testlib_manual", fromlist=["x"]).inert_host())
    wg.install_manual_authority(wg.RecordManualAuthority())          # a spawned child has no conftest: the reference verifier of the trusted host
    wg.install_project_ledger(FileProject(db))
    perform(Path(runtime), FileProject(db), wg.WriterIdentity(lane=day, run_key=key), _binding(day, key, case, action=action), Path(effect), point)


def _run_child(*args):
    process = CTX.Process(target=_child, args=args)
    process.start()
    process.join(60)
    return process.exitcode


def _end_unprovable(runtime, day):
    """Windows python cannot look at processes (``nightly._pid_alive`` is None): the supervisor ends the previous execution before a new one may bind.
    Where the old runner process is provably gone (Linux, a pid that does not exist) nothing is recorded - the takeover proves it itself."""
    run = nightly._load(nightly._run_dir(runtime, day) / "run.json", {})
    for item in run.get("executions", []):
        if not item.get("endedAt") and wg.execution_stopped(item) is not True:
            end_run(runtime, day, receipt=item["receipt"], state="ENDED_ERROR")


def _generation(runtime, day, sid, pid=4_000_000, *, begin=True):
    if begin:
        nightly.begin(runtime, trigger="scheduled", now=T(day + "T02:00:00"))
    else:
        _end_unprovable(runtime, day)
    bound = nightly.bind(runtime, day, session_id=sid, receipt=f"{sid}.json", runner_pid=pid)
    return nightly.execution_key(bound["execution"])


def _readback(effect):
    def read(pending):  # noqa: ARG001 - the project's trusted read-back of the real effect
        data = effect.read_bytes() if effect.exists() else b""
        return ("APPLIED", "effect-sha:" + hashlib.sha256(data).hexdigest()[:16]) if data == LINE else ("NOT_APPLIED", "effect-absent")
    return read


def _recover(runtime, project, ident, pending, effect, *, commit=True):
    def do_commit(verdict):
        project.commit(pending.binding, verdict.outcome, verdict.evidence_ref)
    return wg.reconcile_project_action(runtime, original=pending, identity=ident, readback=_readback(effect), commit=do_commit if commit else None)


def _count(effect):
    return effect.read_bytes().count(LINE) if effect.exists() else 0


@pytest.fixture(autouse=True)
def _ledger_reset():
    yield
    wg.install_project_ledger(None)


@pytest.mark.parametrize("round_", [1, 2])
@pytest.mark.parametrize("point", POINTS)
def test_original_effect_is_blocked_across_days_and_only_cleared_by_read_back_plus_the_projects_own_row(tmp_path, point, round_):
    runtime, db, effect = tmp_path / "运行记录", tmp_path / "project.sqlite", tmp_path / "effect.txt"
    project = FileProject(db)
    wg.install_project_ledger(project)
    day, nextday = ("2026-12-22", "2026-12-23") if round_ == 1 else ("2026-12-28", "2026-12-29")
    case, other_case = ("P-A", "P-B") if round_ == 1 else ("P-C", "P-D")
    first = _generation(runtime, day, "s1")
    assert _run_child(str(runtime), str(db), day, first, case, str(effect), point) == (0 if point == "none" else 83) or point == "none"
    if point == "none":                                                                      # an uninterrupted run: one effect, settled
        assert _count(effect) == 1 and project.read_row("2026-12", f"claim-1:{case}").outcome == "APPLIED"
    second = _generation(runtime, day, "s2", begin=False)                                   # a new generation of the same day
    ident2 = wg.WriterIdentity(lane=day, run_key=second)
    targets = _binding(day, second, case).targets
    pending = wg.pending_project_actions(runtime, targets)
    if point == "none":
        assert pending == []
        again = perform(runtime, project, ident2, _binding(day, second, case), effect)
        assert again.outcome == "APPLIED" and _count(effect) == 1                            # the same action is never done twice
        return
    expected_state = "REGISTERED" if point in ("shared_registered", "project_registered") else "ARMED"
    assert [p.state for p in pending] == [expected_state] and pending[0].binding.run_key == first
    # every kind of writer of the same case is stopped: new generation, next day, direct call without identity, a manual actor
    third = _generation(runtime, nextday, "s3")
    blocked = [(ident2, None), (wg.WriterIdentity(lane=nextday, run_key=third), None), (None, None), (wg.WriterIdentity(actor="somebody"), None)]
    for identity, _ in blocked:
        with pytest.raises(wg.GuardRefused) as refused:
            with wg.guarded(runtime, [wg.target_key("case", case)], action=f"other:{os.urandom(3).hex()}", identity=identity):
                pass
        # r5: a writer that names no execution is refused first for that (a live execution is in this root); every writer that does is stopped by the pending effect
        assert refused.value.code == ("WRITER_IDENTITY_UNKNOWN" if identity is None or not identity.is_execution else "ORIGINAL_EFFECT_UNKNOWN")
    with pytest.raises(wg.GuardRefused) as refused:                                          # a new generation may not replay the same action either
        perform(runtime, project, ident2, _binding(day, second, case), effect)
    assert refused.value.code in ("ORIGINAL_EFFECT_UNKNOWN", "PROJECT_ACTION_PENDING")
    with wg.guarded(runtime, [wg.target_key("case", other_case)], action="other-case", identity=ident2):   # another case is not blocked
        pass
    ident_next = wg.WriterIdentity(lane=nextday, run_key=third)
    with pytest.raises(wg.GuardRefused) as refused:                                          # no authenticated stop evidence yet
        _recover(runtime, project, ident_next, pending[0], effect)
    assert refused.value.code == "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"
    project.stopped(pending[0].binding.attempt_id, parent=True, children=False)
    with pytest.raises(wg.GuardRefused) as refused:                                          # children not stopped: still nothing
        _recover(runtime, project, ident_next, pending[0], effect)
    assert refused.value.code == "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"
    project.stopped(pending[0].binding.attempt_id)
    before = (_count(effect), effect.read_bytes() if effect.exists() else b"")
    verdict = _recover(runtime, project, ident_next, pending[0], effect)                    # read-only: the effect is read back, never sent again
    assert (_count(effect), effect.read_bytes() if effect.exists() else b"") == before
    want = "APPLIED" if point in ("written", "committed") else "NOT_APPLIED"
    row = project.read_row("2026-12", pending[0].binding.action_key)
    assert verdict.outcome == want and (row is None if point == "shared_registered" else row.outcome == want)     # a never-registered action has no project row
    assert wg.pending_project_actions(runtime, targets) == []
    for target in targets:
        assert wg.pending_intents(runtime, target) == []
    again = _recover(runtime, project, ident_next, pending[0], effect)                       # idempotent
    assert again is None or again.outcome == want
    # afterwards: the same action returns the existing result; a fresh action key goes on, once
    settled = perform(runtime, project, ident_next, _binding(nextday, third, case), effect)
    if point == "shared_registered":                                                         # never registered by the project: withdrawn, this is the first time
        assert settled.outcome == "APPLIED" and _count(effect) == 1
    else:
        assert settled.outcome == want and _count(effect) == before[0]
    done = perform(runtime, project, ident_next, _binding(nextday, third, case, action="claim-2"), effect)
    assert done.outcome == "APPLIED" and _count(effect) == before[0] + (1 if point == "shared_registered" else 0) + 1


# ------------------------------------------------------------------------------------------------------------------ what must not unlock anything

def _armed_pending(tmp_path, day="2026-12-22", case="P-A"):
    """A real child process that died after writing its effect but before the project committed: ARMED, row PENDING, stop evidence not given."""
    runtime, db, effect = tmp_path / "运行记录", tmp_path / "project.sqlite", tmp_path / "effect.txt"
    project = FileProject(db)
    wg.install_project_ledger(project)
    first = _generation(runtime, day, "s1")
    assert _run_child(str(runtime), str(db), day, first, case, str(effect), "written") == 83
    second = _generation(runtime, day, "s2", begin=False)
    ident = wg.WriterIdentity(lane=day, run_key=second)
    pending = wg.pending_project_actions(runtime, _binding(day, second, case).targets)
    assert len(pending) == 1 and pending[0].state == "ARMED"
    return runtime, project, effect, ident, pending[0], first


def test_bare_claims_stop_evidence_the_shared_file_and_a_replaced_ledger_do_not_unlock(tmp_path):
    runtime, project, effect, ident, pending, first = _armed_pending(tmp_path)
    targets = list(pending.binding.targets)
    project.stopped(pending.binding.attempt_id)

    def blocked():
        with pytest.raises(wg.GuardRefused) as refused:
            with wg.guarded(runtime, [targets[0]], action=f"x:{os.urandom(3).hex()}", identity=ident):
                pass
        return refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"

    assert blocked()
    # (1) the old shared reconcile - which only knows the shared files - does close the shared intent, but never the project action
    outer = wg.pending_intents(runtime, targets[0])[0]
    assert wg.reconcile(runtime, targets[0], outer["action"], stop=wg.StopProof(original=outer["writer"], parent_stopped=True, children_stopped=True)) == "APPLIED"
    assert blocked() and len(wg.pending_project_actions(runtime, targets)) == 1
    # (2) a read-back alone, without the project committing its own row, clears nothing
    assert _recover(runtime, project, ident, pending, effect, commit=False).outcome == "APPLIED"
    assert blocked() and project.read_row(pending.binding.period, pending.binding.action_key).outcome == "PENDING"
    # (3) a commit callback that does not write the project's row, or writes another outcome / evidence, clears nothing
    for lie in (lambda v: None, lambda v: project.commit(pending.binding, "NOT_APPLIED", v.evidence_ref), lambda v: project.commit(pending.binding, v.outcome, "someone-else")):
        with pytest.raises(wg.GuardRefused) as refused:
            wg.reconcile_project_action(runtime, original=pending, identity=ident, readback=_readback(effect), commit=lie)
        assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"
        assert blocked()
        with project._db() as db:
            db.execute("update rows set outcome='PENDING', evidence='' where period=? and action_key=?", (pending.binding.period, pending.binding.action_key))
    # (4) read-back that cannot tell, or tells without evidence
    for bad in (lambda p: ("UNKNOWN", "x"), lambda p: ("APPLIED", ""), lambda p: ("PENDING", "x")):
        with pytest.raises(wg.GuardRefused) as refused:
            wg.reconcile_project_action(runtime, original=pending, identity=ident, readback=bad, commit=lambda v: None)
        assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"
    with pytest.raises(wg.GuardRefused) as refused:                                          # no read-back at all
        wg.reconcile_project_action(runtime, original=pending, identity=ident)
    assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN" and blocked()
    # (5) a self-built pending (another digest / attempt / targets) is not the registered one
    forged = wg.PendingProjectAction(wg.ProjectBinding.make(**{**{k: v for k, v in pending.binding.as_dict().items()}, "intent_digest": _digest("other")}),
                                     "ARMED", (), tuple(targets), "x", "now")
    with pytest.raises(wg.GuardRefused) as refused:
        wg.reconcile_project_action(runtime, original=forged, identity=ident, readback=_readback(effect), commit=lambda v: None)
    assert refused.value.code == "PROJECT_DIGEST_MISMATCH" and blocked()
    # (6) who may recover: an anonymous caller, a manual actor and the stale old generation never
    for who, code in ((None, "WRITER_IDENTITY_UNKNOWN"), (wg.WriterIdentity(actor="somebody"), "WRITER_IDENTITY_UNKNOWN"),
                      (wg.WriterIdentity(lane=pending.binding.lane, run_key=first), "STALE_GENERATION")):
        with pytest.raises(wg.GuardRefused) as refused:
            wg.reconcile_project_action(runtime, original=pending, identity=who, readback=_readback(effect), commit=lambda v: None)
        assert refused.value.code == code
    # (7) no installed ledger: the shared side accepts nobody's say-so
    wg.install_project_ledger(None)
    with pytest.raises(wg.GuardRefused) as refused:
        wg.reconcile_project_action(runtime, original=pending, identity=ident, readback=_readback(effect), commit=lambda v: None)
    assert refused.value.code == "PROJECT_LEDGER_NOT_INSTALLED"
    wg.install_project_ledger(project)
    assert blocked()
    # (8) the evidence is for another attempt: nothing
    with project._db() as db:
        db.execute("delete from stops")
    project.stopped("some-other-attempt")
    with pytest.raises(wg.GuardRefused) as refused:
        _recover(runtime, project, ident, pending, effect)
    assert refused.value.code == "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"
    # the proper way still works afterwards: stop evidence for that attempt, read-back, the project's own commit
    project.stopped(pending.binding.attempt_id)
    assert _recover(runtime, project, ident, pending, effect).outcome == "APPLIED"
    with wg.guarded(runtime, [targets[0]], action=f"free:{os.urandom(3).hex()}", identity=ident):
        pass
    assert wg.pending_project_actions(runtime, targets) == [] and _count(effect) == 1


def test_stop_evidence_must_agree_with_the_process_the_original_intent_recorded(tmp_path):
    runtime, db, effect = tmp_path / "运行记录", tmp_path / "project.sqlite", tmp_path / "effect.txt"
    project = FileProject(db)
    wg.install_project_ledger(project)
    day = "2026-12-22"
    first = _generation(runtime, day, "s1")
    ident1 = wg.WriterIdentity(lane=day, run_key=first)
    binding = _binding(day, first, "P-A")
    with pytest.raises(RuntimeError):                                                        # this very process "dies" mid-action: its pid is alive
        perform_then_fail(runtime, project, ident1, binding, effect)
    second = _generation(runtime, day, "s2", begin=False)
    ident2 = wg.WriterIdentity(lane=day, run_key=second)
    pending = wg.pending_project_actions(runtime, binding.targets)[0]
    project.stopped(binding.attempt_id)                                                      # the stop evidence says stopped, the live process says otherwise
    with pytest.raises(wg.GuardRefused) as refused:
        _recover(runtime, project, ident2, pending, effect)
    assert refused.value.code == "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"


def perform_then_fail(runtime, project, ident, binding, effect):
    with wg.guarded(runtime, binding.targets, action=f"do:{os.urandom(3).hex()}", identity=ident) as guard:
        with wg.project_action(runtime, binding=binding, identity=ident) as ticket:
            project.register(binding)
            ticket.confirm_registered()
            guard.expect_append(effect, LINE)
            raise RuntimeError("process 'died' here")


def test_a_ticket_allows_no_effect_before_the_shared_side_read_the_projects_row_and_never_settles_by_itself(tmp_path):
    runtime, db, effect = tmp_path / "运行记录", tmp_path / "project.sqlite", tmp_path / "effect.txt"
    project = FileProject(db)
    wg.install_project_ledger(project)
    day = "2026-12-22"
    key = _generation(runtime, day, "s1")
    ident = wg.WriterIdentity(lane=day, run_key=key)
    binding = _binding(day, key, "P-A")
    # no installed ledger: refused before anything is registered
    wg.install_project_ledger(None)
    with wg.guarded(runtime, binding.targets, action="a1", identity=ident):
        with pytest.raises(wg.GuardRefused) as refused, wg.project_action(runtime, binding=binding, identity=ident):
            pass
    assert refused.value.code == "PROJECT_LEDGER_NOT_INSTALLED"
    wg.install_project_ledger(project)
    # without the locks of the binding's targets
    with pytest.raises(wg.GuardRefused) as refused, wg.project_action(runtime, binding=binding, identity=ident):
        pass
    assert refused.value.code == "PROJECT_LOCK_NOT_HELD"
    with wg.guarded(runtime, binding.targets[:1], action="a2", identity=ident):             # the locks of only some targets
        with pytest.raises(wg.GuardRefused) as refused, wg.project_action(runtime, binding=binding, identity=ident):
            pass
    assert refused.value.code == "PROJECT_LOCK_NOT_HELD"
    # an identity that is not the binding's execution
    with wg.guarded(runtime, binding.targets, action="a3", identity=ident):
        for who in (None, wg.WriterIdentity(actor="x"), wg.WriterIdentity(lane=day, run_key="other")):
            with pytest.raises(wg.GuardRefused) as refused, wg.project_action(runtime, binding=binding, identity=who):
                pass
            assert refused.value.code == "WRITER_IDENTITY_MISMATCH"
    # registered on the shared side, but the project has not committed its row: nothing may be sent, and nothing settles
    with wg.guarded(runtime, binding.targets, action="a4", identity=ident) as guard:
        with wg.project_action(runtime, binding=binding, identity=ident) as ticket:
            with pytest.raises(wg.GuardRefused) as refused:
                guard.expect_append(effect, LINE)
            assert refused.value.code == "PROJECT_INTENT_NOT_REGISTERED"
            with pytest.raises(wg.GuardRefused) as refused:
                wg.authorise_write(binding.targets[0], root=runtime, what="x")
            assert refused.value.code == "PROJECT_INTENT_NOT_REGISTERED"
            with pytest.raises(wg.GuardRefused) as refused, wg.guarded(runtime, ["synthetic:sub"], action="sub", identity=ident):
                pass
            assert refused.value.code == "PROJECT_INTENT_NOT_REGISTERED"
            with pytest.raises(wg.GuardRefused) as refused:                                  # the project has no row at all
                ticket.confirm_registered()
            assert refused.value.code == "PROJECT_INTENT_NOT_REGISTERED"
            with pytest.raises(wg.GuardRefused):
                ticket.settle("APPLIED", "evidence-1")
    assert not effect.exists() and wg.pending_project_actions(runtime, binding.targets) == []   # withdrawn: nothing could have been emitted
    # a row of another attempt / another digest is not "registered"
    for case, period, other_attempt, other_digest in (("P-X", "2027-01", "attempt-other", None), ("P-Y", "2027-02", None, _digest("x"))):
        mine = _binding(day, key, case, period=period)
        with project._db() as db:
            db.execute("insert into rows values(?,?,?,?,?,?)", (mine.period, mine.action_key, other_attempt or mine.attempt_id, "PENDING", "", other_digest or mine.intent_digest))
        with wg.guarded(runtime, mine.targets, action=f"a5:{os.urandom(2).hex()}", identity=ident):
            with pytest.raises(wg.GuardRefused) as refused, wg.project_action(runtime, binding=mine, identity=ident) as ticket:
                ticket.confirm_registered()
            assert refused.value.code == "PROJECT_INTENT_NOT_REGISTERED"
    # armed but the project never committed: a clean exit still leaves it pending, not "done"
    with pytest.raises(wg.GuardRefused) as refused:
        with wg.guarded(runtime, binding.targets, action="a6", identity=ident) as guard:
            with wg.project_action(runtime, binding=binding, identity=ident) as ticket:
                project.register(binding)
                ticket.confirm_registered()
                guard.expect_append(effect, LINE)
                effect.write_bytes(LINE)
    assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"
    assert [p.state for p in wg.pending_project_actions(runtime, binding.targets)] == ["ARMED"]
    # a ticket whose settle does not match the project's committed row
    pending = wg.pending_project_actions(runtime, binding.targets)[0]
    project.stopped(binding.attempt_id)
    assert pending.binding.action_key == binding.action_key


def test_same_action_registered_twice_or_with_another_content_is_refused_and_a_settled_one_returns_its_result(tmp_path):
    runtime, db, effect = tmp_path / "运行记录", tmp_path / "project.sqlite", tmp_path / "effect.txt"
    project = FileProject(db)
    wg.install_project_ledger(project)
    day = "2026-12-22"
    key = _generation(runtime, day, "s1")
    ident = wg.WriterIdentity(lane=day, run_key=key)
    binding = _binding(day, key, "P-A")
    done = perform(runtime, project, ident, binding, effect)
    assert done.outcome == "APPLIED" and _count(effect) == 1
    key2 = _generation(runtime, day, "s2", begin=False)                                       # a later generation: the same action is the same action
    ident2 = wg.WriterIdentity(lane=day, run_key=key2)
    again = perform(runtime, project, ident2, _binding(day, key2, "P-A"), effect)
    assert again.outcome == "APPLIED" and again.evidence_ref == "evidence-1" and _count(effect) == 1
    changed = _binding(day, key2, "P-A", digest=_digest("another content"))                  # the same key with another content is not the same action
    with pytest.raises(wg.GuardRefused) as refused:
        perform(runtime, project, ident2, changed, effect)
    assert refused.value.code == "PROJECT_DIGEST_MISMATCH" and _count(effect) == 1
    with wg.guarded(runtime, binding.targets, action="x", identity=ident2):                   # a settled action allows no effect through its returned ticket
        with wg.project_action(runtime, binding=_binding(day, key2, "P-A"), identity=ident2) as ticket:
            assert ticket.existing is not None
            with pytest.raises(wg.GuardRefused) as refused:
                ticket.confirm_registered()
            assert refused.value.code == "PROJECT_ACTION_ALREADY_SETTLED"


def test_other_cases_and_the_shared_waterline_are_not_blocked_but_the_same_file_under_another_name_is(tmp_path):
    runtime, db, effect = tmp_path / "运行记录", tmp_path / "project.sqlite", tmp_path / "effect.txt"
    project = FileProject(db)
    wg.install_project_ledger(project)
    day = "2026-12-22"
    key = _generation(runtime, day, "s1")
    ident = wg.WriterIdentity(lane=day, run_key=key)
    binding = _binding(day, key, "P-A")
    water = tmp_path / "水位.json"
    water_target = wg.target_key("waterline", "workspace")
    with pytest.raises(RuntimeError):
        with wg.guarded(runtime, binding.targets, action="outer", identity=ident) as guard:
            with wg.project_action(runtime, binding=binding, identity=ident) as ticket:
                project.register(binding)
                ticket.confirm_registered()
                with wg.guarded(runtime, [water_target, wg.target_key("case", "P-A-extra")], action="water", identity=ident) as sub:   # the case's own whole-file write
                    sub.expect_replace(water, b"{}")
                    water.write_bytes(b"{}")
                guard.expect_append(effect, LINE)
                effect.write_bytes(LINE)
                raise RuntimeError("process 'died' before the project committed")
    assert [p.state for p in wg.pending_project_actions(runtime, binding.targets)] == ["ARMED"]
    # the waterline is a shared whole file: another case writes it freely, even though a sub-action of A's pending action touched it
    with wg.guarded(runtime, [water_target, wg.target_key("case", "P-B")], action="other", identity=ident) as other:
        other.expect_replace(water, b'{"b":1}')
        water.write_bytes(b'{"b":1}')
    # but A's own sub-scope (an extra case target the action used) and the effect file stay blocked, whatever target name another writer uses
    with pytest.raises(wg.GuardRefused) as refused, wg.guarded(runtime, [wg.target_key("case", "P-A-extra")], action="x", identity=ident):
        pass
    assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"
    with wg.guarded(runtime, [wg.target_key("synthetic", "alias")], action="alias", identity=ident) as alias:
        with pytest.raises(wg.GuardRefused) as refused:
            alias.expect_append(effect, LINE)
        assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN" and effect.read_bytes() == LINE
        alias.expect_append(tmp_path / "unrelated.txt", LINE)                                # an unrelated file under the same alias is free
        (tmp_path / "unrelated.txt").write_bytes(LINE)


def test_a_recovery_guard_reads_only(tmp_path):
    runtime = tmp_path / "运行记录"
    day = "2026-12-22"
    key = _generation(runtime, day, "s1")
    ident = wg.WriterIdentity(lane=day, run_key=key)
    target = wg.target_key("case", "P-A")
    with wg.guarded(runtime, [target], action="rec", identity=ident, recovery=True) as guard:
        for call in (lambda: guard.expect_append(tmp_path / "x", b"x"), lambda: guard.expect_replace(tmp_path / "x", b"x"), guard.started,
                     lambda: wg.authorise_write(target, root=runtime, what="x")):
            with pytest.raises(wg.GuardRefused) as refused:
                call()
            assert refused.value.code == "RECOVERY_READ_ONLY"
    assert wg.pending_intents(runtime, target) == [] and wg.read_journal(runtime, target) == []


def test_a_legitimate_manual_lane_runs_and_recovers_its_own_project_action(tmp_path):
    runtime, db, effect = tmp_path / "运行记录", tmp_path / "project.sqlite", tmp_path / "effect.txt"
    project = FileProject(db)
    wg.install_project_ledger(project)
    day = "2026-12-22"
    _night(runtime, day)                                                                      # the regular night is finished (host stand-in installed by conftest)
    lane = f"{day}@1"
    permit = grant(runtime, lane)["id"]                                                       # an independent authorisation for exactly this lane
    nightly.begin(runtime, trigger="manual", manual="1", day=day, now=T(day + "T09:00:00"), authorization=permit)
    bound = nightly.bind(runtime, lane, session_id="m1", receipt="m1.json", runner_pid=4_000_000)
    key = nightly.execution_key(bound["execution"])
    ident = wg.WriterIdentity(lane=lane, run_key=key)
    binding = _binding(lane, key, "P-A")
    wg.install_host_authority(None)                                                           # a numbered manual lane is not the unattended T07 domain
    wg.install_manual_authority(wg.RecordManualAuthority())                                   # the production view: the record verifier, no stand-in
    assert perform(runtime, project, ident, binding, effect).outcome == "APPLIED" and _count(effect) == 1
    effect = tmp_path / "effect2.txt"
    assert _run_child(str(runtime), str(db), lane, key, "P-A", str(effect), "written", "claim-2") == 83     # the manual session's own child dies after writing
    pending = wg.pending_project_actions(runtime, binding.targets)
    assert [p.binding.action_key for p in pending] == ["claim-2:P-A"] and pending[0].state == "ARMED"
    project.stopped(pending[0].binding.attempt_id)
    assert _recover(runtime, project, ident, pending[0], effect).outcome == "APPLIED"        # recovered by the lane's own current execution, read-only
    assert wg.pending_project_actions(runtime, binding.targets) == [] and _count(effect) == 1
    with pytest.raises(wg.GuardRefused) as refused:                                          # an anonymous caller of that lane is still not a writer
        wg.reconcile_project_action(runtime, original=wg.PendingProjectAction(pending[0].binding, "ARMED", (), (), "", ""), identity=None)
    assert refused.value.code == "WRITER_IDENTITY_UNKNOWN"


def test_the_waterline_maps_to_the_case_and_a_whole_file_writer_stops_while_any_project_action_is_pending(tmp_path):
    import scripts.workspace_state as ws

    layout = ws.ensure_workspace_layout(ws.BusinessLayout.from_root(tmp_path / "work"))
    runtime = layout.root / "运行记录"
    project = FileProject(tmp_path / "project.sqlite")
    wg.install_project_ledger(project)
    day, effect = "2026-12-22", tmp_path / "effect.txt"
    key = _generation(runtime, day, "s1")
    ident = wg.WriterIdentity(lane=day, run_key=key)
    case_a, case_b = "99999999T202600001", "99999999T202600002"
    binding = _binding(day, key, case_a)
    with pytest.raises(RuntimeError):
        perform_then_fail(runtime, project, ident, binding, effect)
    assert [p.state for p in wg.pending_project_actions(runtime, binding.targets)] == ["ARMED"]
    assert _code(lambda: ws.upsert_case(layout, case_a, state="DISCOVERED")) == "WRITER_IDENTITY_UNKNOWN"      # r5: a writer that names no execution is refused while one is live in this root
    with wg.session(ident):                                                                                    # the execution itself:
        assert _code(lambda: ws.upsert_case(layout, case_a, state="DISCOVERED")) == "ORIGINAL_EFFECT_UNKNOWN"      # the case of the pending action: stopped
        assert ws.upsert_case(layout, case_b, state="DISCOVERED")["projectNo"] == case_b                                # another case sharing the file: free
        assert _code(lambda: ws.save_waterline(layout, ws.load_waterline(layout))) == "ORIGINAL_EFFECT_UNKNOWN"          # a whole-file write names no case: stopped
    second = _generation(runtime, day, "s2", begin=False)
    ident2 = wg.WriterIdentity(lane=day, run_key=second)
    pending = wg.pending_project_actions(runtime, binding.targets)[0]
    project.stopped(binding.attempt_id)
    # the process of the failed call is this one (alive): the evidence and the live process disagree, so nothing is cleared
    assert _code(lambda: _recover(runtime, project, ident2, pending, effect)) == "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"


def _code(work):
    try:
        work()
    except wg.GuardRefused as error:
        return error.code
    return "OK"

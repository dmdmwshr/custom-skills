"""Strict original-intent digest chain of a project action: confirmation, settle and recovery each re-read the project row and compare.

A project row without a stored intent digest, with another digest, or whose digest drifts between two reads never unlocks anything:
no commit callback is run for it, no new effect is allowed and the action stays pending. The compliant control cases run first in each test.
"""

from __future__ import annotations

import os
import sqlite3

import pytest

import scripts.write_guard as wg
from scripts.test_project_action import (CTX, FileProject, LINE, _armed_pending, _binding, _count, _digest, _generation, _ledger_reset,  # noqa: F401
                                         _readback, _recover, _run_child, perform)

BAD = ("", "   ", "0" * 64, "f" * 64)


def _set_digest(project, binding, value):
    with project._db() as db:
        db.execute("update rows set digest=? where period=? and action_key=?", (value, binding.period, binding.action_key))


def _blocked(runtime, targets, ident):
    with pytest.raises(wg.GuardRefused) as refused:
        with wg.guarded(runtime, [targets[0]], action=f"x:{os.urandom(3).hex()}", identity=ident):
            pass
    return refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"


def _setup(tmp_path, day="2026-12-22"):
    runtime, db, effect = tmp_path / "运行记录", tmp_path / "project.sqlite", tmp_path / "effect.txt"
    project = FileProject(db)
    wg.install_project_ledger(project)
    key = _generation(runtime, day, "s1")
    return runtime, project, effect, wg.WriterIdentity(lane=day, run_key=key), day, key


def test_compliant_row_with_the_registered_digest_confirms_and_settles(tmp_path):
    runtime, project, effect, ident, day, key = _setup(tmp_path)
    done = perform(runtime, project, ident, _binding(day, key, "P-A"), effect)
    assert done.outcome == "APPLIED" and _count(effect) == 1
    row = project.read_row("2026-12", "claim-1:P-A")
    assert row.intent_digest == _digest("claim-1:P-A")


def test_intent_digest_is_a_required_field_of_the_project_row():
    with pytest.raises(TypeError):
        wg.ProjectRow("2026-12", "k", "a", "PENDING", "")                                    # no stored digest: not even constructible


@pytest.mark.parametrize("bad", BAD)
def test_confirmation_refuses_a_row_without_or_with_another_digest(tmp_path, bad):
    runtime, project, effect, ident, day, key = _setup(tmp_path)
    binding = _binding(day, key, "P-A")
    with pytest.raises(wg.GuardRefused) as refused:
        with wg.guarded(runtime, binding.targets, action="a", identity=ident) as guard:
            with wg.project_action(runtime, binding=binding, identity=ident) as ticket:
                project.register(binding)
                _set_digest(project, binding, bad)
                ticket.confirm_registered()
                guard.expect_append(effect, LINE)                                           # never reached
                effect.write_bytes(LINE)
    assert refused.value.code == "PROJECT_INTENT_NOT_REGISTERED"
    assert not effect.exists()
    assert [p.state for p in wg.pending_project_actions(runtime, binding.targets)] == ["REGISTERED"]      # the project's PENDING row keeps it pending
    assert _blocked(runtime, list(binding.targets), ident)                                 # still pending: nothing unlocked by the bad row


@pytest.mark.parametrize("bad", BAD)
def test_settle_re_reads_and_refuses_a_drifted_or_missing_digest(tmp_path, bad):
    runtime, project, effect, ident, day, key = _setup(tmp_path)
    binding = _binding(day, key, "P-A")
    with pytest.raises(wg.GuardRefused) as refused:
        with wg.guarded(runtime, binding.targets, action="a", identity=ident) as guard:
            with wg.project_action(runtime, binding=binding, identity=ident) as ticket:
                project.register(binding)
                ticket.confirm_registered()                                                  # the first read is fine ...
                guard.expect_append(effect, LINE)
                effect.write_bytes(LINE)
                project.commit(binding, "APPLIED", "evidence-1")
                _set_digest(project, binding, bad)                                           # ... the second read has drifted
                ticket.settle("APPLIED", "evidence-1")
    assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"
    assert [p.state for p in wg.pending_project_actions(runtime, binding.targets)] == ["ARMED"]
    assert _count(effect) == 1


@pytest.mark.parametrize("bad", BAD)
def test_recovery_with_a_terminal_row_that_lacks_or_changes_the_digest_stays_pending(tmp_path, bad):
    runtime, project, effect, ident, pending, first = _armed_pending(tmp_path)
    binding, targets = pending.binding, list(pending.binding.targets)
    project.stopped(binding.attempt_id)
    project.commit(binding, "APPLIED", "evidence-1")                                         # same attempt, same outcome, same evidence ...
    _set_digest(project, binding, bad)                                                       # ... but another (or no) stored intent
    calls = []
    with pytest.raises(wg.GuardRefused) as refused:
        wg.reconcile_project_action(runtime, original=pending, identity=ident, readback=_readback(effect), commit=lambda v: calls.append(v))
    assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN" and calls == []
    assert _blocked(runtime, targets, ident) and len(wg.pending_project_actions(runtime, targets)) == 1 and _count(effect) == 1
    _set_digest(project, binding, binding.intent_digest)                                     # control: the proper row clears it
    assert wg.reconcile_project_action(runtime, original=pending, identity=ident).outcome == "APPLIED"
    assert wg.pending_project_actions(runtime, targets) == []


@pytest.mark.parametrize("bad", BAD)
def test_recovery_with_a_pending_row_lacking_the_digest_never_runs_the_projects_commit(tmp_path, bad):
    runtime, project, effect, ident, pending, first = _armed_pending(tmp_path)
    binding, targets = pending.binding, list(pending.binding.targets)
    project.stopped(binding.attempt_id)
    _set_digest(project, binding, bad)
    calls = []
    with pytest.raises(wg.GuardRefused) as refused:
        wg.reconcile_project_action(runtime, original=pending, identity=ident, readback=_readback(effect), commit=lambda v: calls.append(v))
    assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN" and calls == []
    assert _blocked(runtime, targets, ident)
    _set_digest(project, binding, binding.intent_digest)
    assert _recover(runtime, project, ident, pending, effect).outcome == "APPLIED"


@pytest.mark.parametrize("bad", BAD)
def test_the_commit_callback_cannot_swap_the_intent_between_the_two_reads(tmp_path, bad):
    runtime, project, effect, ident, pending, first = _armed_pending(tmp_path)
    binding, targets = pending.binding, list(pending.binding.targets)
    project.stopped(binding.attempt_id)

    def swapping(verdict):                                                                   # the project commits the result, but over another intent
        project.commit(binding, verdict.outcome, verdict.evidence_ref)
        _set_digest(project, binding, bad)

    with pytest.raises(wg.GuardRefused) as refused:
        wg.reconcile_project_action(runtime, original=pending, identity=ident, readback=_readback(effect), commit=swapping)
    assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"
    assert _blocked(runtime, targets, ident) and len(wg.pending_project_actions(runtime, targets)) == 1
    _set_digest(project, binding, binding.intent_digest)                                     # control: once the project's row is the registered one it is cleared
    assert wg.reconcile_project_action(runtime, original=pending, identity=ident).outcome == "APPLIED"


@pytest.mark.parametrize("bad", BAD)
def test_never_armed_registration_with_a_pending_row_lacking_the_digest_is_not_withdrawn(tmp_path, bad):
    runtime, project, effect, ident, day, key = _setup(tmp_path)
    assert _run_child(str(runtime), str(project.path), day, key, "P-A", str(effect), "project_registered") == 83
    second = _generation(runtime, day, "s2", begin=False)
    ident2 = wg.WriterIdentity(lane=day, run_key=second)
    binding = _binding(day, key, "P-A")
    pending = wg.pending_project_actions(runtime, binding.targets)
    assert len(pending) == 1 and pending[0].state == "REGISTERED"
    project.stopped(pending[0].binding.attempt_id)
    _set_digest(project, pending[0].binding, bad)
    calls = []
    with pytest.raises(wg.GuardRefused) as refused:
        wg.reconcile_project_action(runtime, original=pending[0], identity=ident2, commit=lambda v: calls.append(v))
    assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN" and calls == []
    assert _blocked(runtime, list(binding.targets), ident2) and not effect.exists()
    _set_digest(project, pending[0].binding, pending[0].binding.intent_digest)             # control: the project closes its own row, then it is withdrawn
    verdict = wg.reconcile_project_action(runtime, original=pending[0], identity=ident2, commit=lambda v: project.commit(pending[0].binding, v.outcome, v.evidence_ref))
    assert verdict.outcome == "NOT_APPLIED" and wg.pending_project_actions(runtime, binding.targets) == [] and not effect.exists()


def _journal_child(runtime, db, day, key, effect, journal):
    from pathlib import Path
    wg.install_host_authority(type("Host", (), {"verify": lambda self, identity, targets: None})())
    wg.install_project_ledger(FileProject(db))
    project, effect, binding = FileProject(db), Path(effect), _binding(day, key, "P-A")
    ident = wg.WriterIdentity(lane=day, run_key=key)
    with wg.guarded(Path(runtime), binding.targets, action="outer", identity=ident, journal=journal) as guard:
        with wg.project_action(Path(runtime), binding=binding, identity=ident) as ticket:
            project.register(binding)
            ticket.confirm_registered()
            if journal:
                guard.expect_append(effect, LINE)
            with effect.open("ab") as stream:
                stream.write(LINE)
                stream.flush()
                os.fsync(stream.fileno())
            os._exit(83)                                                                      # died after the effect, before the project committed


@pytest.mark.parametrize("journal", [True, False])
def test_outer_guarded_journal_value_changes_only_who_judges_the_file_effects_never_the_project_pending(tmp_path, journal):
    """``journal=True`` (default; use it when the effect is a local file): the shared journal also keeps the expected landing, so recovery closes the
    shared sub-action from the file read-back. ``journal=False``: lock/generation/host checks only, the caller's own ledger judges the effect; the project
    registration, confirmation, pending state and read-only recovery are journal-flag independent."""
    runtime, project, effect, ident, day, key = _setup(tmp_path)
    binding = _binding(day, key, "P-A")
    process = CTX.Process(target=_journal_child, args=(str(runtime), project.path, day, key, str(effect), journal))
    process.start()
    process.join(60)
    assert process.exitcode == 83
    pending = wg.pending_project_actions(runtime, binding.targets)
    assert [p.state for p in pending] == ["ARMED"] and bool(wg.pending_intents(runtime, binding.targets[0])) == journal
    second = _generation(runtime, day, "s2", begin=False)
    ident2 = wg.WriterIdentity(lane=day, run_key=second)
    project.stopped(binding.attempt_id)
    assert _blocked(runtime, list(binding.targets), ident2)
    verdict = _recover(runtime, project, ident2, pending[0], effect)
    assert verdict.outcome == "APPLIED" and (len(verdict.settled_sub_actions) == len(binding.targets)) == journal
    assert wg.pending_project_actions(runtime, binding.targets) == [] and wg.pending_intents(runtime, binding.targets[0]) == [] and _count(effect) == 1


def _unconfirmed_child(runtime, db, day, key, effect, name, how):
    """One entry (own process, so a later recovery sees a genuinely stopped original) whose ticket is never confirmed: ``name`` = what the project's row
    looks like when confirm_registered() refuses (``None`` = the project has no row); ``how`` = swallow the refusal (normal exit) or let it propagate."""
    from pathlib import Path
    wg.install_host_authority(type("Host", (), {"verify": lambda self, identity, targets: None})())
    project = FileProject(db)
    wg.install_project_ledger(project)
    runtime, effect, binding = Path(runtime), Path(effect), _binding(day, key, "P-A")
    ident = wg.WriterIdentity(lane=day, run_key=key)
    try:
        with wg.guarded(runtime, binding.targets, action="u", identity=ident) as guard:
            with wg.project_action(runtime, binding=binding, identity=ident) as ticket:
                if name is not None:
                    _CASES[name](project, binding)
                try:
                    ticket.confirm_registered()
                except wg.GuardRefused as refused:
                    assert refused.code == "PROJECT_INTENT_NOT_REGISTERED"
                    if how == "raise":
                        raise                                                                 # an abnormal exit of the unconfirmed ticket
                else:
                    guard.expect_append(effect, LINE)                                        # only reached when the row was acceptable
                    effect.write_bytes(LINE)                                                 # (normal: the refusal is swallowed and the blocks exit cleanly)
    except wg.GuardRefused:
        os._exit(7)
    os._exit(0)


def _unconfirmed_exit(runtime, project, day, key, effect, name, how):
    process = CTX.Process(target=_unconfirmed_child, args=(str(runtime), project.path, day, key, str(effect), name, how))
    process.start()
    process.join(60)
    assert process.exitcode == (0 if how == "normal" else 7)


def _finals(runtime, target):
    return [e for e in wg.read_journal(runtime, target) if e.get("event") == "project_final"]


_CASES = {
    "same-generation-applied": lambda p, b: (p.register(b), p.commit(b, "APPLIED", "evidence-1")),
    "same-generation-not-applied": lambda p, b: (p.register(b), p.commit(b, "NOT_APPLIED", "never-armed-by-project")),
    "other-generation-pending": lambda p, b: p.register(wg.ProjectBinding.make(**{**b.as_dict(), "attempt_id": "attempt-other"})),
    "other-generation-applied": lambda p, b: (p.register(wg.ProjectBinding.make(**{**b.as_dict(), "attempt_id": "attempt-other"})),
                                              p.commit(wg.ProjectBinding.make(**{**b.as_dict(), "attempt_id": "attempt-other"}), "APPLIED", "evidence-1")),
    "applied-digest-missing": lambda p, b: (p.register(b), p.commit(b, "APPLIED", "evidence-1"), _set_digest(p, b, "")),
    "applied-digest-wrong": lambda p, b: (p.register(b), p.commit(b, "APPLIED", "evidence-1"), _set_digest(p, b, "0" * 64)),
    "applied-no-evidence": lambda p, b: (p.register(b), p.commit(b, "APPLIED", "")),
    "pending-digest-missing": lambda p, b: (p.register(b), _set_digest(p, b, "")),
}


@pytest.mark.parametrize("how", ["normal", "raise"])
@pytest.mark.parametrize("name", list(_CASES))
def test_an_unconfirmed_exit_never_writes_not_applied_over_an_existing_project_row(tmp_path, name, how):
    runtime, project, effect, ident, day, key = _setup(tmp_path)
    binding = _binding(day, key, "P-A")
    _unconfirmed_exit(runtime, project, day, key, effect, name, how)
    pending = wg.pending_project_actions(runtime, binding.targets)
    assert [p.state for p in pending] == ["REGISTERED"], name                                # still pending, not withdrawn
    assert all(_finals(runtime, t) == [] for t in binding.targets)                          # nothing written as "not applied"
    assert not effect.exists()                                                               # no effect could be emitted
    second = _generation(runtime, day, "s2", begin=False)
    ident2 = wg.WriterIdentity(lane=day, run_key=second)
    assert _blocked(runtime, list(binding.targets), ident2)                                 # and the next generation / another entry is stopped by it
    row_before = project.read_row(binding.period, binding.action_key)
    project.stopped(binding.attempt_id)                                                      # recovery strictly reads the existing row: it can only clear what is consistent
    consistent = name == "same-generation-not-applied"                                      # the only legal terminal of a never-confirmed registration
    if consistent:
        verdict = wg.reconcile_project_action(runtime, original=pending[0], identity=ident2)
        assert verdict.outcome == "NOT_APPLIED" and wg.pending_project_actions(runtime, binding.targets) == []
        assert project.read_row(binding.period, binding.action_key) == row_before
    else:
        with pytest.raises(wg.GuardRefused) as refused:
            wg.reconcile_project_action(runtime, original=pending[0], identity=ident2, readback=_readback(effect), commit=lambda v: None)
        assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"
        assert [p.state for p in wg.pending_project_actions(runtime, binding.targets)] == ["REGISTERED"] and not effect.exists()


@pytest.mark.parametrize("how", ["normal", "raise"])
def test_unconfirmed_exit_with_no_project_row_is_withdrawn_and_the_real_action_runs_exactly_once_afterwards(tmp_path, how):
    runtime, project, effect, ident, day, key = _setup(tmp_path)
    binding = _binding(day, key, "P-A")
    _unconfirmed_exit(runtime, project, day, key, effect, None, how)                           # trusted read-back: the project has no row at all
    assert wg.pending_project_actions(runtime, binding.targets) == [] and not effect.exists()
    assert [f["basis"] for f in _finals(runtime, binding.targets[0])] == ["NEVER_ARMED"]
    done = perform(runtime, project, ident, binding, effect)                                  # the same action may be registered again and runs once
    assert done.outcome == "APPLIED" and _count(effect) == 1
    again = perform(runtime, project, ident, binding, effect)
    assert again.outcome == "APPLIED" and _count(effect) == 1                                 # a settled action returns its result, no second effect


def test_a_failing_row_read_keeps_the_unconfirmed_action_pending(tmp_path):
    runtime, project, effect, ident, day, key = _setup(tmp_path)
    binding = _binding(day, key, "P-A")

    class Broken(FileProject):
        def read_row(self, period, action_key):
            raise OSError("project ledger unreachable")

    wg.install_project_ledger(Broken(project.path))
    with pytest.raises(OSError):
        with wg.guarded(runtime, binding.targets, action="a", identity=ident):
            with wg.project_action(runtime, binding=binding, identity=ident) as ticket:
                ticket.confirm_registered()
    wg.install_project_ledger(project)
    assert [p.state for p in wg.pending_project_actions(runtime, binding.targets)] == ["REGISTERED"] and not effect.exists()


# --- recovery of a never-confirmed registration, commit drift, and an old query whose scope has grown ------------------------------------------------------

def _registered_only(tmp_path, day="2026-12-22"):
    """A real child died after the project registered its row but before the shared side confirmed it: REGISTERED, no effect."""
    runtime, project, effect, ident, day, key = _setup(tmp_path, day)
    assert _run_child(str(runtime), project.path, day, key, "P-A", str(effect), "project_registered") == 83
    second = _generation(runtime, day, "s2", begin=False)
    ident2 = wg.WriterIdentity(lane=day, run_key=second)
    binding = _binding(day, key, "P-A")
    pending = wg.pending_project_actions(runtime, binding.targets)
    assert len(pending) == 1 and pending[0].state == "REGISTERED" and not effect.exists()
    project.stopped(binding.attempt_id)
    return runtime, project, effect, ident2, pending[0], binding


def _next_day_key_writes(runtime, project, ident, effect):
    """Would a new key of the next day produce an effect? (it must be stopped by the unresolved action)"""
    try:
        perform(runtime, project, ident, _binding("2026-12-23", ident.run_key, "P-A", action="next", period="2026-12-23"), effect)
    except wg.GuardRefused as refused:
        return refused.code
    return "wrote"


@pytest.mark.parametrize("text", ["contradicts-no-arm", "x", "effect-sha:0000"])
def test_a_never_confirmed_registration_is_not_cleared_by_a_non_empty_applied_text(tmp_path, text):
    runtime, project, effect, ident, pending, binding = _registered_only(tmp_path)
    project.commit(binding, "APPLIED", text)
    for readback in (None, lambda now: ("APPLIED", "another-evidence"), lambda now: ("NOT_APPLIED", text), lambda now: ("UNKNOWN", text)):
        with pytest.raises(wg.GuardRefused) as refused:
            wg.reconcile_project_action(runtime, original=pending, identity=ident, readback=readback, commit=lambda v: None)
        assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"
        assert [p.state for p in wg.pending_project_actions(runtime, binding.targets)] == ["REGISTERED"] and not effect.exists()
        assert project.read_row(binding.period, binding.action_key).evidence == text                # the project's evidence is never replaced
    assert _next_day_key_writes(runtime, project, ident, effect) == "ORIGINAL_EFFECT_UNKNOWN" and not effect.exists()
    # the legal transition: a trusted read-back of the original effect that gives the very evidence the project persisted
    verdict = wg.reconcile_project_action(runtime, original=pending, identity=ident, readback=lambda now: ("APPLIED", text))
    assert verdict.outcome == "APPLIED" and verdict.evidence_ref == text and wg.pending_project_actions(runtime, binding.targets) == []


def test_a_never_confirmed_registration_with_no_row_and_no_effect_is_withdrawn_once_and_the_action_then_runs_once(tmp_path):
    runtime, project, effect, ident, pending, binding = _registered_only(tmp_path)
    with project._db() as db:
        db.execute("delete from rows")                                                          # the trusted read-back finds no row at all
    verdict = wg.reconcile_project_action(runtime, original=pending, identity=ident)
    assert verdict.outcome == "NOT_APPLIED" and wg.pending_project_actions(runtime, binding.targets) == [] and not effect.exists()
    again = wg.reconcile_project_action(runtime, original=pending, identity=ident)               # a repeated recovery is harmless
    assert again.outcome == "NOT_APPLIED" and not effect.exists()
    done = perform(runtime, project, ident, _binding("2026-12-22", ident.run_key, "P-A"), effect)   # the same action, registered again by the next generation, runs once
    assert done.outcome == "APPLIED" and _count(effect) == 1


@pytest.mark.parametrize("kind", ["digest", "generation", "evidence", "outcome", "dbfail"])
def test_drift_between_the_reads_around_the_commit_stays_pending_and_never_replaces_the_evidence(tmp_path, kind):
    runtime, project, effect, ident, pending, first = _armed_pending(tmp_path)
    binding, targets = pending.binding, list(pending.binding.targets)
    project.stopped(binding.attempt_id)
    real = project.read_row
    calls = {"n": 0}

    def drifting(period, action_key):
        calls["n"] += 1
        row = real(period, action_key)
        if kind == "dbfail" and calls["n"] == 2:
            raise sqlite3.OperationalError("simulated")
        if calls["n"] == 2 and row is not None:                                                   # the read after the project's commit
            import dataclasses
            return dataclasses.replace(row, **{"digest": {"intent_digest": "f" * 64}, "generation": {"attempt_id": "foreign"},
                                              "evidence": {"evidence": "foreign"}, "outcome": {"outcome": "NOT_APPLIED"}}.get(kind, {}))
        return row

    project.read_row = drifting
    try:
        with pytest.raises((wg.GuardRefused, sqlite3.OperationalError)):
            _recover(runtime, project, ident, pending, effect)
    finally:
        project.read_row = real
    assert len(wg.pending_project_actions(runtime, targets)) == 1 and _count(effect) == 1
    assert _blocked(runtime, targets, ident) and _next_day_key_writes(runtime, project, ident, effect) == "ORIGINAL_EFFECT_UNKNOWN" and _count(effect) == 1
    # a second recovery: whatever the project persisted, the result and evidence it was asked to commit are the only ones accepted
    row = real(binding.period, binding.action_key)
    if row.outcome != "PENDING":
        assert (row.outcome, row.evidence) == ("APPLIED", row.evidence)
    again = _recover(runtime, project, ident, pending, effect)
    assert again.outcome == "APPLIED" and wg.pending_project_actions(runtime, targets) == [] and _count(effect) == 1


def test_a_later_recovery_does_not_accept_other_persisted_evidence_than_the_one_it_asked_the_project_to_commit(tmp_path):
    runtime, project, effect, ident, pending, first = _armed_pending(tmp_path)
    binding, targets = pending.binding, list(pending.binding.targets)
    project.stopped(binding.attempt_id)
    with pytest.raises(wg.GuardRefused):                                                           # the project persists other evidence than the verdict's
        wg.reconcile_project_action(runtime, original=pending, identity=ident, readback=_readback(effect),
                                    commit=lambda v: project.commit(binding, v.outcome, "different-evidence"))
    for _ in range(2):                                                                             # recovered again and again: the persisted row is not taken over
        with pytest.raises(wg.GuardRefused) as refused:
            wg.reconcile_project_action(runtime, original=pending, identity=ident)
        assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"
    assert len(wg.pending_project_actions(runtime, targets)) == 1 and project.read_row(binding.period, binding.action_key).evidence == "different-evidence"
    project.commit(binding, "APPLIED", _readback(effect)(None)[1])                                 # the project corrects its row to the evidence it was asked to commit
    assert wg.reconcile_project_action(runtime, original=pending, identity=ident).outcome == "APPLIED"
    assert wg.pending_project_actions(runtime, targets) == [] and _count(effect) == 1


EXTRA = wg.target_key("case", "P-A-extra")


def _scoped_child(runtime, db, day, key, effect):
    from pathlib import Path
    wg.install_host_authority(type("Host", (), {"verify": lambda self, identity, targets: None})())
    project = FileProject(db)
    wg.install_project_ledger(project)
    runtime, effect, binding = Path(runtime), Path(effect), _binding(day, key, "P-A")
    ident = wg.WriterIdentity(lane=day, run_key=key)
    with wg.guarded(runtime, binding.targets, action="outer", identity=ident):
        with wg.project_action(runtime, binding=binding, identity=ident) as ticket:
            project.register(binding)
            ticket.confirm_registered()
            with wg.guarded(runtime, [EXTRA], action="extra", identity=ident) as sub:           # the scope grows after the query below was taken
                sub.expect_append(effect, LINE)
                with effect.open("ab") as stream:
                    stream.write(LINE)
                    stream.flush()
                    os.fsync(stream.fileno())
            os._exit(83)


def test_an_old_query_is_widened_to_the_latest_whole_scope_under_the_locks_before_anything_is_committed_or_cleared(tmp_path):
    runtime, project, effect, ident, day, key = _setup(tmp_path)
    binding = _binding(day, key, "P-A")
    # the old query: taken while the action was only registered (scope = its two targets)
    with wg.guarded(runtime, binding.targets, action="seed", identity=ident):
        pass
    seed = CTX.Process(target=_scoped_child, args=(str(runtime), project.path, day, key, str(effect)))
    seed.start()
    seed.join(60)
    assert seed.exitcode == 83
    fresh = wg.pending_project_actions(runtime, binding.targets)[0]
    assert EXTRA in fresh.scope
    old = wg.PendingProjectAction(fresh.binding, fresh.state, (), tuple(binding.targets), fresh.writer, fresh.at, fresh.intent)   # what an earlier query saw
    second = _generation(runtime, day, "s2", begin=False)
    ident2 = wg.WriterIdentity(lane=day, run_key=second)
    project.stopped(binding.attempt_id)
    seen = {}

    def readback(now):
        seen["held"] = wg.holds(EXTRA) and all(wg.holds(t) for t in binding.targets)             # every target of the latest scope is locked while reading
        import concurrent.futures as cf
        def contender():
            try:
                with wg.guarded(runtime, [EXTRA], action="peer", identity=ident2, journal=False, wait=0):
                    return "acquired"
            except wg.GuardRefused as refused:
                return refused.code
        with cf.ThreadPoolExecutor(1) as pool:
            seen["peer"] = pool.submit(contender).result()
        return _readback(effect)(now)

    def commit(verdict):
        seen["commit_held"] = wg.holds(EXTRA)
        project.commit(binding, verdict.outcome, verdict.evidence_ref)

    verdict = wg.reconcile_project_action(runtime, original=old, identity=ident2, readback=readback, commit=commit)
    assert verdict.outcome == "APPLIED" and seen["held"] and seen["commit_held"] and seen["peer"] == "TARGET_BUSY"
    assert wg.pending_project_actions(runtime, [EXTRA, *binding.targets]) == [] and _count(effect) == 1
    assert wg.pending_intents(runtime, EXTRA) == [] and wg.pending_intents(runtime, binding.targets[0]) == []     # the sub and main accounts were closed under the locks


@pytest.mark.parametrize("kind", ["digest", "generation", "evidence", "commit-diff", "outcome"])
def test_a_never_confirmed_registration_closed_by_the_project_is_checked_at_the_read_after_its_commit(tmp_path, kind):
    runtime, project, effect, ident, pending, binding = _registered_only(tmp_path)
    real = project.read_row
    calls = {"n": 0}

    def drifting(period, action_key):
        import dataclasses
        calls["n"] += 1
        row = real(period, action_key)
        if calls["n"] == 2 and row is not None:                                                   # the read right after the project's commit
            return dataclasses.replace(row, **{"digest": {"intent_digest": "f" * 64}, "generation": {"attempt_id": "foreign"},
                                              "evidence": {"evidence": "foreign"}, "outcome": {"outcome": "APPLIED"}}.get(kind, {}))
        return row

    def commit(verdict):
        project.commit(binding, verdict.outcome, "different" if kind == "commit-diff" else verdict.evidence_ref)

    project.read_row = drifting
    try:
        with pytest.raises(wg.GuardRefused) as refused:
            wg.reconcile_project_action(runtime, original=pending, identity=ident, commit=commit)
    finally:
        project.read_row = real
    assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"
    assert [p.state for p in wg.pending_project_actions(runtime, binding.targets)] == ["REGISTERED"] and not effect.exists()
    assert _next_day_key_writes(runtime, project, ident, effect) == "ORIGINAL_EFFECT_UNKNOWN" and not effect.exists()

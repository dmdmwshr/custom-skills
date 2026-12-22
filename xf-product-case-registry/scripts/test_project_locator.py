"""Controlled read-only locator for a project action whose shared side is already closed while the project has not (or no longer) confirmed it.

Real new processes, two rounds, no pre-existing pending object: the locator reads the journals under the locks, from the project's persisted binding, and
the project restores / confirms its own row from it. The original effect stays exactly one; a new action then adds exactly one more.
"""

from __future__ import annotations

import json
import os
import shutil

import pytest

import scripts.write_guard as wg
from scripts.test_project_action import (CTX, FileProject, LINE, _binding, _count, _generation, _ledger_reset, _run_child, perform)  # noqa: F401


def _lose_project_row(project):
    with project._db() as db:
        db.execute("delete from rows")


def _restore_row(project, settled):
    row = settled.project_row()
    if row is None:
        return
    with project._db() as db:
        db.execute("insert or replace into rows values(?,?,?,?,?,?)", (row.period, row.action_key, row.attempt_id, row.outcome, row.evidence, row.intent_digest))


def _setup(tmp_path, day):
    runtime, db, effect = tmp_path / "运行记录", tmp_path / "project.sqlite", tmp_path / "effect.txt"
    project = FileProject(db)
    wg.install_project_ledger(project)
    key = _generation(runtime, day, "s1")
    return runtime, project, effect, key


@pytest.mark.parametrize("round_", [1, 2])
def test_a_settled_shared_side_is_located_from_the_projects_persisted_binding_and_confirmed_without_rerunning_the_action(tmp_path, round_):
    day, nextday = ("2026-12-22", "2026-12-23") if round_ == 1 else ("2026-12-28", "2026-12-29")
    runtime, project, effect, key = _setup(tmp_path, day)
    assert _run_child(str(runtime), project.path, day, key, "P-A", str(effect), "none") == 0     # a real process ran the action: shared and project both settled
    assert _count(effect) == 1
    binding = _binding(day, key, "P-A")
    _lose_project_row(project)                                                                  # the project's side is gone / was never confirmed
    second = _generation(runtime, nextday, "s3")                                                # a brand new process-side generation of another day: no pending object exists
    ident = wg.WriterIdentity(lane=nextday, run_key=second)
    assert wg.pending_project_actions(runtime, binding.targets) == [] and wg.all_pending_project_actions(runtime) == []
    settled = wg.locate_settled_project_action(runtime, binding=binding, identity=ident)
    assert (settled.outcome, settled.evidence_ref, settled.armed, settled.unclosed) == ("APPLIED", "evidence-1", True, ())
    assert settled.binding == binding and settled.committed_row["attempt_id"] == binding.attempt_id and settled.scope[:2] == binding.targets
    for _ in range(2):                                                                          # repeated confirmation: the effect is never produced again
        _restore_row(project, settled)
        again = wg.locate_settled_project_action(runtime, binding=binding, identity=ident)
        assert again == settled
        assert perform(runtime, project, ident, _binding(nextday, second, "P-A", period=binding.period), effect).outcome == "APPLIED"
        assert _count(effect) == 1
    assert project.read_row(binding.period, binding.action_key).evidence == "evidence-1"
    fresh = perform(runtime, project, ident, _binding(nextday, second, "P-A", action="claim-2", period=binding.period), effect)    # both sides agree: a new action adds exactly one
    assert fresh.outcome == "APPLIED" and _count(effect) == 2


def test_a_never_armed_withdrawal_has_no_project_row_to_confirm(tmp_path):
    day = "2026-12-22"
    runtime, project, effect, key = _setup(tmp_path, day)
    ident = wg.WriterIdentity(lane=day, run_key=key)
    binding = _binding(day, key, "P-A")
    with pytest.raises(wg.GuardRefused):
        with wg.guarded(runtime, binding.targets, action="a", identity=ident):
            with wg.project_action(runtime, binding=binding, identity=ident) as ticket:
                ticket.confirm_registered()                                                      # the project has no row: withdrawn on exit
    settled = wg.locate_settled_project_action(runtime, binding=binding, identity=ident)
    assert (settled.outcome, settled.basis, settled.armed, settled.committed_row, settled.project_row()) == ("NOT_APPLIED", "NEVER_ARMED", False, None, None)
    assert not effect.exists()


def test_the_locator_refuses_everything_that_is_not_exactly_a_closed_action_of_this_root_for_an_authorised_recoverer(tmp_path):
    day = "2026-12-22"
    runtime, project, effect, key = _setup(tmp_path, day)
    binding = _binding(day, key, "P-A")
    ident = wg.WriterIdentity(lane=day, run_key=key)

    def code(**kwargs):
        with pytest.raises(wg.GuardRefused) as refused:
            wg.locate_settled_project_action(kwargs.pop("root", runtime), **kwargs)
        return refused.value.code

    assert code(binding=binding, identity=ident) == "EXACT_ORIGINAL_INTENT_NOT_FOUND"            # never registered
    assert _run_child(str(runtime), project.path, day, key, "P-A", str(effect), "armed") == 83    # a real process died armed: still pending, not closed
    second = _generation(runtime, day, "s2", begin=False)
    ident2 = wg.WriterIdentity(lane=day, run_key=second)
    assert code(binding=binding, identity=ident2) == "PROJECT_ACTION_PENDING"
    project.stopped(binding.attempt_id)
    project.commit(binding, "APPLIED", "e") if project.read_row(binding.period, binding.action_key) else None
    verdict = wg.reconcile_project_action(runtime, original=wg.pending_project_actions(runtime, binding.targets)[0], identity=ident2,
                                          readback=lambda now: ("APPLIED", "e"), commit=lambda v: None)
    assert verdict.outcome == "APPLIED"                                                          # (the project row was committed above; the reconcile closed the shared side)
    good = wg.locate_settled_project_action(runtime, binding=binding, identity=ident2)
    assert good.outcome == "APPLIED"
    # who may ask
    for who, expected in ((None, "WRITER_IDENTITY_UNKNOWN"), (wg.WriterIdentity(actor="somebody"), "WRITER_IDENTITY_UNKNOWN"),
                          (wg.WriterIdentity(lane=day, run_key=key), "STALE_GENERATION")):
        assert code(binding=binding, identity=who) == expected
    # another binding for the same key (digest, targets, attempt, run key, lane) is not the registered one: no hand-made object opens it
    for changed in ({"intent_digest": "b" * 64}, {"attempt_id": "attempt-other"}, {"targets": [*binding.targets, "case:other"]}, {"run_key": "other-key"}):
        assert code(binding=wg.ProjectBinding.make(**{**binding.as_dict(), **changed}), identity=ident2) in ("PROJECT_DIGEST_MISMATCH", "STALE_GENERATION", "WRITER_IDENTITY_MISMATCH")
    # another data root: the same journals copied elsewhere are not the registration of that root
    other = tmp_path / "other" / "运行记录"
    shutil.copytree(runtime / "写入保护", other / "写入保护")
    _generation(other, day, "s9")
    assert code(root=other, binding=binding, identity=wg.WriterIdentity(lane=day, run_key=_generation(other, day, "s10", begin=False))) in ("PROJECT_ROOT_MISMATCH", "EXACT_ORIGINAL_INTENT_NOT_FOUND")
    # a conflicting registration of the same key in another target's journal: more than one answer
    conflicting = dict(binding.as_dict(), intent_digest="c" * 64)
    wg._append(runtime, binding.targets[1], {"pkey": binding.key, "event": "project_intent", "binding": conflicting, "root": str(runtime.resolve()), "writer": "x", "at": "now"})
    assert code(binding=binding, identity=ident2) == "ORIGINAL_EFFECT_UNKNOWN"


def test_a_crashed_settle_that_left_the_final_in_only_some_journals_is_reported_and_completed_by_a_reconcile(tmp_path):
    day = "2026-12-22"
    runtime, project, effect, key = _setup(tmp_path, day)
    assert _run_child(str(runtime), project.path, day, key, "P-A", str(effect), "none") == 0
    binding = _binding(day, key, "P-A")
    # a crash between the journals: remove the final of the second target only
    path = wg._journal_path(runtime, binding.targets[1])
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if '"project_final"' not in line]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    second = _generation(runtime, day, "s2", begin=False)
    ident = wg.WriterIdentity(lane=day, run_key=second)
    settled = wg.locate_settled_project_action(runtime, binding=binding, identity=ident)
    assert settled.unclosed == (binding.targets[1],) and settled.outcome == "APPLIED"
    original = wg.PendingProjectAction(binding, "ARMED", (), tuple(binding.targets), settled.writer, settled.registered_at, {})
    wg.reconcile_project_action(runtime, original=original, identity=ident)                      # idempotent completion of the closed action
    assert wg.locate_settled_project_action(runtime, binding=binding, identity=ident).unclosed == () and _count(effect) == 1

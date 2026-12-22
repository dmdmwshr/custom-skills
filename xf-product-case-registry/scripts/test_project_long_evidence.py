"""Whole-evidence chain of a project action: the evidence the project stored is kept, located, re-read and compared exactly (no 500-character cut).

Real project entry (``project_action`` / ``settle``) with a SQLite stand-in for the project's ``t07_actions``; the writer dies with exit 86 right after the shared
side closed; a brand new process (no cache, no pre-existing object) locates it from the project's persisted binding. The business effect stays exactly one and a
legitimate new action adds exactly one. Old records that may be 500-character cuts of an unverified original stay pending.
"""

from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path

import pytest

import scripts.write_guard as wg
from scripts.test_project_action import CTX, FileProject, LINE, _binding, _count, _generation, _ledger_reset  # noqa: F401

CJK = "证据：人工核对原件与回读一致，" * 40
TEXTS = {
    "short-31": "e" * 31,
    "ascii-499": "a" * 499,
    "ascii-500": "b" * 500,
    "ascii-501": "c" * 501,
    "ascii-531": "d" * 531,
    "multibyte-531": (CJK + "🧾" * 100)[:531],
    "multibyte-long": (CJK * 6)[:3000],
    "edge-whitespace": "  " + "w" * 530 + "  ",
}


def _settle_child(runtime, db, day, key, effect, evidence, exit_code):
    wg.install_host_authority(type("Host", (), {"verify": lambda self, identity, targets: None})())
    project = FileProject(db)
    wg.install_project_ledger(project)
    runtime, effect, binding = Path(runtime), Path(effect), _binding(day, key, "P-A")
    ident = wg.WriterIdentity(lane=day, run_key=key)
    with wg.guarded(runtime, binding.targets, action="do", identity=ident) as guard:
        with wg.project_action(runtime, binding=binding, identity=ident) as ticket:
            project.register(binding)
            ticket.confirm_registered()
            guard.expect_append(effect, LINE)
            with effect.open("ab") as stream:
                stream.write(LINE)
                stream.flush()
                os.fsync(stream.fileno())
            project.commit(binding, "APPLIED", evidence)
            ticket.settle("APPLIED", evidence)
    if exit_code:
        os._exit(exit_code)                                                               # the shared side is closed; the process dies before anything else


def _locate_child(runtime, db, day, key, out):
    wg.install_host_authority(type("Host", (), {"verify": lambda self, identity, targets: None})())
    wg.install_project_ledger(FileProject(db))
    binding = _binding(day, key, "P-A")                                                  # the project's persisted seven-field binding (rebuilt, not cached)
    ident = wg.WriterIdentity(lane=out[2], run_key=out[1])
    try:
        settled = wg.locate_settled_project_action(Path(runtime), binding=binding, identity=ident)
        row = settled.project_row()
        result = {"outcome": settled.outcome, "evidence": settled.evidence_ref, "row": [row.period, row.action_key, row.attempt_id, row.outcome, row.evidence, row.intent_digest]}
    except wg.GuardRefused as refused:
        result = {"refused": refused.code}
    Path(out[0]).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


def _run(target, *args):
    process = CTX.Process(target=target, args=args)
    process.start()
    process.join(60)
    return process.exitcode


def _locate_fresh(runtime, project, day, binding_key, next_key, tmp_path, tag, next_lane):
    out = tmp_path / f"located-{tag}.json"
    assert _run(_locate_child, str(runtime), project.path, day, binding_key, (str(out), next_key, next_lane)) == 0
    return json.loads(out.read_text(encoding="utf-8"))


def _prepare(tmp_path, day="2026-12-22"):
    tmp_path.mkdir(parents=True, exist_ok=True)
    runtime, db, effect = tmp_path / "运行记录", tmp_path / "project.sqlite", tmp_path / "effect.txt"
    project = FileProject(db)
    wg.install_project_ledger(project)
    key = _generation(runtime, day, "s1")
    return runtime, project, effect, key


def _row_list(row):
    return [row.period, row.action_key, row.attempt_id, row.outcome, row.evidence, row.intent_digest]


@pytest.mark.parametrize("round_", [1, 2])
@pytest.mark.parametrize("name", list(TEXTS))
def test_the_whole_evidence_is_located_by_a_new_process_and_confirms_the_projects_row_exactly(tmp_path, name, round_):
    day, nextday = ("2026-12-22", "2026-12-23") if round_ == 1 else ("2026-12-28", "2026-12-29")
    evidence = TEXTS[name]
    runtime, project, effect, key = _prepare(tmp_path, day)
    assert _run(_settle_child, str(runtime), project.path, day, key, str(effect), evidence, 86) == 86
    assert _count(effect) == 1
    binding = _binding(day, key, "P-A")
    original_row = project.read_row(binding.period, binding.action_key)
    assert original_row.evidence == evidence                                                  # the project's own row, byte for byte
    assert wg.pending_project_actions(runtime, binding.targets) == []                         # no pending object exists
    second = _generation(runtime, nextday, "s3")
    first = _locate_fresh(runtime, project, day, key, second, tmp_path, "1", nextday)
    assert first["evidence"] == evidence and first["row"] == _row_list(original_row)         # exact: the 531 / multibyte / edge-space text is whole
    with project._db() as db:                                                                # the project's side lost / never confirmed
        db.execute("delete from rows")
    repeat = _locate_fresh(runtime, project, day, key, second, tmp_path, "2", nextday)                # repeatable, again from nothing cached
    assert repeat == first
    for _ in range(2):                                                                        # the project confirms from the located row: exactly one row each time
        with project._db() as db:
            db.execute("insert or replace into rows values(?,?,?,?,?,?)", tuple(repeat["row"]))
        assert _row_list(project.read_row(binding.period, binding.action_key)) == _row_list(original_row)
        with project._db() as db:
            assert db.execute("select count(*) from rows").fetchone()[0] == 1
        assert _count(effect) == 1                                                            # the business effect is never replayed
    ident = wg.WriterIdentity(lane=nextday, run_key=second)
    again = wg.locate_settled_project_action(runtime, binding=binding, identity=ident)
    assert again.evidence_ref == evidence
    with wg.guarded(runtime, _binding(nextday, second, "P-A", action="claim-2", period=binding.period).targets, action="n", identity=ident) as guard:
        nb = _binding(nextday, second, "P-A", action="claim-2", period=binding.period)
        with wg.project_action(runtime, binding=nb, identity=ident) as ticket:
            project.register(nb)
            ticket.confirm_registered()
            guard.expect_append(effect, LINE)
            with effect.open("ab") as stream:
                stream.write(LINE)
            project.commit(nb, "APPLIED", evidence)
            ticket.settle("APPLIED", evidence)
    assert _count(effect) == 2                                                                # a legitimate new action adds exactly one


def test_a_reconcile_hands_the_project_the_whole_evidence_and_accepts_only_that_whole_text(tmp_path):
    runtime, project, effect, key = _prepare(tmp_path)
    day = "2026-12-22"
    evidence = TEXTS["multibyte-531"]
    assert _run(_settle_child, str(runtime), project.path, day, key, str(effect), evidence, 0) == 0
    binding = _binding(day, key, "P-A")
    # a pending (ARMED) action whose recovery reads back the long evidence: the commit attempt and the final keep it whole
    runtime2, project2, effect2, key2 = _prepare(tmp_path / "second")
    child = CTX.Process(target=_armed_child, args=(str(runtime2), project2.path, day, key2, str(effect2)))
    child.start()
    child.join(60)
    assert child.exitcode == 83
    ident = wg.WriterIdentity(lane=day, run_key=_generation(runtime2, day, "s2", begin=False))
    b2 = _binding(day, key2, "P-A")
    project2.stopped(b2.attempt_id)
    pending = wg.pending_project_actions(runtime2, b2.targets)[0]
    seen = {}

    def commit(verdict):
        seen["evidence"] = verdict.evidence_ref
        project2.commit(b2, verdict.outcome, verdict.evidence_ref[:500])                           # a project that keeps only 500 characters must not be accepted
    with pytest.raises(wg.GuardRefused) as refused:
        wg.reconcile_project_action(runtime2, original=pending, identity=ident, readback=lambda now: ("APPLIED", evidence), commit=commit)
    assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN" and seen["evidence"] == evidence
    assert len(wg.pending_project_actions(runtime2, b2.targets)) == 1
    project2.commit(b2, "APPLIED", evidence)                                                      # the project corrects its row to the whole text
    assert wg.reconcile_project_action(runtime2, original=pending, identity=ident).outcome == "APPLIED"
    assert wg.locate_settled_project_action(runtime2, binding=b2, identity=ident).evidence_ref == evidence


def _armed_child(runtime, db, day, key, effect):
    wg.install_host_authority(type("Host", (), {"verify": lambda self, identity, targets: None})())
    project = FileProject(db)
    wg.install_project_ledger(project)
    runtime, effect, binding = Path(runtime), Path(effect), _binding(day, key, "P-A")
    ident = wg.WriterIdentity(lane=day, run_key=key)
    with wg.guarded(runtime, binding.targets, action="do", identity=ident) as guard:
        with wg.project_action(runtime, binding=binding, identity=ident) as ticket:
            project.register(binding)
            ticket.confirm_registered()
            guard.expect_append(effect, LINE)
            with effect.open("ab") as stream:
                stream.write(LINE)
                stream.flush()
                os.fsync(stream.fileno())
            os._exit(83)


def test_evidence_beyond_the_cap_is_refused_whole_and_the_action_stays_pending(tmp_path):
    runtime, project, effect, key = _prepare(tmp_path)
    day = "2026-12-22"
    huge = "x" * (wg.MAX_PROJECT_EVIDENCE_CHARS + 1)
    assert _run(_settle_child, str(runtime), project.path, day, key, str(effect), huge, 0) != 0     # settle refused (ORIGINAL_EFFECT_UNKNOWN) - nothing is cut
    binding = _binding(day, key, "P-A")
    assert [p.state for p in wg.pending_project_actions(runtime, binding.targets)] == ["ARMED"]
    edge = "y" * wg.MAX_PROJECT_EVIDENCE_CHARS                                                      # exactly the cap is kept whole
    runtime2, project2, effect2, key2 = _prepare(tmp_path / "edge")
    assert _run(_settle_child, str(runtime2), project2.path, day, key2, str(effect2), edge, 86) == 86
    ident = wg.WriterIdentity(lane=day, run_key=_generation(runtime2, day, "s2", begin=False))
    assert wg.locate_settled_project_action(runtime2, binding=_binding(day, key2, "P-A"), identity=ident).evidence_ref == edge


def _rewrite_final(runtime, binding, mutate):
    for target in binding.targets:
        path = wg._journal_path(runtime, target)
        lines = []
        for line in path.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            if event.get("event") == "project_final":
                mutate(event)
            lines.append(json.dumps(event, ensure_ascii=False, sort_keys=True))
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.mark.parametrize("kind", ["legacy-cut-500", "legacy-exactly-500", "declared-length-mismatch", "snapshot-differs"])
def test_old_or_damaged_records_that_may_be_a_cut_of_an_unverified_original_stay_pending(tmp_path, kind):
    runtime, project, effect, key = _prepare(tmp_path)
    day = "2026-12-22"
    original = TEXTS["ascii-531"] if kind != "legacy-exactly-500" else "z" * 500
    assert _run(_settle_child, str(runtime), project.path, day, key, str(effect), original, 86) == 86
    binding = _binding(day, key, "P-A")

    def mutate(event):
        if kind in ("legacy-cut-500", "legacy-exactly-500"):                                       # the former format: cut at 500, no declared length
            event["evidence"] = event["evidence"][:500]
            event["committedRow"]["evidence"] = event["committedRow"]["evidence"][:500]
            event.pop("evidenceChars", None)
            event["committedRow"].pop("evidenceChars", None)
        elif kind == "declared-length-mismatch":
            event["evidence"] = event["evidence"][:500]
        else:
            event["committedRow"]["evidence"] = event["committedRow"]["evidence"][:-1] + "!"
            event["committedRow"]["evidenceChars"] = len(event["committedRow"]["evidence"])
    _rewrite_final(runtime, binding, mutate)
    ident = wg.WriterIdentity(lane=day, run_key=_generation(runtime, day, "s2", begin=False))
    with pytest.raises(wg.GuardRefused) as refused:
        wg.locate_settled_project_action(runtime, binding=binding, identity=ident)
    assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"
    assert _count(effect) == 1


def test_an_old_record_shorter_than_the_former_cut_is_trusted_as_before(tmp_path):
    runtime, project, effect, key = _prepare(tmp_path)
    day = "2026-12-22"
    assert _run(_settle_child, str(runtime), project.path, day, key, str(effect), "e" * 31, 86) == 86
    binding = _binding(day, key, "P-A")
    _rewrite_final(runtime, binding, lambda e: (e.pop("evidenceChars", None), e["committedRow"].pop("evidenceChars", None)))
    ident = wg.WriterIdentity(lane=day, run_key=_generation(runtime, day, "s2", begin=False))
    assert wg.locate_settled_project_action(runtime, binding=binding, identity=ident).evidence_ref == "e" * 31


def _exit85_child(runtime, db, day, key, effect, evidence):
    """The project committed its row (whole evidence) and the process died before the shared side settled: ARMED + terminal project row."""
    wg.install_host_authority(type("Host", (), {"verify": lambda self, identity, targets: None})())
    project = FileProject(db)
    wg.install_project_ledger(project)
    runtime, effect, binding = Path(runtime), Path(effect), _binding(day, key, "P-A")
    ident = wg.WriterIdentity(lane=day, run_key=key)
    with wg.guarded(runtime, binding.targets, action="do", identity=ident) as guard:
        with wg.project_action(runtime, binding=binding, identity=ident) as ticket:
            project.register(binding)
            ticket.confirm_registered()
            guard.expect_append(effect, LINE)
            with effect.open("ab") as stream:
                stream.write(LINE)
                stream.flush()
                os.fsync(stream.fileno())
            project.commit(binding, "APPLIED", evidence)
            os._exit(85)


def _final_bytes(runtime, binding):
    """The persisted project_final of every target journal: (evidence, committedRow.evidence) exactly as stored."""
    found = []
    for target in binding.targets:
        for event in wg.read_journal(runtime, target):
            if event.get("event") == "project_final":
                found.append((event["evidence"], event["committedRow"]["evidence"]))
    return found


@pytest.mark.parametrize("name", ["ascii-499", "ascii-500", "ascii-501", "ascii-531", "multibyte-531", "multibyte-long"])
def test_recovery_after_exit_85_persists_the_whole_evidence_and_a_second_confirmation_agrees(tmp_path, name):
    day, nextday = "2026-12-22", "2026-12-23"
    evidence = TEXTS[name]
    runtime, project, effect, key = _prepare(tmp_path, day)
    assert _run(_exit85_child, str(runtime), project.path, day, key, str(effect), evidence) == 85
    binding = _binding(day, key, "P-A")
    second = _generation(runtime, nextday, "s3")
    ident = wg.WriterIdentity(lane=nextday, run_key=second)
    project.stopped(binding.attempt_id)
    pending = wg.pending_project_actions(runtime, binding.targets)
    assert [p.state for p in pending] == ["ARMED"] and project.read_row(binding.period, binding.action_key).evidence == evidence
    first = wg.reconcile_project_action(runtime, original=pending[0], identity=ident)          # the project's row is already terminal: the recovery settles from it
    assert first.outcome == "APPLIED" and first.evidence_ref == evidence                        # the receipt carries the whole text
    assert _final_bytes(runtime, binding) == [(evidence, evidence)] * len(binding.targets)     # persisted bytes, not a prefix
    located = _locate_fresh(runtime, project, day, key, second, tmp_path, "85", nextday)       # a new process, nothing cached
    assert located["evidence"] == evidence and located["row"][4] == evidence
    again = wg.reconcile_project_action(runtime, original=pending[0], identity=ident)          # confirming again: the same answer, no conflict
    assert (again.outcome, again.evidence_ref) == ("APPLIED", evidence) and _count(effect) == 1
    with project._db() as db:                                                                    # and a project that kept only a prefix is never accepted as the same
        db.execute("update rows set evidence=?", (evidence[:500],))
    if len(evidence) > 500:
        fresh = _locate_fresh(runtime, project, day, key, second, tmp_path, "85b", nextday)
        assert fresh["row"][4] == evidence and fresh["row"][4] != evidence[:500]               # the located row is what the project must restore, not its prefix


@pytest.mark.parametrize("name", ["ascii-500", "ascii-501", "ascii-531", "multibyte-531"])
def test_a_terminal_row_is_recorded_exactly_as_the_project_holds_it_never_completed_or_cut_by_the_shared_side(tmp_path, name):
    day, nextday = "2026-12-22", "2026-12-23"
    evidence = TEXTS[name]
    runtime, project, effect, key = _prepare(tmp_path, day)
    assert _run(_exit85_child, str(runtime), project.path, day, key, str(effect), evidence) == 85
    binding = _binding(day, key, "P-A")
    ident = wg.WriterIdentity(lane=nextday, run_key=_generation(runtime, nextday, "s3"))
    project.stopped(binding.attempt_id)
    pending = wg.pending_project_actions(runtime, binding.targets)[0]
    with project._db() as db:
        db.execute("update rows set evidence=?", (evidence[:500],))                                  # the project's row is the authority: a prefix is just a (shorter) evidence text
    if len(evidence) > 500:                                                                         # the shared side neither completes nor cuts it: it records exactly that text
        verdict = wg.reconcile_project_action(runtime, original=pending, identity=ident)
        assert verdict.evidence_ref == evidence[:500]
        assert _final_bytes(runtime, binding) == [(evidence[:500], evidence[:500])] * len(binding.targets)
    assert _count(effect) == 1


# --- exact comparison: no whitespace normalisation, no trust in an attempt receipt whose text is not whole -------------------------------------------------

PADDED = " " + "p" * 529 + " "                                                                # 531 characters with one blank on each side; its strip() has 529


def _armed(tmp_path, day="2026-12-22", nextday="2026-12-23"):
    runtime, project, effect, key = _prepare(tmp_path, day)
    child = CTX.Process(target=_armed_child, args=(str(runtime), project.path, day, key, str(effect)))
    child.start()
    child.join(60)
    assert child.exitcode == 83
    binding = _binding(day, key, "P-A")
    ident = wg.WriterIdentity(lane=nextday, run_key=_generation(runtime, nextday, "s3"))
    project.stopped(binding.attempt_id)
    return runtime, project, effect, binding, ident, wg.pending_project_actions(runtime, binding.targets)[0]


def _assert_still_pending(runtime, project, effect, binding):
    assert [p.state for p in wg.pending_project_actions(runtime, binding.targets)] == ["ARMED"]
    assert _count(effect) == 1
    assert _final_bytes(runtime, binding) == []


def _settle_padded_child(runtime, db, day, key, effect, stored):
    wg.install_host_authority(type("Host", (), {"verify": lambda self, identity, targets: None})())
    project = FileProject(db)
    wg.install_project_ledger(project)
    runtime, effect, binding = Path(runtime), Path(effect), _binding(day, key, "P-A")
    ident = wg.WriterIdentity(lane=day, run_key=key)
    with wg.guarded(runtime, binding.targets, action="do", identity=ident) as guard:
        with wg.project_action(runtime, binding=binding, identity=ident) as ticket:
            project.register(binding)
            ticket.confirm_registered()
            guard.expect_append(effect, LINE)
            with effect.open("ab") as stream:
                stream.write(LINE)
                stream.flush()
                os.fsync(stream.fileno())
            project.commit(binding, "APPLIED", stored)
            ticket.settle("APPLIED", PADDED)                                                       # 531 characters claimed, the project holds another text


@pytest.mark.parametrize("stored", [PADDED.strip(), PADDED.lstrip(), PADDED.rstrip(), PADDED[:-1] + "\t"])
def test_a_settle_whose_text_differs_only_in_edge_whitespace_never_closes(tmp_path, stored):
    day = "2026-12-22"
    runtime, project, effect, key = _prepare(tmp_path, day)
    assert _run(_settle_padded_child, str(runtime), project.path, day, key, str(effect), stored) != 0
    binding = _binding(day, key, "P-A")
    _assert_still_pending(runtime, project, effect, binding)
    ident = wg.WriterIdentity(lane=day, run_key=_generation(runtime, day, "s2", begin=False))
    with pytest.raises(wg.GuardRefused):
        wg.locate_settled_project_action(runtime, binding=binding, identity=ident)


@pytest.mark.parametrize("stored", [PADDED.strip(), PADDED.lstrip(), PADDED.rstrip()])
def test_a_recovery_whose_project_commit_differs_only_in_edge_whitespace_stays_pending(tmp_path, stored):
    runtime, project, effect, binding, ident, pending = _armed(tmp_path)

    def commit(verdict):
        project.commit(binding, verdict.outcome, stored)                                           # the project removed the blanks of the 531-character evidence

    with pytest.raises(wg.GuardRefused) as refused:
        wg.reconcile_project_action(runtime, original=pending, identity=ident, readback=lambda now: ("APPLIED", PADDED), commit=commit)
    assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"
    _assert_still_pending(runtime, project, effect, binding)
    with pytest.raises(wg.GuardRefused):                                                           # re-confirming later cannot adopt the stripped text either
        wg.reconcile_project_action(runtime, original=pending, identity=ident)
    _assert_still_pending(runtime, project, effect, binding)
    project.commit(binding, "APPLIED", PADDED)                                                     # the exact text, blanks included, is the only text that clears it
    verdict = wg.reconcile_project_action(runtime, original=pending, identity=ident)
    assert verdict.evidence_ref == PADDED and _final_bytes(runtime, binding) == [(PADDED, PADDED)] * len(binding.targets) and _count(effect) == 1


def _rewrite_attempts(runtime, binding, mutate):
    path = wg._journal_path(runtime, binding.targets[0])
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        if event.get("event") == "project_commit_attempt":
            mutate(event)
        lines.append(json.dumps(event, ensure_ascii=False, sort_keys=True))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_an_old_500_character_attempt_prefix_cannot_become_a_new_final(tmp_path):
    evidence = TEXTS["ascii-531"]
    runtime, project, effect, binding, ident, pending = _armed(tmp_path)
    with pytest.raises(wg.GuardRefused):                                                           # the project keeps only 500 characters: refused as before
        wg.reconcile_project_action(runtime, original=pending, identity=ident, readback=lambda now: ("APPLIED", evidence),
                                    commit=lambda v: project.commit(binding, v.outcome, v.evidence_ref[:500]))
    _assert_still_pending(runtime, project, effect, binding)

    def old_shape(event):                                                                          # the former receipt: cut at 500, no declared length
        event["evidence"] = event["evidence"][:500]
        event.pop("evidenceChars", None)

    _rewrite_attempts(runtime, binding, old_shape)
    for _ in range(2):                                                                             # the project row holds exactly that prefix: it still must not close
        with pytest.raises(wg.GuardRefused) as refused:
            wg.reconcile_project_action(runtime, original=pending, identity=ident)
        assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"
        _assert_still_pending(runtime, project, effect, binding)
    with pytest.raises(wg.GuardRefused):
        wg.locate_settled_project_action(runtime, binding=binding, identity=ident)


@pytest.mark.parametrize("declared", [530, 532, 0])
def test_an_attempt_receipt_declaring_another_length_than_its_text_keeps_the_action_pending(tmp_path, declared):
    evidence = TEXTS["ascii-531"]
    runtime, project, effect, binding, ident, pending = _armed(tmp_path)
    with pytest.raises(wg.GuardRefused):
        wg.reconcile_project_action(runtime, original=pending, identity=ident, readback=lambda now: ("APPLIED", evidence),
                                    commit=lambda v: project.commit(binding, v.outcome, v.evidence_ref[:500]))
    project.commit(binding, "APPLIED", evidence)                                                   # the project row itself is the whole 531 characters
    _rewrite_attempts(runtime, binding, lambda event: event.__setitem__("evidenceChars", declared))
    with pytest.raises(wg.GuardRefused) as refused:
        wg.reconcile_project_action(runtime, original=pending, identity=ident)
    assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"
    _assert_still_pending(runtime, project, effect, binding)


def test_a_snapshot_or_other_journal_that_differs_only_in_edge_whitespace_is_refused_by_the_locator(tmp_path):
    day = "2026-12-22"
    runtime, project, effect, key = _prepare(tmp_path, day)
    assert _run(_settle_child, str(runtime), project.path, day, key, str(effect), PADDED, 86) == 86
    binding = _binding(day, key, "P-A")
    ident = wg.WriterIdentity(lane=day, run_key=_generation(runtime, day, "s2", begin=False))
    assert wg.locate_settled_project_action(runtime, binding=binding, identity=ident).evidence_ref == PADDED       # the unaltered record, blanks included, is fine

    def strip_snapshot(event):
        event["committedRow"]["evidence"] = event["committedRow"]["evidence"].strip()
        event["committedRow"]["evidenceChars"] = len(event["committedRow"]["evidence"])
    _rewrite_final(runtime, binding, strip_snapshot)
    with pytest.raises(wg.GuardRefused) as refused:
        wg.locate_settled_project_action(runtime, binding=binding, identity=ident)
    assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"


# ---- every journal of the whole scope must carry the same whole closed record (primary, secondary, nested sub-target and file targets) ----

CHILD = "case:child-A"


def _nested_child(runtime, db, day, key, effect, evidence):
    """The project committed its row; the shared side did not settle (exit 85). The action had a nested child guard and wrote two files."""
    wg.install_host_authority(type("Host", (), {"verify": lambda self, identity, targets: None})())
    project = FileProject(db)
    wg.install_project_ledger(project)
    runtime, effect, binding = Path(runtime), Path(effect), _binding(day, key, "P-A")
    ident = wg.WriterIdentity(lane=day, run_key=key)
    with wg.guarded(runtime, binding.targets, action="do", identity=ident) as guard:
        with wg.project_action(runtime, binding=binding, identity=ident) as ticket:
            project.register(binding)
            ticket.confirm_registered()
            guard.expect_append(effect, LINE)
            with effect.open("ab") as stream:
                stream.write(LINE)
                stream.flush()
                os.fsync(stream.fileno())
            with wg.guarded(runtime, [CHILD], action="child", identity=ident) as sub:
                child_file = effect.with_name("child-effect.txt")
                sub.expect_append(child_file, LINE)
                with child_file.open("ab") as stream:
                    stream.write(LINE)
                    stream.flush()
                    os.fsync(stream.fileno())
            project.commit(binding, "APPLIED", evidence)
            os._exit(85)


def _closed_scope(tmp_path, day="2026-12-22", nextday="2026-12-23"):
    """A real exit-85 process, then the next-day recovery closes the action in every journal of its scope: returns everything a test needs."""
    runtime, project, effect, key = _prepare(tmp_path, day)
    assert _run(_nested_child, str(runtime), project.path, day, key, str(effect), PADDED) == 85
    binding = _binding(day, key, "P-A")
    project.stopped(binding.attempt_id)
    ident = wg.WriterIdentity(lane=nextday, run_key=_generation(runtime, nextday, "s3"))
    pending, = wg.pending_project_actions(runtime, binding.targets)
    settled = wg.reconcile_project_action(runtime, original=pending, identity=ident)
    assert settled.evidence_ref == PADDED
    view = wg._main_view(runtime, binding)
    scope = wg._lock_scope(binding, view)
    return runtime, project, effect, binding, ident, scope


def _journal_bytes(runtime, scope):
    return {t: wg._journal_path(runtime, t).read_bytes() for t in scope}


def _alter_final(runtime, binding, target, mode):
    path = wg._journal_path(runtime, target)
    lines = []
    changed = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        if event.get("event") == "project_final" and event.get("pkey") == binding.key:
            assert event["evidence"] == event["committedRow"]["evidence"] == PADDED
            if mode == "declared-530":
                event["evidenceChars"] = 530
            elif mode == "row-declared-530":
                event["committedRow"]["evidenceChars"] = 530
            elif mode == "row-first-char-tab":
                event["committedRow"]["evidence"] = "\t" + event["committedRow"]["evidence"][1:]
            elif mode == "text-first-char-tab":
                event["evidence"] = "\t" + event["evidence"][1:]
            elif mode == "both-stripped":
                event["evidence"] = event["committedRow"]["evidence"] = PADDED.strip()
                event["evidenceChars"] = event["committedRow"]["evidenceChars"] = len(PADDED.strip())
            elif mode == "legacy-no-length":
                event.pop("evidenceChars", None)
                event["committedRow"].pop("evidenceChars", None)
            elif mode == "second-final":
                changed -= 1
            changed += 1
        lines.append(json.dumps(event, ensure_ascii=False, sort_keys=True))
    assert changed == 1
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_a_clean_whole_scope_is_located_and_covers_the_nested_and_file_targets(tmp_path):
    runtime, project, effect, binding, ident, scope = _closed_scope(tmp_path)
    kinds = {t.split(":")[0] for t in scope}
    assert {"case", "t07-period", "file"} <= kinds and CHILD in scope                              # primary, secondary, nested sub-target and file targets are all in the scope
    assert len([t for t in scope if t.startswith("file:")]) == 2
    before = _journal_bytes(runtime, scope)
    found = wg.locate_settled_project_action(runtime, binding=binding, identity=ident)
    assert found.outcome == "APPLIED" and found.evidence_ref == PADDED and found.unclosed == () and set(found.scope) == set(scope)
    assert _journal_bytes(runtime, scope) == before and _count(effect) == 1


@pytest.mark.parametrize("which", ["primary", "secondary", "child", "file-1", "file-2"])
@pytest.mark.parametrize("mode", ["declared-530", "row-declared-530", "row-first-char-tab", "text-first-char-tab", "both-stripped"])
def test_an_inconsistent_closed_record_in_any_target_blocks_the_locator_and_the_closed_recovery(tmp_path, which, mode):
    runtime, project, effect, binding, ident, scope = _closed_scope(tmp_path)
    files = [t for t in scope if t.startswith("file:")]
    target = {"primary": binding.targets[0], "secondary": binding.targets[1], "child": CHILD, "file-1": files[0], "file-2": files[1]}[which]
    _alter_final(runtime, binding, target, mode)
    before = _journal_bytes(runtime, scope)
    row_before = project.read_row(binding.period, binding.action_key)
    with pytest.raises(wg.GuardRefused) as refused:
        wg.locate_settled_project_action(runtime, binding=binding, identity=ident)
    assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"
    with pytest.raises(wg.GuardRefused) as again:                                                   # the closed branch of a recovery refuses too: nothing is "completed" or returned
        wg.reconcile_project_action(runtime, original=wg.PendingProjectAction(binding, "ARMED", (), tuple(scope), "", "", wg._main_view(runtime, binding)["intent"]), identity=ident)
    assert again.value.code == "ORIGINAL_EFFECT_UNKNOWN"
    assert _journal_bytes(runtime, scope) == before                                                 # no journal was written, no historical final was rewritten
    assert project.read_row(binding.period, binding.action_key) == row_before and _count(effect) == 1   # the project row is untouched, the effect happened once


def test_a_target_with_two_different_finals_is_refused(tmp_path):
    runtime, project, effect, binding, ident, scope = _closed_scope(tmp_path)
    target = binding.targets[1]
    path = wg._journal_path(runtime, target)
    last = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if '"project_final"' in line][-1]
    last = dict(last, outcome="NOT_APPLIED")
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(last, ensure_ascii=False, sort_keys=True) + "\n")
    with pytest.raises(wg.GuardRefused) as refused:
        wg.locate_settled_project_action(runtime, binding=binding, identity=ident)
    assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"


def test_old_records_without_a_length_that_are_shorter_than_the_former_cut_still_agree_across_targets(tmp_path):
    day = "2026-12-22"
    runtime, project, effect, key = _prepare(tmp_path, day)
    assert _run(_nested_child, str(runtime), project.path, day, key, str(effect), "short evidence") == 85
    binding = _binding(day, key, "P-A")
    project.stopped(binding.attempt_id)
    ident = wg.WriterIdentity(lane="2026-12-23", run_key=_generation(runtime, "2026-12-23", "s3"))
    pending, = wg.pending_project_actions(runtime, binding.targets)
    wg.reconcile_project_action(runtime, original=pending, identity=ident)
    scope = wg._lock_scope(binding, wg._main_view(runtime, binding))
    for target in scope[:2]:                                                                        # only some journals are old-shaped: still the same whole text
        path = wg._journal_path(runtime, target)
        lines = []
        for line in path.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            if event.get("event") == "project_final":
                event.pop("evidenceChars", None)
                event["committedRow"].pop("evidenceChars", None)
            lines.append(json.dumps(event, ensure_ascii=False, sort_keys=True))
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert wg.locate_settled_project_action(runtime, binding=binding, identity=ident).evidence_ref == "short evidence"


def test_a_crashed_settle_with_a_missing_final_is_still_located_as_unclosed_and_completed_by_recovery(tmp_path):
    runtime, project, effect, binding, ident, scope = _closed_scope(tmp_path)
    target = CHILD
    path = wg._journal_path(runtime, target)
    kept = [line for line in path.read_text(encoding="utf-8").splitlines() if '"project_final"' not in line]   # a crash left the final in some journals only
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    found = wg.locate_settled_project_action(runtime, binding=binding, identity=ident)
    assert found.unclosed == (target,) and found.evidence_ref == PADDED
    wg.reconcile_project_action(runtime, original=wg.PendingProjectAction(binding, "ARMED", (), tuple(scope), "", "", wg._main_view(runtime, binding)["intent"]), identity=ident)
    assert wg.locate_settled_project_action(runtime, binding=binding, identity=ident).unclosed == () and _count(effect) == 1


@pytest.mark.parametrize("mode", ["declared-530", "row-first-char-tab"])
def test_a_scope_that_is_wrong_everywhere_the_same_way_is_still_refused(tmp_path, mode):
    runtime, project, effect, binding, ident, scope = _closed_scope(tmp_path)
    for target in scope:                                                                            # all journals agree with each other, but none carries a true whole record
        _alter_final(runtime, binding, target, mode)
    before = _journal_bytes(runtime, scope)
    with pytest.raises(wg.GuardRefused) as refused:
        wg.locate_settled_project_action(runtime, binding=binding, identity=ident)
    assert refused.value.code == "ORIGINAL_EFFECT_UNKNOWN" and _journal_bytes(runtime, scope) == before and _count(effect) == 1


# ---- re-entering a closed action checks the whole persisted scope, not only the targets the caller holds ----

def _alter_final_whole(runtime, binding, target, mode):
    """Modes beyond ``_alter_final``: same-length different text in both fields, and a second different final in the same journal."""
    if mode in ("declared-530", "row-first-char-tab", "text-first-char-tab"):
        _alter_final(runtime, binding, target, mode)
        return
    path = wg._journal_path(runtime, target)
    entries = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    final, = [e for e in entries if e.get("event") == "project_final" and e.get("pkey") == binding.key]
    other = "异" + final["evidence"][1:]
    if mode == "equal-length":
        final["evidence"] = final["committedRow"]["evidence"] = other
    else:                                                                                           # conflicting-final
        entries.append(dict(final, evidence=other, committedRow=dict(final["committedRow"], evidence=other)))
    path.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries), encoding="utf-8", newline="\n")


def _reenter(runtime, binding, ident, outer):
    rebound = dataclasses.replace(binding, lane=ident.lane, run_key=ident.run_key, attempt_id="fixture-retry-" + ident.run_key)
    with wg.guarded(runtime, outer, action="retry", identity=ident, journal=False):
        with wg.project_action(runtime, binding=rebound, identity=ident) as ticket:
            assert ticket.existing is not None
            return ticket.existing.outcome, ticket.existing.evidence_ref


def _effects(effect):
    return effect.read_bytes() == effect.with_name("child-effect.txt").read_bytes() == LINE


def test_a_clean_closed_action_is_re_entered_with_only_its_own_locks_or_all_of_them(tmp_path):
    runtime, project, effect, binding, ident, scope = _closed_scope(tmp_path)
    before = _journal_bytes(runtime, scope)
    row = project.read_row(binding.period, binding.action_key)
    assert _reenter(runtime, binding, ident, binding.targets) == ("APPLIED", PADDED)
    assert _reenter(runtime, binding, ident, scope) == ("APPLIED", PADDED)
    assert _journal_bytes(runtime, scope) == before and project.read_row(binding.period, binding.action_key) == row and _effects(effect)


@pytest.mark.parametrize("outer", ["own-locks", "all-locks"])
@pytest.mark.parametrize("which, mode", [
    ("primary", "declared-530"), ("secondary", "equal-length"), ("secondary", "conflicting-final"),
    ("child", "declared-530"), ("child", "row-first-char-tab"), ("child", "equal-length"), ("child", "conflicting-final"),
    ("file-1", "declared-530"), ("file-1", "equal-length"), ("file-1", "text-first-char-tab"), ("file-2", "row-first-char-tab"), ("file-2", "conflicting-final"),
])
def test_re_entry_refuses_a_closed_action_whose_nested_or_file_target_record_is_bad(tmp_path, which, mode, outer):
    runtime, project, effect, binding, ident, scope = _closed_scope(tmp_path)
    files = [t for t in scope if t.startswith("file:")]
    target = {"primary": binding.targets[0], "secondary": binding.targets[1], "child": CHILD, "file-1": files[0], "file-2": files[1]}[which]
    _alter_final_whole(runtime, binding, target, mode)
    before = _journal_bytes(runtime, scope)
    row = project.read_row(binding.period, binding.action_key)
    with pytest.raises(wg.GuardRefused) as locator:
        wg.locate_settled_project_action(runtime, binding=binding, identity=ident)
    with pytest.raises(wg.GuardRefused) as refused:
        _reenter(runtime, binding, ident, binding.targets if outer == "own-locks" else scope)
    assert locator.value.code == refused.value.code == "ORIGINAL_EFFECT_UNKNOWN"
    assert _journal_bytes(runtime, scope) == before                                                 # nothing written to the shared journals
    assert project.read_row(binding.period, binding.action_key) == row and _effects(effect)         # no project confirmation, no replay: one effect per file


@pytest.mark.parametrize("outer", ["own-locks", "all-locks"])
def test_re_entry_keeps_an_action_pending_while_a_scope_journal_still_lacks_its_final_until_recovery_completes_it(tmp_path, outer):
    runtime, project, effect, binding, ident, scope = _closed_scope(tmp_path)
    path = wg._journal_path(runtime, CHILD)
    kept = [line for line in path.read_text(encoding="utf-8").splitlines() if '"project_final"' not in line]
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    before = _journal_bytes(runtime, scope)
    assert wg.locate_settled_project_action(runtime, binding=binding, identity=ident).unclosed == (CHILD,)
    with pytest.raises(wg.GuardRefused) as refused:
        _reenter(runtime, binding, ident, binding.targets if outer == "own-locks" else scope)
    assert refused.value.code == "PROJECT_ACTION_PENDING" and _journal_bytes(runtime, scope) == before and _effects(effect)
    wg.reconcile_project_action(runtime, original=wg.PendingProjectAction(binding, "ARMED", (), tuple(scope), "", "", wg._main_view(runtime, binding)["intent"]), identity=ident)
    assert _reenter(runtime, binding, ident, binding.targets) == ("APPLIED", PADDED) and _effects(effect)


def test_re_entry_that_cannot_lock_the_whole_scope_keeps_the_action_pending(tmp_path):
    runtime, project, effect, binding, ident, scope = _closed_scope(tmp_path)
    child_lock = wg._TargetLock(wg._lock_path(runtime, CHILD))
    assert child_lock.acquire(1)                                                                    # another writer holds a nested target
    try:
        before = _journal_bytes(runtime, scope)
        with pytest.raises(wg.GuardRefused) as refused:
            _reenter(runtime, binding, ident, binding.targets)
        assert refused.value.code == "TARGET_BUSY" and _journal_bytes(runtime, scope) == before and _effects(effect)
    finally:
        child_lock.release()
    assert _reenter(runtime, binding, ident, binding.targets) == ("APPLIED", PADDED)

"""Manual / history entries of the project (independent-verification report of the 13 manual-history entries, same candidate):
``extend_material_batch`` re-resolves its selected RWIDs / proven cases under the lock and locks both batches, every RWID and every case;
``request_case_material_collection`` is a guarded entry like ``add_detail``; a bare ``supersede_carried`` is never accepted;
``bind-end LOST`` needs the dispatch process gone and never claims more than that; ``--refresh-stats`` only edits an original FINISHED row.
Real project functions, synthetic roots, nothing external."""

from __future__ import annotations

import copy
import multiprocessing as mp
import os
import time
from pathlib import Path

import pytest

import scripts.nightly as nightly
import scripts.source_intake as source
import scripts.workspace_state as ws
import scripts.write_guard as wg

from scripts.test_known_case_collection import (  # noqa: F401 - the ``case`` fixture and its helpers
    BATCH, DETAIL_URL, NOW, PROJECT, RWID, case, capture_bytes, carried_batch, full_fields, new_screenshot,
)
from scripts.test_nightly import T, _night, end_run

CTX = mp.get_context("spawn")
OTHER_PROJECT = "99999999T202600002"
RWID2 = "90000000002"


def _code(work):
    try:
        work()
    except wg.GuardRefused as error:
        return error.code
    except source.SourceIntakeError:
        return "SOURCE_ERROR"
    return "OK"


def _hold(runtime: str, targets: list[str], held: str, release: str) -> None:
    with wg.guarded(Path(runtime), targets, action="holder", journal=False):
        Path(held).touch()
        for _ in range(600):
            if Path(release).exists():
                return
            time.sleep(0.05)


class _Holder:
    def __init__(self, tmp_path: Path, runtime: Path, targets: list[str]):
        self.release, held = tmp_path / "release", tmp_path / "held"
        self.process = CTX.Process(target=_hold, args=(str(runtime), targets, str(held), str(self.release)))
        self.process.start()
        for _ in range(400):
            if held.exists():
                return
            time.sleep(0.05)
        raise TimeoutError("holder")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release.touch()
        self.process.join(30)
        if self.process.is_alive():
            self.process.terminate()


def _two_case_source(case):
    """The fixture's annual batch plus a second source case (another RWID, another project) in the same stable list."""
    path, state = source._load_capture(case.layout, BATCH)
    other = copy.deepcopy(state["records"][RWID])
    other["rwid"] = RWID2
    other["projectNo"] = OTHER_PROJECT
    other["detail"] = {**other["detail"], "projectNo": OTHER_PROJECT}
    other.get("fields", {}).update({"rwid": RWID2})
    state["records"][RWID2] = other
    source._write_json(path, state)
    derived = "fixture-extend-target"
    source.derive_material_batch(case.layout, BATCH, derived, [RWID], created_at=NOW)
    return derived


def test_extend_material_batch_locks_both_batches_every_rwid_and_every_proven_case(case, tmp_path):
    derived = _two_case_source(case)
    args = {"workspace": case.layout, "batch_id": derived, "source_batch_id": BATCH, "rwids": [RWID2]}
    targets = set(source._batch_targets(args))
    assert {wg.target_key("source-batch", derived), wg.target_key("source-batch", BATCH), wg.target_key("source-case", RWID2),
            wg.target_key("case", OTHER_PROJECT)} <= targets
    runtime = case.layout.root / "运行记录"
    before = capture_bytes(case, derived)
    for held in ([wg.target_key("case", OTHER_PROJECT)], [wg.target_key("source-case", RWID2)], [wg.target_key("source-batch", BATCH)]):
        with _Holder(tmp_path, runtime, held):
            assert _code(lambda: source.extend_material_batch(case.layout, derived, BATCH, [RWID2], updated_at=NOW)) == "TARGET_BUSY"
            assert capture_bytes(case, derived) == before                                   # nothing written while any one of them is held
        (tmp_path / "held").unlink()
        (tmp_path / "release").unlink()
    with _Holder(tmp_path, runtime, [wg.target_key("case", PROJECT)]):                      # another case being worked on does not block the extension
        assert _code(lambda: source.extend_material_batch(case.layout, derived, BATCH, [RWID2], updated_at=NOW)) == "OK"
    assert RWID2 in source._load_capture(case.layout, derived)[1]["records"]


def test_extend_material_batch_refuses_when_the_mapping_drifts_between_the_first_resolution_and_the_lock(case, monkeypatch):
    derived = _two_case_source(case)
    real = source._resolved_projects
    calls = {"n": 0}

    def drifting(arguments, locked=False):
        calls["n"] += 1
        return real(arguments, locked) if calls["n"] == 1 else [*real(arguments, locked), wg.target_key("case", "99999999T209999999")]

    monkeypatch.setattr(source, "_resolved_projects", drifting)
    before = capture_bytes(case, derived)
    assert _code(lambda: source.extend_material_batch(case.layout, derived, BATCH, [RWID2], updated_at=NOW)) == "TARGET_DRIFT"
    assert capture_bytes(case, derived) == before and RWID2 not in source._load_capture(case.layout, derived)[1]["records"]


def test_request_case_material_collection_is_a_guarded_entry_on_the_same_case_as_add_detail(case, tmp_path):
    runtime = case.layout.root / "运行记录"
    targets = set(source._batch_targets({"workspace": case.layout, "batch_id": BATCH, "rwid": RWID, "project_no": PROJECT}))
    assert {wg.target_key("source-batch", BATCH), wg.target_key("source-case", RWID), wg.target_key("case", PROJECT)} <= targets
    before = capture_bytes(case, BATCH)
    with _Holder(tmp_path, runtime, [wg.target_key("case", PROJECT)]):
        assert _code(lambda: source.request_case_material_collection(case.layout, BATCH, RWID, PROJECT, requested_at=NOW)) == "TARGET_BUSY"
        assert capture_bytes(case, BATCH) == before
    assert _code(lambda: source.request_case_material_collection(case.layout, BATCH, RWID, PROJECT, requested_at=NOW)) == "OK"
    # called from inside an admission (already holding the case): re-enters the same guard, one consistent record
    assert wg.pending_intents(runtime, wg.target_key("case", PROJECT)) == []


def test_a_bare_or_mismatched_supersede_request_is_refused_and_writes_nothing(case):
    derived = carried_batch(case, "fixture-supersede-exact")
    shot = new_screenshot(case, "exact")
    before = capture_bytes(case, derived)
    for kwargs in ({"supersede_carried": True},
                   {"supersede_carried": True, "supersede_expected_fingerprint": "sha256:another"},
                   {"supersede_carried": True, "supersede_expected_fingerprint": ""}):
        with pytest.raises(source.SourceIntakeError, match="指纹"):
            source.add_detail(case.layout, derived, RWID, full_fields(), source_url=DETAIL_URL, screenshot=shot, captured_at=NOW, **kwargs)
        assert capture_bytes(case, derived) == before
    result = source.add_detail(case.layout, derived, RWID, full_fields(), source_url=DETAIL_URL, screenshot=shot, captured_at=NOW,
                               supersede_carried=True, supersede_expected_fingerprint="sha256:old-detail")
    assert result["records"][RWID]["carriedFromSourceBatch"][0]["collectionDetail"]["fingerprint"] == "sha256:old-detail"


# ------------------------------------------------------------------------------------------------------------------ history: bind-end LOST, refresh-stats

DAY = "2026-12-22"


def test_bind_end_lost_needs_the_dispatch_process_gone_and_claims_nothing_more(tmp_path):
    if not Path("/proc").is_dir():
        pytest.skip("process table not readable here")
    runtime = tmp_path / "运行记录"
    nightly.begin(runtime, now=T(DAY + "T02:00:00"))
    nightly.bind(runtime, DAY, session_id="alive", receipt="alive.json", runner_pid=os.getpid(), runner="pytest", now=T(DAY + "T02:01:00"))
    for state in ("LOST", "ENDED", "ENDED_ERROR"):                                          # the dispatch process is this live test process: no end state may be recorded
        assert _code(lambda: end_run(runtime, DAY, receipt="alive.json", state=state)) == "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"
    assert "endedAt" not in nightly._load(nightly._run_dir(runtime, DAY) / "run.json", {})["executions"][0]


def test_bind_end_lost_records_that_it_proves_neither_children_nor_effects(tmp_path):
    runtime = tmp_path / "运行记录"
    nightly.begin(runtime, now=T(DAY + "T02:00:00"))
    nightly.bind(runtime, DAY, session_id="gone", receipt="gone.json", runner_pid=4_000_000, now=T(DAY + "T02:01:00"))
    result = end_run(runtime, DAY, receipt="gone.json", state="LOST")
    assert result["execution"]["endState"] == "LOST" and result["execution"]["endProof"] == {"runnerStopped": True, "childrenProven": False, "effectsProven": False}
    # no runner pid recorded at all: LOST cannot be proven, so it is not recorded
    nightly.begin(runtime, now=T("2026-12-23T02:00:00"))
    nightly.bind(runtime, "2026-12-23", session_id="nopid", receipt="nopid.json", runner_pid=1, now=T("2026-12-23T02:01:00"))
    path = nightly._run_dir(runtime, "2026-12-23") / "run.json"
    run = nightly._load(path, {})
    run["executions"][0].pop("runnerPid")
    path.write_text(__import__("json").dumps(run), encoding="utf-8")
    assert _code(lambda: end_run(runtime, "2026-12-23", receipt="nopid.json", state="LOST")) == "ORIGINAL_WRITER_NOT_PROVEN_STOPPED"
    assert "endedAt" not in nightly._load(path, {})["executions"][0]


def test_refresh_stats_only_edits_an_original_finished_row_and_never_enters_the_normal_finish(tmp_path):
    runtime = tmp_path / "运行记录"
    nightly.begin(runtime, now=T(DAY + "T02:00:00"))
    before = (nightly._run_dir(runtime, DAY) / "run.json").read_bytes()
    assert _code(lambda: nightly.finish(runtime, DAY, refresh_stats=True, now=T(DAY + "T03:00:00"))) == "REFRESH_REQUIRES_FINISHED"
    assert (nightly._run_dir(runtime, DAY) / "run.json").read_bytes() == before
    done = tmp_path / "second" / "运行记录"
    _night(done, DAY)
    refreshed = nightly.finish(done, DAY, refresh_stats=True, now=T(DAY + "T04:00:00"))
    assert refreshed["status"] == "STATS_REFRESHED"
    again = nightly._load(nightly._run_dir(done, DAY) / "run.json", {})
    assert again["status"] == "FINISHED" and len(again["statsRevisions"]) == 1


# r8: a spawned child process has no conftest fixture: it runs the real manual verifier with the ambient maintenance lane, like its parent test
from scripts.testlib_manual import ambient_maintenance  # noqa: E402

ambient_maintenance()

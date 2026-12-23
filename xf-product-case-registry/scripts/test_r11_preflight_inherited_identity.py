"""r11 (消防业务事项120，首夜取包被拒): the pre-check of ``await-download`` judges the writer its later guarded persist writes as.

The project gateway runs a source step inside its own guard (``session(identity)`` + ``guarded(targets, identity)``) and calls the shared command entry in
process. The entry opens ``session(names no execution)`` - for a command that carries no ``--run-key`` that is ``session(None)`` - which shadows the
session identity. ``guarded`` falls back to the identity of the outer guard that already holds the call's targets; ``preflight`` (the first thing
``await_download`` does) only read the shadowed session and refused every case with ``WRITER_IDENTITY_UNKNOWN`` while a bound execution was in flight.
r11: ``preflight`` falls back to the same outer guard, and to nothing wider: no outer guard on these targets of this data root, no identity.

Groups: A  the round (request material -> fake download -> await-download --attach), once, and a resent key
        B  what stays refused: no identity, other targets, other data root, another execution, an explicit other identity
        C  the real command entry (``registry_cli.main``) inside the gateway guard
        D  ``preflight`` keeps judging like ``guarded`` (same verdict for the same outer guard)
Real shared functions on synthetic data roots; nothing external.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

import scripts.nightly as nightly
import scripts.registry_cli as registry_cli
import scripts.source_intake as source
import scripts.workspace_state as ws
import scripts.write_guard as wg
from scripts.test_known_case_collection import BATCH, NOW, PROJECT, RWID, case, full_fields  # noqa: F401  (``case`` is a fixture)
from scripts.testlib_manual import bound_writer

DAY = "2099-08-21"


def _runtime(layout) -> Path:
    return Path(layout.root) / "运行记录"


def _tree(root: Path, skip=("运行记录",)) -> dict[str, str]:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and not any(part in skip for part in p.relative_to(root).parts)
            and "diagnostics" not in p.relative_to(root).parts}


def _targets(layout) -> list[str]:
    """What the intake call itself holds (the gateway derives the same set for its outer guard)."""
    return source._batch_targets({"workspace": layout, "batch_id": BATCH, "rwid": RWID, "project_no": PROJECT})


@contextlib.contextmanager
def gateway(layout, writer, action, targets=None, runtime=None):
    """The project gateway's frame: the writer's session and its guard over the step's targets."""
    with wg.session(writer), wg.guarded(runtime or _runtime(layout), targets if targets is not None else _targets(layout), identity=writer, action=action):
        yield


@contextlib.contextmanager
def entry():
    """What the shared command entry does around a command that names no execution."""
    with wg.session(None):
        yield


def _await(case, baseline, monotonic_fn=lambda: 0.0, **extra):
    return source.await_download(case.layout, BATCH, RWID, download_baseline=baseline, download_dir=case.downloads, allowed_download_dir=case.downloads,
                                 timeout_seconds=0, poll_seconds=0, stalled_after_seconds=30, stability_interval=0, sleep_fn=lambda _s: None,
                                 monotonic_fn=monotonic_fn, attach=True, **extra)


def _zip(path: Path, body: bytes = "合成文书内容".encode()) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("synthetic.txt", body)


def _code(work):
    try:
        work()
    except wg.GuardRefused as error:
        return error.code
    return "OK"


def _round(case, writer):
    """Everything the night does for one known case up to the download, each step in its own gateway guard (a new process per step)."""
    with gateway(case.layout, writer, "gw.request-material:1"), entry():
        source.request_case_material_collection(case.layout, BATCH, RWID, PROJECT, requested_at=NOW)
    screenshot = case.layout.root / "synthetic-material-detail.png"
    screenshot.write_bytes(b"synthetic full detail fixture")
    with gateway(case.layout, writer, "gw.add-detail:1"), entry():
        source.add_detail(case.layout, BATCH, RWID, full_fields(), source_url=f"https://source.example/#/xfjd/projectDetail?RWID={RWID}",
                          screenshot=screenshot, captured_at=NOW)
    with gateway(case.layout, writer, "gw.snapshot:1"), entry():
        return source.record_download_baseline(case.layout, BATCH, RWID, case.downloads)


# ---------------------------------------------------------------------------------------------------------------------------------------- A

def test_a1_the_round_request_material_fake_download_await_attach_succeeds_inside_the_gateway_guard(case):
    writer = bound_writer(_runtime(case.layout), DAY)
    baseline = _round(case, writer)
    _zip(case.downloads / "synthetic-case.zip")
    with gateway(case.layout, writer, "gw.await-download:1"), entry():
        done = _await(case, baseline)
    assert done["status"] == "ATTACHED"
    state = source._load_capture(case.layout, BATCH)[1]["records"][RWID]
    assert state["package"]["storedName"].startswith(f"{PROJECT}_案卷包_") and state["downloadDelivery"]["status"] == "READY"
    assert ws.load_waterline(case.layout)["cases"][PROJECT]["source"]["status"] == "PACKAGE_READY"
    assert not list(case.downloads.glob("*.zip"))                                           # the one ZIP was taken in, once


def test_a2_the_same_key_sent_again_writes_nothing_more(case):
    writer = bound_writer(_runtime(case.layout), DAY)
    baseline = _round(case, writer)
    _zip(case.downloads / "synthetic-case.zip")
    with gateway(case.layout, writer, "gw.await-download:same"), entry():
        assert _await(case, baseline)["status"] == "ATTACHED"
    after = _tree(case.layout.root)
    with pytest.raises(wg.GuardRefused) as again:
        with gateway(case.layout, writer, "gw.await-download:same"), entry():
            _await(case, baseline)
    assert again.value.code == "ORIGINAL_ACTION_ALREADY_RECORDED"                              # the guard never grants one key twice for a target
    assert _tree(case.layout.root) == after


def test_a3_without_the_gateway_guard_the_same_call_is_still_refused_before_it_waits_or_writes(case):
    writer = bound_writer(_runtime(case.layout), DAY)                                           # an execution is in flight in this root
    baseline = _round(case, writer)
    _zip(case.downloads / "synthetic-case.zip")
    before = _tree(case.layout.root)

    def never():
        raise AssertionError("the refusal must come before the wait")

    for session in (None, wg.WriterIdentity(actor="someone")):                                  # a bare call, and one that only names an actor
        with wg.session(session), pytest.raises(wg.GuardRefused) as refused:
            source.await_download(case.layout, BATCH, RWID, download_baseline=baseline, download_dir=case.downloads, allowed_download_dir=case.downloads,
                                  timeout_seconds=0, poll_seconds=0, stalled_after_seconds=30, stability_interval=0, sleep_fn=lambda _s: None,
                                  monotonic_fn=never, attach=True)
        assert refused.value.code == "WRITER_IDENTITY_UNKNOWN"
    assert _tree(case.layout.root) == before                                                    # zero effect: the ZIP, the batch state, the waterline


# ---------------------------------------------------------------------------------------------------------------------------------------- B

def test_b1_a_guard_on_other_targets_lends_no_identity(case):
    writer = bound_writer(_runtime(case.layout), DAY)
    baseline = _round(case, writer)
    _zip(case.downloads / "synthetic-case.zip")
    other = [wg.target_key("source-batch", "another-batch"), wg.target_key("source-case", "90000000999"), wg.target_key("case", "99999999T202600009")]
    before = _tree(case.layout.root)
    with gateway(case.layout, writer, "gw.other:1", targets=other), entry():
        assert _code(lambda: _await(case, baseline)) == "WRITER_IDENTITY_UNKNOWN"
        assert _code(lambda: wg.preflight(_runtime(case.layout), _targets(case.layout), action="x")) == "WRITER_IDENTITY_UNKNOWN"
    assert _tree(case.layout.root) == before


def test_b2_a_guard_on_another_data_root_lends_no_identity(case, tmp_path):
    writer = bound_writer(_runtime(case.layout), DAY)
    baseline = _round(case, writer)
    _zip(case.downloads / "synthetic-case.zip")
    other_layout = ws.ensure_workspace_layout(ws.BusinessLayout.from_root(tmp_path / "other-work"))
    other_writer = bound_writer(_runtime(other_layout), DAY, name="other")
    before = _tree(case.layout.root)
    with gateway(case.layout, other_writer, "gw.elsewhere:1", targets=_targets(case.layout), runtime=_runtime(other_layout)), entry():
        assert _code(lambda: _await(case, baseline)) == "WRITER_IDENTITY_UNKNOWN"             # same target keys, but a lock of another root authorises nothing here
    assert _tree(case.layout.root) == before


def _never():
    raise AssertionError("the refusal must come before the wait")


def test_b3_the_execution_of_the_outer_guard_is_the_only_one_that_can_be_inherited(case):
    runtime = _runtime(case.layout)
    writer = bound_writer(runtime, DAY)
    baseline = _round(case, writer)
    _zip(case.downloads / "synthetic-case.zip")
    second = bound_writer(runtime, "2099-08-22", name="second")                                  # another, valid execution of this root
    before = _tree(case.layout.root)
    with gateway(case.layout, writer, "gw.await-download:b3"):
        with wg.session(second):                                                                 # a nested call that names the other execution
            assert _code(lambda: wg.preflight(runtime, _targets(case.layout), action="x")) == "WRITER_IDENTITY_MISMATCH"
            assert _code(lambda: _await(case, baseline, monotonic_fn=_never)) == "WRITER_IDENTITY_MISMATCH"
    assert _tree(case.layout.root) == before


def test_b4_an_ended_execution_is_not_inherited_either(case):
    runtime = _runtime(case.layout)
    writer = bound_writer(runtime, DAY)
    baseline = _round(case, writer)
    _zip(case.downloads / "synthetic-case.zip")
    before = _tree(case.layout.root)
    with gateway(case.layout, writer, "gw.await-download:b4"), entry():
        nightly.bind_end(runtime, DAY, receipt="writer.json", state="ENDED", run_key=writer.run_key)       # ended while the step runs
        assert _code(lambda: wg.preflight(runtime, _targets(case.layout), action="x")) == "STALE_GENERATION"      # the pre-check already sees it
        assert _code(lambda: _await(case, baseline, monotonic_fn=_never)) == "STALE_GENERATION"
    assert _tree(case.layout.root) == before


def test_b5_an_outer_guard_that_names_no_writer_lends_none(case):
    runtime = _runtime(case.layout)
    with wg.guarded(runtime, _targets(case.layout), identity=None, action="maintenance.hold:1"):      # no execution in flight: allowed, and anonymous
        with entry():
            wg.preflight(runtime, _targets(case.layout), action="x")                                  # nothing in flight: passes as it always did
        bound_writer(runtime, DAY)                                                                 # an execution comes in flight while the anonymous guard is held
        with entry():
            assert _code(lambda: wg.preflight(runtime, _targets(case.layout), action="x")) == "WRITER_IDENTITY_UNKNOWN"


# ---------------------------------------------------------------------------------------------------------------------------------------- C

def test_c1_the_real_command_entry_inside_the_gateway_guard_attaches_once(case, tmp_path, monkeypatch, capfd):
    writer = bound_writer(_runtime(case.layout), DAY)
    baseline = _round(case, writer)
    _zip(case.downloads / "synthetic-case.zip")
    baseline_file = tmp_path / "baseline.json"
    baseline_file.write_text(json.dumps(baseline), encoding="utf-8")
    monkeypatch.setattr(ws, "resolve_workspace", lambda **_kw: (SimpleNamespace(download_dir=case.downloads), case.layout))
    argv = ["source", "await-download", "--batch-id", BATCH, "--rwid", RWID, "--download-baseline", str(baseline_file),
            "--timeout-seconds", "0", "--poll-seconds", "0", "--attach"]
    before = _tree(case.layout.root)
    assert registry_cli.main(argv) == 5                                                           # the bare entry: refused, nothing written
    assert _tree(case.layout.root) == before
    capfd.readouterr()
    with gateway(case.layout, writer, "gw.await-download:c1"):
        assert registry_cli.main(argv) == 0                                                       # the entry inside the gateway guard: the round goes on
    out = capfd.readouterr().out
    assert '"status": "ATTACHED"' in out
    assert source._load_capture(case.layout, BATCH)[1]["records"][RWID]["package"]["storedName"].startswith(f"{PROJECT}_案卷包_")


# ---------------------------------------------------------------------------------------------------------------------------------------- D

def test_d1_preflight_and_guarded_give_the_same_verdict_for_the_same_outer_guard(case):
    runtime = _runtime(case.layout)
    writer = bound_writer(runtime, DAY)
    mine = _targets(case.layout)
    covered_partly = [mine[0], wg.target_key("source-case", "90000000998")]
    for label, outer_targets, wanted, verdict in (("exact", mine, mine, "OK"), ("part of the targets", covered_partly, mine, "OK"),
                                                  ("none of them", [wg.target_key("source-batch", "x")], mine, "WRITER_IDENTITY_UNKNOWN")):
        with gateway(case.layout, writer, f"gw.d1:{label}", targets=outer_targets), entry():
            pre = _code(lambda: wg.preflight(runtime, wanted, action="x"))

            def land():
                with wg.guarded(runtime, wanted, action=f"inner.d1:{label}"):
                    pass

            guard = _code(land)
        assert (pre, guard) == (verdict, verdict), label                                          # never wider than the persist guard it announces

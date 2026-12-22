"""Boundary rework of the same-target guard (independent acceptance of the frozen 3fb4d83d candidate): one case number for every entry of a case,
mirror files written only by the verified execution, the legacy manual regular-night entry, a cloud write bound to its data root / table / exact
key / current generation, and re-entry that re-checks the writer.

Real project entries (public functions and the CLI), temporary synthetic data roots, a capture-only stand-in for the external service. Nothing
here touches the formal data root, a login, the formal ledger or a real cloud.
"""

from __future__ import annotations

import json
import multiprocessing as mp
import os
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

import scripts.feishu_source_sync as sync
import scripts.nightly as nightly
import scripts.source_intake as source
import scripts.workspace_state as ws
import scripts.write_guard as wg

from scripts import test_workspace_source as fixture
from scripts.test_feishu_mirror import Cloud as MirrorCloud, _ledger, _rows, _run as mirror_run, contract  # noqa: F401 - the contract fixture
from scripts.test_nightly import T, _night, end_run
from scripts.testlib_manual import bound_writer, maintenance_grant

SCRIPTS = Path(__file__).resolve().parent
CLI = SCRIPTS / "testlib_host_launcher.py"      # r9: the real entry run as a trusted host would (reference record verifier installed)
CTX = mp.get_context("spawn")
A_NO, B_NO = fixture.PROJECT_A, fixture.PROJECT_B


class _Host:
    def verify(self, identity, targets):  # noqa: ARG002 - stand-in trusted host, only to put a regular-lane execution into the record
        from scripts.testlib_manual import INERT_SCHEDULED
        return INERT_SCHEDULED


def _code(work):
    try:
        work()
    except wg.GuardRefused as error:
        return error.code
    return "OK"


# ------------------------------------------------------------------------------------------------------------------ one case number for every entry

def _hold_case(runtime: str, project: str, held: str, release: str) -> None:
    with wg.guarded(Path(runtime), [wg.target_key("case", project)], action="holder", journal=False):
        Path(held).touch()
        for _ in range(600):
            if Path(release).exists():
                return
            import time

            time.sleep(0.05)


def _wait(path: Path) -> None:
    import time

    for _ in range(400):
        if path.exists():
            return
        time.sleep(0.05)
    raise TimeoutError(path)


def _setup_two_cases(tmp_path: Path):
    layout = ws.ensure_workspace_layout(ws.BusinessLayout.from_root(tmp_path / "business"))
    downloads = tmp_path / "downloads"
    (downloads / "one").mkdir(parents=True)
    (downloads / "two").mkdir()
    same, other = "synthetic-rwid-one", "synthetic-rwid-two"
    fixture._begin_and_stabilize(layout, [fixture._record(same, A_NO), fixture._record(other, B_NO)])
    first = fixture._bound_download_baseline(layout, "fixture-batch", same, downloads / "one")
    second = fixture._bound_download_baseline(layout, "fixture-batch", other, downloads / "two")
    z_one, z_two = downloads / "one" / "attach.zip", downloads / "two" / "attach.zip"
    fixture._write_zip(z_one, {"synthetic-a.txt": b"synthetic A"})
    fixture._write_zip(z_two, {"synthetic-b.txt": b"synthetic B"})
    return layout, downloads, same, other, first, second, z_one, z_two


def _attach(layout, rwid, package, baseline, **kwargs):
    result = source.attach_package(layout, "fixture-batch", rwid, package, download_baseline=baseline, allowed_download_dir=package.parent,
                                   stability_interval=0, **kwargs)
    return result["records"][rwid]["package"]["storedName"]


def test_every_path_of_one_case_meets_on_the_verified_case_number_and_other_cases_and_manual_values_stay_free(tmp_path):
    layout, downloads, same, other, first, second, z_one, z_two = _setup_two_cases(tmp_path)
    runtime = tmp_path / "business" / "运行记录"
    held, release = tmp_path / "held", tmp_path / "release"
    holder = CTX.Process(target=_hold_case, args=(str(runtime), A_NO, str(held), str(release)))
    holder.start()
    try:
        _wait(held)
        config = tmp_path / "workspace.toml"
        ws.configure_workspace(work_root=layout.root, download_dir=z_one.parent, config_path=config)
        snapshots = list((layout.batch_dir("fixture-batch") / "下载基线").rglob("*.json"))
        for explicit in (A_NO, None):                                                    # the optional case number omitted is the same case
            kwargs = {"project_no": explicit} if explicit else {}
            assert _code(lambda: _attach(layout, same, z_one, first, **kwargs)) == "TARGET_BUSY" and z_one.exists()
        assert _code(lambda: source.record_download_baseline(layout, "fixture-batch", same, z_one.parent,
                                                             observed_at="2099-08-21T10:05:00+08:00")) == "TARGET_BUSY"
        assert list((layout.batch_dir("fixture-batch") / "下载基线").rglob("*.json")) == snapshots     # no download baseline written for the held case
        command = [sys.executable, "-B", "-X", "utf8", str(CLI), "source", "attach-package", "--workspace-config", str(config), "--batch-id", "fixture-batch",
                   "--rwid", same, "--download", str(z_one), "--download-baseline", str(layout.root / first["relativePath"]),
                   "--maintenance-authorization", maintenance_grant(runtime)]
        for extra in ([], ["--project-no", A_NO]):
            done = subprocess.run([*command, *extra], capture_output=True, text=True, encoding="utf-8", timeout=60, cwd=SCRIPTS.parent)
            assert done.returncode == 5 and "TARGET_BUSY" in done.stderr and z_one.exists()
        assert ws.load_waterline(layout)["cases"][A_NO]["source"]["status"] != "PACKAGE_READY"
        # another case and the manual values of the held case's neighbours keep going while A is held
        name = _attach(layout, other, z_two, second, project_no=B_NO)
        assert name.startswith(B_NO) and not z_two.exists()
        ws.upsert_case(layout, "99999999T209900003", state="DISCOVERED", manualNote="人工值")      # a manual maintenance writer of an unrelated case
        assert ws.load_waterline(layout)["cases"]["99999999T209900003"]["manualNote"] == "人工值"
    finally:
        release.touch()
        holder.join(30)
        if holder.is_alive():
            holder.terminate()
    assert holder.exitcode == 0
    name = _attach(layout, same, z_one, first)                                           # released: the omitted-number path now works once
    assert name.startswith(A_NO) and not z_one.exists()
    assert ws.load_waterline(layout)["cases"][A_NO]["source"]["status"] == "PACKAGE_READY"


# ------------------------------------------------------------------------------------------------------------------ mirror files: the verified execution only

@pytest.mark.real_host_authority
def test_mirror_snapshots_are_written_only_by_the_verified_execution_and_the_daily_manual_mirror_stays_open(tmp_path, contract):  # noqa: F811
    root = tmp_path / "root"
    runtime = root / "运行记录"
    day = "2099-08-21"
    wg.install_host_authority(_Host())
    nightly.begin(runtime, now=datetime.fromisoformat(day + "T04:45:00+08:00"))
    bound = nightly.bind(runtime, day, session_id="mirror-thread", receipt="mirror.json", runner_pid=os.getpid(), now=datetime.fromisoformat(day + "T04:46:00+08:00"))
    wg.install_host_authority(None)                                                      # the production view: no trusted host any more
    run_key = nightly.execution_key(bound["execution"])
    cloud, ledger = MirrorCloud(_rows()), _ledger(tmp_path)
    folder = runtime / "飞书镜像"
    for who in (None, wg.WriterIdentity(lane=day, run_key=run_key)):                      # direct call, with and without a session identity: the same rule as the CLI
        if who is None:
            outcome = _code(lambda: mirror_run(contract, cloud, tmp_path, day, ledger, tag="pre", run_key=run_key))
        else:
            with wg.session(who):
                outcome = _code(lambda: mirror_run(contract, cloud, tmp_path, day, ledger, tag="pre", run_key=run_key))
        assert outcome == "NO_HOST_AUTHORITY"
    assert not folder.exists() or not list(folder.rglob("*写前*")) and not list(folder.rglob("每日快照"))   # nothing landed
    assert _code(lambda: mirror_run(contract, cloud, tmp_path, day, ledger, tag="pre", run_key="someone-elses-label-1")) == "WRITER_IDENTITY_UNKNOWN"
    assert not cloud.writes
    # the independent daily (manual) mirror is another thing: open, and the unrelated label on a lane with no execution is not blocked either
    assert _code(lambda: mirror_run(contract, cloud, tmp_path, "2099-08-22", ledger)) == "OK"
    assert _code(lambda: mirror_run(contract, cloud, tmp_path, "2099-08-22", ledger, tag="pre", run_key="manual-label-1")) == "OK"
    assert not cloud.writes


def test_mirror_snapshot_of_a_bound_execution_lands_for_the_current_generation_and_not_for_a_stale_one(tmp_path, contract):  # noqa: F811
    root = tmp_path / "root"
    runtime = root / "运行记录"
    day = "2099-08-21"
    nightly.begin(runtime, now=datetime.fromisoformat(day + "T04:45:00+08:00"))
    first = nightly.execution_key(nightly.bind(runtime, day, session_id="s-one", receipt="one.json", runner_pid=4_000_001,
                                               now=datetime.fromisoformat(day + "T04:46:00+08:00"))["execution"])
    cloud, ledger = MirrorCloud(_rows()), _ledger(tmp_path)
    result = mirror_run(contract, cloud, tmp_path, day, ledger, tag="pre", run_key=first)      # the current execution (inert host stand-in): lands
    assert len(result["tables"]) == 2 and all(Path(t["snapshotFile"]).is_file() for t in result["tables"])
    end_run(runtime, day, receipt="one.json", state="LOST")
    second = nightly.execution_key(nightly.bind(runtime, day, session_id="s-two", receipt="two.json", runner_pid=4_000_002,
                                                now=datetime.fromisoformat(day + "T04:47:00+08:00"))["execution"])
    assert second != first
    assert _code(lambda: mirror_run(contract, cloud, tmp_path, day, ledger, tag="post", run_key=first)) == "STALE_GENERATION"
    assert _code(lambda: mirror_run(contract, cloud, tmp_path, day, ledger, tag="pre", run_key=second)) == "OK"


# ------------------------------------------------------------------------------------------------------------------ a cloud write: root, table, exact key, generation

class _Runner:
    def __init__(self, label: str = ""):
        self.label, self.calls = label, []

    def __call__(self, argv, **_):
        self.calls.append(list(argv))
        return SimpleNamespace(returncode=0, stdout=json.dumps({"ok": True, "data": {"record": {"record_id": "recSYNTHETIC0001"}}}), stderr="")


BASE, TABLE, ROW = "bascSynthetic", "tblSynthetic", "recSYNTHETIC0001"


def _present(request, identity):
    """Test helper (r5): every cloud write of this test is made as ``identity`` (an anonymous cloud write is refused); undone at teardown."""
    token = wg._IDENTITY.set(identity)
    request.addfinalizer(lambda: wg._IDENTITY.reset(token))


def _transport(runner):
    return sync.LarkCliTransport("/x/unused-cli", "synthetic", "user", runner=runner)


def test_a_cloud_write_needs_the_exact_root_table_and_key_lock_and_a_declared_scope(tmp_path, request):
    runtime_a, runtime_b = tmp_path / "work-a" / "运行记录", tmp_path / "work-b" / "运行记录"
    ledger_a, ledger_b = sync.Ledger(runtime_a / "ledger"), sync.Ledger(runtime_b / "ledger")
    runner = _Runner()
    transport = _transport(runner)
    mine = sync.guard_targets(BASE, TABLE, record_id=ROW)
    other_table = sync.guard_targets(BASE, "tblOther", record_id=ROW)
    other_row = sync.guard_targets(BASE, TABLE, record_id="recOther")
    with wg.guarded(runtime_a, mine, action="a", journal=False):
        assert _code(lambda: transport.upsert(BASE, TABLE, ROW, {"f": 1})) == "TRANSPORT_ROOT_UNBOUND"        # no declared data root
        with sync.write_scope(ledger_b.root):                                                                 # the other data root holds nothing
            assert _code(lambda: transport.upsert(BASE, TABLE, ROW, {"f": 1})) == "GUARD_NOT_HELD"
        with sync.write_scope(ledger_a.root):
            assert _code(lambda: transport.upsert(BASE, "tblOther", ROW, {"f": 1})) == "GUARD_NOT_HELD"          # another table, same record id
            assert _code(lambda: transport.upsert(BASE, TABLE, "recOther", {"f": 1})) == "GUARD_NOT_HELD"        # another record
            assert _code(lambda: transport.create_record(BASE, TABLE, {"f": 1})) == "TRANSPORT_TARGET_UNKNOWN"   # a create names no stable key
        with sync.write_scope(ledger_a.root, stable="某个稳定键"):
            assert _code(lambda: transport.create_record(BASE, TABLE, {"f": 1})) == "TRANSPORT_PAYLOAD_KEY_UNBOUND"  # a key declared but not where the payload carries it
        with sync.write_scope(ledger_a.root, stable="某个稳定键", key_field="f"):
            assert _code(lambda: transport.create_record(BASE, TABLE, {"f": "某个稳定键"})) == "GUARD_NOT_HELD"       # its stable-key target is not held
        assert runner.calls == []                                                                                # nothing reached the service
        with sync.write_scope(ledger_a.root):
            assert _code(lambda: transport.upsert(BASE, TABLE, ROW, {"f": 1})) == "WRITER_IDENTITY_UNKNOWN"      # r5: the exact target and scope, but an anonymous writer
        assert runner.calls == []
        _present(request, bound_writer(runtime_a))
        with sync.write_scope(ledger_a.root):
            assert _code(lambda: transport.upsert(BASE, TABLE, ROW, {"f": 1})) == "OK"                           # the exact target, root and scope, the writer named
    assert len(runner.calls) == 1
    with wg.guarded(runtime_a, other_table + other_row, action="b", journal=False), sync.write_scope(ledger_a.root):
        assert _code(lambda: transport.upsert(BASE, TABLE, ROW, {"f": 2})) == "GUARD_NOT_HELD"                   # other tables/keys' locks never authorise it
    stable = sync.guard_targets(BASE, TABLE, stable="稳定键一")
    with wg.guarded(runtime_a, stable, action="c", journal=False):
        with sync.write_scope(ledger_a.root, stable="稳定键一", key_field="f"):
            assert _code(lambda: transport.create_record(BASE, TABLE, {"f": "稳定键一"})) == "OK"
        with sync.write_scope(ledger_b.root, stable="稳定键一", key_field="f"):
            assert _code(lambda: transport.create_record(BASE, TABLE, {"f": "稳定键一"})) == "GUARD_NOT_HELD"
    assert len(runner.calls) == 2
    # the declared key must be the key the actual payload carries: another key's value under this key's lock never reaches the service
    with wg.guarded(runtime_a, stable, action="d", journal=False), sync.write_scope(ledger_a.root, stable="稳定键一", key_field="f"):
        for bad in ({"f": "稳定键二"}, {"g": "稳定键一"}, {}, {"f": ["稳定键二"]}, {"f": None}):
            assert _code(lambda: transport.create_record(BASE, TABLE, bad)) == "TRANSPORT_PAYLOAD_KEY_MISMATCH"
        assert _code(lambda: transport.create_record(BASE, TABLE, {"f": ["稳定键一"]})) == "OK"                  # a single-option cell still carries it
    with wg.guarded(runtime_a, stable, action="e", journal=False), sync.write_scope(ledger_a.root, stable="稳定键一", key_of=lambda p: p.get("a") and p["a"] + p.get("b", "")):
        assert _code(lambda: transport.create_record(BASE, TABLE, {"a": "稳定键", "b": "一"})) == "OK"          # a derived key (month + brigade style)
        assert _code(lambda: transport.create_record(BASE, TABLE, {"a": "稳定键", "b": "二"})) == "TRANSPORT_PAYLOAD_KEY_MISMATCH"
    assert len(runner.calls) == 4


def _manual_lane(tmp_path: Path):
    runtime = tmp_path / "work-a" / "运行记录"
    day, lane = "2026-12-22", "2026-12-22@m1"
    _night(runtime, day)
    assert nightly.begin(runtime, now=T(day + "T05:45:00"), manual="m1", day=day)["status"] == "STARTED"

    def bind(name):
        return nightly.execution_key(nightly.bind(runtime, lane, session_id=f"{name}-session", receipt=f"{name}.json", runner_pid=4_000_007,
                                                  now=T(day + "T05:46:00"))["execution"])
    return runtime, lane, bind


def test_reentry_checks_the_writer_the_generation_and_the_transport_again_and_keeps_the_outer_state(tmp_path):
    runtime, lane, bind = _manual_lane(tmp_path)
    original_key = bind("original")
    original = wg.WriterIdentity(lane=lane, run_key=original_key)
    wrong = wg.WriterIdentity(lane=lane, run_key=original_key + "-wrong")
    runner = _Runner()
    transport = _transport(runner)
    ledger = sync.Ledger(runtime / "ledger")
    key = ledger.target_key(BASE, TABLE, ROW)
    target = wg.target_key("feishu-ledger", key)

    def dispatch(text):
        with ledger.locks([key], "reentry", kind=sync.SYNC_ACTION), sync.write_scope(ledger.root):
            transport.upsert(BASE, TABLE, ROW, {"label": text})

    with wg.session(wrong):                                                              # a fresh acquisition by a wrong identity
        assert _code(lambda: dispatch("fresh-wrong")) == "STALE_GENERATION"
    with wg.guarded(runtime, [target], action="outer", identity=original, journal=False) as outer:
        assert _code(lambda: dispatch("legit-nested-inherits-outer")) == "OK"             # no session: the nested call writes as the outer writer
        with wg.session(original):
            assert _code(lambda: dispatch("legit-nested-same-identity")) == "OK"
        with wg.session(wrong):                                                          # same thread, same root and target, but another writer
            assert _code(lambda: dispatch("nested-wrong")) == "STALE_GENERATION"
        with wg.session(wg.WriterIdentity(lane=lane, run_key="some-other-key")):
            assert _code(lambda: dispatch("nested-unknown-key")) == "STALE_GENERATION"
        assert wg.holds(target) and outer.settled is False                                # a refused re-entry leaves the outer guard untouched
        # the lane moves on while the outer lock is still held: its writer is stale before any real transport call
        assert end_run(runtime, lane, receipt="original.json", state="LOST")["status"] == "RECORDED"
        replacement_key = bind("replacement")
        assert replacement_key != original_key
        before = len(runner.calls)
        with wg.session(original):
            assert _code(lambda: dispatch("old-generation-with-session")) == "STALE_GENERATION"
        assert _code(lambda: dispatch("old-generation-inherited")) == "STALE_GENERATION"     # not even the inherited identity may write now
        assert _code(lambda: transport.upsert(BASE, TABLE, ROW, {"label": "direct"})) == "TRANSPORT_ROOT_UNBOUND"
        with sync.write_scope(ledger.root):
            assert _code(lambda: transport.upsert(BASE, TABLE, ROW, {"label": "direct-scoped"})) == "STALE_GENERATION"   # the transport itself re-checks
        assert len(runner.calls) == before
        assert wg.holds(target)                                                           # and the outer lock is still the outer's
    assert not wg.holds(target)
    current = wg.WriterIdentity(lane=lane, run_key=replacement_key)
    with wg.session(current):
        assert _code(lambda: dispatch("current-generation")) == "OK"
    sent = [json.loads(call[call.index("--json") + 1])["label"] for call in runner.calls]
    assert sent == ["legit-nested-inherits-outer", "legit-nested-same-identity", "current-generation"]


def test_the_outer_lock_stays_through_the_callers_readback_and_commit_and_is_released_on_error(tmp_path, request):
    runtime = tmp_path / "work-a" / "运行记录"
    _present(request, bound_writer(runtime))
    ledger = sync.Ledger(runtime / "ledger")
    runner = _Runner()
    transport = _transport(runner)
    key = ledger.target_key(BASE, TABLE, ROW)
    target = wg.target_key("feishu-ledger", key)
    other = wg.target_key("feishu-ledger", ledger.target_key(BASE, TABLE, "recOther"))
    answers: dict[str, str] = {}

    def peer(tag: str, who: str):
        def work():
            try:
                with wg.guarded(runtime, [who], action=f"peer-{tag}", wait=0, journal=False):
                    answers[tag] = "admitted"
            except wg.GuardRefused as error:
                answers[tag] = error.code
        thread = threading.Thread(target=work)
        thread.start()
        thread.join()
        return answers[tag]

    with wg.guarded(runtime, [target], action="caller", journal=False):
        with ledger.locks([key], "send", kind=sync.SYNC_ACTION), sync.write_scope(ledger.root):
            transport.upsert(BASE, TABLE, ROW, {"label": "one"})
        assert peer("after-inner-release", target) == "TARGET_BUSY"                      # the inner unlock does not free the caller's read-back window
        assert peer("other-row", other) == "admitted"                                    # another target is never blocked
        assert wg.holds(target)
    assert peer("after-commit", target) == "admitted"                                    # the caller's own commit/unlock frees it
    with pytest.raises(RuntimeError):                                                    # an exception inside the window releases everything
        with wg.guarded(runtime, [target], action="caller-2", journal=False):
            with ledger.locks([key], "send-2", kind=sync.SYNC_ACTION), sync.write_scope(ledger.root):
                raise RuntimeError("boom")
    assert not wg.holds(target) and peer("after-error", target) == "admitted"
    with wg.guarded(runtime, [target], action="caller-3", journal=False):                # an error of a nested call does not release the outer
        with pytest.raises(RuntimeError), ledger.locks([key], "send-3", kind=sync.SYNC_ACTION):
            raise RuntimeError("inner boom")
        assert wg.holds(target) and peer("outer-after-inner-error", target) == "TARGET_BUSY"
    assert len(runner.calls) == 1


def test_a_nested_call_never_swaps_an_execution_identity_and_never_drops_to_anonymous(tmp_path):
    runtime, lane, bind = _manual_lane(tmp_path)
    key = bind("only")
    mine = wg.WriterIdentity(lane=lane, run_key=key)
    target = wg.target_key("synthetic", "nested")
    with wg.guarded(runtime, [target], action="outer", identity=mine, journal=False) as outer:
        with wg.guarded(runtime, [target], action="inner", journal=False) as inner:           # anonymous nested call: runs as the outer writer
            assert inner is outer and inner.identity == mine
        assert _code(lambda: _enter(runtime, target, wg.WriterIdentity(actor="someone"))) == "WRITER_IDENTITY_MISMATCH"   # a manual identity cannot replace the execution
        assert _code(lambda: _enter(runtime, target, mine)) == "OK"
    with pytest.raises(wg.GuardRefused, match="WRITER_IDENTITY_UNKNOWN"):                     # on a lane with a live execution a fresh anonymous writer is still refused
        with wg.guarded(runtime, [wg.lane_target(lane)], action="anon", journal=False):
            raise AssertionError("not reached")
    # lane-less manual maintenance on an unrelated target is not blocked
    with wg.guarded(runtime, [wg.target_key("synthetic", "maintenance")], action="manual", identity=wg.WriterIdentity(actor="person"), journal=False):
        pass


def _enter(runtime, target, identity):
    with wg.guarded(runtime, [target], action="inner-2", identity=identity, journal=False):
        return None


# ------------------------------------------------------------------------------------------------------------------ source-sync creates: dict stable key, payload bound, ledger closed

def _v3(tmp_path, monkeypatch):
    """The source-sync engine tests' own setup: an isolated test ledger and no user-acceptance gate (same as that module's autouse fixture)."""
    from scripts import test_feishu_source_sync as v3

    monkeypatch.setattr(sync, "require_user_acceptance_for_release", lambda spec, path: None)
    real_run = sync.run

    def run_isolated(spec_path, **kw):
        if kw.get("ledger_dir") is not None and json.loads(Path(spec_path).read_text(encoding="utf-8")).get("mode") != "plan":
            sync.Ledger(kw["ledger_dir"]).initialize()
        return real_run(spec_path, **kw, isolated_test_ledger=True)

    monkeypatch.setattr(sync, "run", run_isolated)
    return v3


def _authorising(v3, mutate=None):
    class T(v3.MemoryTransport):
        def create_record(self, base, table, fields):
            if mutate:
                fields = mutate(fields)
            sync._authorise_cloud_write(base, table, create=True, what="synthetic create", payload=fields)       # the transport's own pre-send check
            return super().create_record(base, table, fields)
    return T()


def test_a_source_sync_create_declares_its_dict_stable_key_and_is_sent_only_when_the_payload_carries_it(tmp_path, monkeypatch, request):
    v3 = _v3(tmp_path, monkeypatch)
    _present(request, bound_writer(tmp_path))
    contract, ledger = v3.make_v3_contract(tmp_path), tmp_path / "ledger"
    transport = _authorising(v3)
    report = v3._run_v3(v3.v3_spec(tmp_path, contract, [v3._wire_case()]), transport, ledger, execute=True)
    assert report["status"] == "OK" and report["records"][0]["status"] == "CREATED_VERIFIED" and len(transport.creates) == 1


def test_a_source_sync_create_refused_before_sending_leaves_no_pending_intent_and_no_request(tmp_path, monkeypatch, request):
    v3 = _v3(tmp_path, monkeypatch)
    _present(request, bound_writer(tmp_path))
    contract, ledger = v3.make_v3_contract(tmp_path), tmp_path / "ledger"
    other = "32002299C202699999"
    transport = _authorising(v3, mutate=lambda fields: {**fields, v3.KEY: other})               # the payload carries another key than the lock's
    with pytest.raises(sync.RuntimeSyncError) as failed:
        v3._run_v3(v3.v3_spec(tmp_path, contract, [v3._wire_case()]), transport, ledger, execute=True)
    assert not transport.creates and "GUARD_REFUSED_NOT_SENT" in str(failed.value)
    key = sync.Ledger.target_key(v3.BASE, v3.CASE, "create:32002299C202600001")
    assert sync.Ledger(ledger).state(key)["state"] == "CLEAR"                                  # a terminal "not attempted": nothing pending, nothing to reconcile
    again = v3._run_v3(v3.v3_spec(tmp_path, contract, [v3._wire_case()], log="log2"), v3.MemoryTransport(), ledger, execute=True)
    assert again["records"][0]["status"] == "CREATED_VERIFIED"                                  # so the exact target is free to be created properly afterwards


# ------------------------------------------------------------------------------------------------------------------ mirror: numbered manual sub-lanes

def test_a_mirror_snapshot_presenting_the_old_key_of_a_numbered_manual_lane_is_refused_though_only_the_date_is_passed(tmp_path, contract):  # noqa: F811
    runtime = tmp_path / "root" / "运行记录"
    day, lane = "2026-12-22", "2026-12-22@m1"
    _night(runtime, day)
    assert nightly.begin(runtime, now=T(day + "T05:45:00"), manual="m1", day=day)["status"] == "STARTED"
    bind = lambda name: nightly.execution_key(nightly.bind(runtime, lane, session_id=f"{name}-session", receipt=f"{name}.json", runner_pid=4_000_007,  # noqa: E731
                                                           now=T(day + "T05:46:00"))["execution"])
    first = bind("first")
    cloud, ledger = MirrorCloud(_rows()), _ledger(tmp_path)
    mirror_run_in = lambda key, tag="pre", **extra: mirror_run(contract, cloud, tmp_path, day, ledger, tag=tag, run_key=key, **extra)  # noqa: E731
    result = mirror_run_in(first)                                                        # the lane's current execution lands, naming only the date
    assert len(result["tables"]) == 2
    end_run(runtime, lane, receipt="first.json", state="LOST")
    second = bind("second")
    folder = runtime / "飞书镜像"
    before = sorted(p.name for p in folder.rglob("*") if p.is_file())
    assert _code(lambda: mirror_run_in(first, "post")) == "STALE_GENERATION"             # the old generation: refused with only the date given, nothing written
    assert _code(lambda: mirror_run_in(first, "post", lane=lane)) == "STALE_GENERATION"
    assert sorted(p.name for p in folder.rglob("*") if p.is_file()) == before
    assert _code(lambda: mirror_run_in(second, "pre")) == "OK"
    # a plain label that no execution carries on a day whose numbered lane has a live execution is an anonymous writer: refused
    assert _code(lambda: mirror_run_in("someone-elses-label-9", "pre")) == "WRITER_IDENTITY_UNKNOWN"
    assert not cloud.writes


# r8: a spawned child process has no conftest fixture: it runs the real manual verifier with the ambient maintenance lane, like its parent test
from scripts.testlib_manual import ambient_maintenance  # noqa: E402

ambient_maintenance()

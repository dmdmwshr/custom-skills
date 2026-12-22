"""Same-target write guard: real processes, real project entries, synthetic data roots, a simulated external service.

Nothing here touches the formal data root, the formal ledger, a login or a real cloud. The cloud is the repository's own FakeService
behind the real ``LarkCliTransport``; the data roots are ``tmp_path``. Windows kernel locks use the same tests (``msvcrt``).
"""

from __future__ import annotations

import json
import multiprocessing as mp
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import scripts.feishu_source_sync as sync
import scripts.nightly as nightly
import scripts.workspace_state as ws
import scripts.write_guard as wg

from scripts.test_nightly import T, _night
from scripts.testlib_manual import Tty, grant, maintenance_grant

SCRIPTS = Path(__file__).resolve().parent
CLI = SCRIPTS / "testlib_host_launcher.py"      # r9: the real entry run as a trusted host would (reference record verifier installed)
A, B, C = (wg.target_key("synthetic", name) for name in ("target-A", "target-B", "target-C"))
CTX = mp.get_context("spawn")


def cli(*args: str, config: Path | None = None) -> tuple[int, str, str]:
    """The real project entry in a fresh process: no inert host stand-in, no test switch - exactly what production runs."""
    command = [sys.executable, "-B", "-X", "utf8", str(CLI), *args]
    if config is not None:
        command += ["--workspace-config", str(config)]
    done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=60, cwd=SCRIPTS.parent)
    return done.returncode, done.stdout, done.stderr


def synthetic_workspace(tmp_path: Path) -> tuple[Path, Path]:
    root, downloads, config = tmp_path / "业务根", tmp_path / "下载", tmp_path / "workspace.toml"
    root.mkdir()
    downloads.mkdir()
    code, out, err = cli("workspace", "configure", "--work-root", str(root), "--download-dir", str(downloads), "--workspace-config", str(config))
    assert code == 0, err
    return root, config


# ------------------------------------------------------------------------------------------------------------------ contract: phases

def _holder(runtime: str, stages, advance, effects: str, crash: bool = False) -> None:
    """Writes one effect under the guard and stops at every point of the window so a competitor can try."""
    def pause(label: str) -> None:
        stages.put((label, os.getpid()))
        if not advance.wait(15):
            raise RuntimeError("parent did not release the phase")
        advance.clear()

    path = Path(effects)
    try:
        with wg.guarded(Path(runtime), [A], action="A-once", identity=wg.WriterIdentity(actor="holder")) as guard:
            line = b"A-once\n"
            guard.expect_append(path, line)
            pause("intent_durable")
            with path.open("ab") as stream:
                stream.write(line)
                stream.flush()
                os.fsync(stream.fileno())
            if crash:
                os._exit(83)
            pause("actual_write")
            assert path.read_bytes() == line
            pause("actual_readback")
            guard.settle_from_effects()
            pause("committed_before_unlock")
        stages.put(("released", os.getpid()))
    except BaseException as error:  # noqa: BLE001 - reported to the parent
        stages.put((f"{type(error).__name__}:{error}", os.getpid()))
        raise


def _contender(runtime: str, commands, answers) -> None:
    def attempt(targets, action, who="competitor"):
        try:
            with wg.guarded(Path(runtime), targets, action=action, identity=wg.WriterIdentity(actor=who)) as guard:
                guard.began = True
                guard.settle("APPLIED", f"{action} done")
                return "APPLIED"
        except wg.GuardRefused as error:
            return error.code

    for command in iter(commands.get, None):
        kind, _, serial = command.partition(":")
        answers.put((command, {"same": lambda: attempt([A], f"A-other-{serial}"), "other": lambda: attempt([B], f"B-once-{serial}"),
                               "both": lambda: attempt([B, A], f"AB-once-{serial}")}[kind](), os.getpid()))


@pytest.mark.real_host_authority
def test_same_target_stays_exclusive_from_intent_to_commit_and_other_targets_are_never_blocked(tmp_path):
    runtime = tmp_path / "运行记录"
    stages, commands, answers, advance = CTX.Queue(), CTX.Queue(), CTX.Queue(), CTX.Event()
    effects = tmp_path / "effects.txt"
    holder = CTX.Process(target=_holder, args=(str(runtime), stages, advance, str(effects)))
    peer = CTX.Process(target=_contender, args=(str(runtime), commands, answers))
    holder.start()
    peer.start()
    seen = []
    try:
        for phase in ("intent_durable", "actual_write", "actual_readback", "committed_before_unlock"):
            label, pid = stages.get(timeout=20)
            assert (label, pid) == (phase, holder.pid)
            commands.put(f"same:{phase}")
            commands.put(f"both:{phase}")
            same, both = answers.get(timeout=20), answers.get(timeout=20)
            assert same[1] == "TARGET_BUSY" and both[1] == "TARGET_BUSY" and same[2] == peer.pid != holder.pid      # a different OS process, every point
            commands.put(f"other:{phase}")
            other = answers.get(timeout=20)
            assert other[1] == "APPLIED"                                                                           # another target is not blocked
            seen.append(phase)
            advance.set()
        assert stages.get(timeout=20)[0] == "released"
    finally:
        commands.put(None)
        advance.set()
        for child in (holder, peer):
            child.join(10)
            if child.is_alive():
                child.terminate()
                child.join()
    assert holder.exitcode == 0 and peer.exitcode == 0 and seen == ["intent_durable", "actual_write", "actual_readback", "committed_before_unlock"]
    assert effects.read_bytes() == b"A-once\n"                                                                      # exactly one real effect
    with wg.guarded(runtime, [A], action="A-after") as guard:                                                      # free once committed and unlocked
        guard.began = True
        guard.settle("APPLIED", "after")
    with pytest.raises(wg.GuardRefused, match="ORIGINAL_ACTION_ALREADY_RECORDED"):                                  # the original key is never granted twice
        with wg.guarded(runtime, [A], action="A-once"):
            pass


@pytest.mark.real_host_authority
def test_crash_after_the_effect_blocks_next_day_until_a_read_only_reconcile_of_the_exact_original(tmp_path):
    runtime, effects = tmp_path / "运行记录", tmp_path / "effects.txt"
    stages, advance = CTX.Queue(), CTX.Event()
    child = CTX.Process(target=_holder, args=(str(runtime), stages, advance, str(effects), True))
    child.start()
    assert stages.get(timeout=20)[0] == "intent_durable"
    advance.set()
    child.join(20)
    assert child.exitcode == 83                                                      # real process death after the effect, before any read-back
    assert [i["action"] for i in wg.pending_intents(runtime, A)] == ["A-once"]
    for other_day in ("same-day", "next-day"):                                       # the journal is keyed by the target, not by the business day
        with pytest.raises(wg.GuardRefused, match="ORIGINAL_EFFECT_UNKNOWN"):
            with wg.guarded(runtime, [A], action=f"A-{other_day}", identity=wg.WriterIdentity(actor="next")):
                pytest.fail("a new write must not start while the original effect is unknown")
    with wg.guarded(runtime, [B], action="B-while-A-pending") as guard:              # a different target carries on
        guard.began = True
        guard.settle("APPLIED", "b")
    with pytest.raises(wg.GuardRefused, match="EXACT_ORIGINAL_INTENT_NOT_FOUND"):
        wg.reconcile(runtime, A, "not-the-original", stop=None)
    # an original writer on another host / unknown liveness is not proven stopped by anything but an exact proof
    journal = wg._journal_path(runtime, A)
    lines = [json.loads(x) for x in journal.read_text(encoding="utf-8").splitlines()]
    for line in lines:
        if line["event"] == "intent":
            line.update(host="elsewhere", pid=1, writer="elsewhere#e1")
    journal.write_text("".join(json.dumps(x, ensure_ascii=False, sort_keys=True) + "\n" for x in lines), encoding="utf-8")
    with pytest.raises(wg.GuardRefused, match="ORIGINAL_WRITER_NOT_PROVEN_STOPPED"):
        wg.reconcile(runtime, A, "A-once", stop=None)
    with pytest.raises(wg.GuardRefused, match="ORIGINAL_WRITER_NOT_PROVEN_STOPPED"):
        wg.reconcile(runtime, A, "A-once", stop=wg.StopProof("elsewhere#e1", True, False))          # children not proven
    with pytest.raises(wg.GuardRefused, match="ORIGINAL_WRITER_NOT_PROVEN_STOPPED"):
        wg.reconcile(runtime, A, "A-once", stop=wg.StopProof("someone-else", True, True))           # not the same writer
    good = wg.StopProof("elsewhere#e1", True, True)
    with pytest.raises(wg.GuardRefused, match="ORIGINAL_EFFECT_UNKNOWN"):                           # effect cannot be read: stays pending
        wg.reconcile(runtime, A, "A-once", stop=good, readback=lambda original: ("UNKNOWN", "cloud unreadable"))
    assert wg.reconcile(runtime, A, "A-once", stop=good) == "APPLIED"                              # file expectation read back: line present once
    assert wg.pending_intents(runtime, A) == []
    with pytest.raises(wg.GuardRefused, match="ORIGINAL_ACTION_ALREADY_RECORDED"):                  # the original is never replayed
        with wg.guarded(runtime, [A], action="A-once"):
            pass
    with wg.guarded(runtime, [A], action="A-new-intent") as guard:
        guard.began = True
        guard.settle("APPLIED", "new")


def _hold_in_other_process(runtime: Path, *targets: str) -> subprocess.Popen:
    code = (
        "import sys;from pathlib import Path;import scripts.write_guard as wg;import scripts.testlib_manual as tm;tm.ambient_maintenance();"
        "r=Path(sys.argv[1]);t=sys.argv[2:];"
        "g=wg.guarded(r,t,action='x'+t[0]);g.__enter__();print('held');sys.stdout.flush();sys.stdin.readline();g.__exit__(None,None,None)")
    process = subprocess.Popen([sys.executable, "-B", "-c", code, str(runtime), *targets], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=SCRIPTS.parent)
    assert process.stdout.readline().strip() == "held"
    return process


def _release(process: subprocess.Popen) -> None:
    process.stdin.write("\n")
    process.stdin.flush()
    process.wait(10)


@pytest.mark.real_host_authority
def test_multi_target_order_is_global_and_a_partial_failure_releases_what_it_took(tmp_path):
    runtime = tmp_path / "运行记录"
    middle = _hold_in_other_process(runtime, B)
    try:
        for order in ([A, B, C], [C, B, A]):
            with pytest.raises(wg.GuardRefused, match="TARGET_BUSY"):
                with wg.guarded(runtime, order, action="all-three-" + order[0]):
                    pass
        for free in (A, C):                                                         # A and C were released by the failed attempts
            with wg.guarded(runtime, [free], action="free-" + free) as guard:
                guard.began = True
                guard.settle("APPLIED", "free")
    finally:
        _release(middle)
    pair = _hold_in_other_process(runtime, A, B)
    try:
        with pytest.raises(wg.GuardRefused, match="TARGET_BUSY"):                    # B, A in the other order: no deadlock, an immediate refusal
            with wg.guarded(runtime, [B, A], action="reverse"):
                pass
        with wg.guarded(runtime, [C], action="C-while-pair") as guard:              # the third target is never involved
            guard.began = True
            guard.settle("APPLIED", "c")
    finally:
        _release(pair)
    with wg.guarded(runtime, [A, B], action="after-release") as guard:               # everything is free again, nothing was left locked or pending
        guard.began = True
        guard.settle("APPLIED", "ok")


@pytest.mark.real_host_authority
def test_a_hold_of_the_other_side_blocks_until_it_is_released_or_proven_stopped(tmp_path):
    """Kernel locks of WSL and Windows do not exclude each other on one shared file, so a hold marker of the other side is honoured."""
    runtime = tmp_path / "运行记录"
    with wg.guarded(runtime, [A], action="warm-up") as guard:
        guard.began = True
        guard.settle("APPLIED", "creates the guard folder")
    hold = wg._hold_path(runtime, A)
    other_os = "nt" if os.name != "nt" else "posix"
    hold.write_text(json.dumps({"host": "OTHER-SIDE", "os": other_os, "pid": 4242, "start": "", "at": "2026-12-22T00:00:00+08:00"}) + "\n", encoding="utf-8")
    with pytest.raises(wg.GuardRefused, match="TARGET_BUSY"):
        with wg.guarded(runtime, [A], action="meets-the-other-side"):
            pytest.fail("must not write while the other side holds the target")
    with wg.guarded(runtime, [B], action="other-target-free") as guard:
        guard.began = True
        guard.settle("APPLIED", "b")
    label = f"{other_os}/OTHER-SIDE#4242"
    for bad in (None, wg.StopProof(label, True, False), wg.StopProof("someone-else", True, True)):
        with pytest.raises(wg.GuardRefused, match="ORIGINAL_WRITER_NOT_PROVEN_STOPPED"):
            wg.clear_foreign_hold(runtime, A, bad)
    code, out, err = cli("write-guard", "release-hold", "--business-root", str(tmp_path), "--target", A, "--original-writer", label, "--parent-stopped", "--children-stopped")
    assert code == 5 and "WRITER_IDENTITY_UNKNOWN" in err and hold.exists()      # r8: a self-reported stop proof is evidence, not a credential
    permit = maintenance_grant(runtime, actions=("guard.release-hold",), targets=(A,))
    code, out, err = cli("write-guard", "release-hold", "--business-root", str(tmp_path), "--target", A, "--original-writer", label, "--parent-stopped", "--children-stopped",
                         "--maintenance-authorization", permit)
    assert code == 0, err
    with wg.guarded(runtime, [A], action="after-proven-stop") as guard:
        guard.began = True
        guard.settle("APPLIED", "a")
    assert not hold.exists()                                                       # released with the guard
    # a hold left by this very side (its holder died; the kernel lock proves nobody of this host is in) is taken over
    hold.write_text(json.dumps({"host": wg.socket.gethostname(), "os": os.name, "pid": 1, "start": "", "at": "x"}) + "\n", encoding="utf-8")
    with wg.guarded(runtime, [A], action="same-side-dead-holder") as guard:
        guard.began = True
        guard.settle("APPLIED", "a2")


# ------------------------------------------------------------------------------------------------------------------ nightly, real entries

@pytest.mark.real_host_authority
def test_production_view_refuses_the_regular_lane_without_native_host_proof_but_not_manual_or_read_only(tmp_path):
    root, config = synthetic_workspace(tmp_path)
    code, _, err = cli("nightly", "begin", "--trigger", "scheduled", config=config)
    assert code == 5 and "NO_HOST_AUTHORITY" in err
    assert not (root / "运行记录" / nightly.RUNS_DIR).exists()                      # nothing was written
    code, _, err = cli("nightly", "bind", "--date", "2026-12-22", "--session-id", "s", "--receipt", "r.json", "--runner-pid", "9", config=config)
    assert code in (2, 5)                                                          # no run record yet / host proof missing: never a binding
    code, out, err = cli("nightly", "begin", "--trigger", "manual", config=config)  # the legacy manual entry: the label alone grants nothing
    assert code == 5 and "NO_MANUAL_AUTHORIZATION" in err and not (root / "运行记录" / nightly.RUNS_DIR).exists()
    today = nightly.now_shanghai().date().isoformat()
    code, _, err = cli("nightly", "begin", "--trigger", "manual", "--authorization", grant(root / "运行记录", "2000-01-01")["id"], config=config)   # another lane's authorisation
    assert code == 5 and "MANUAL_AUTHORIZATION_SCOPE" in err and not (root / "运行记录" / nightly.RUNS_DIR).exists()
    permit = grant(root / "运行记录", today)["id"]
    code, out, err = cli("nightly", "begin", "--trigger", "manual", "--authorization", permit, config=config)   # started by a person under an independent authorisation
    assert code == 0, err
    code, out, err = cli("nightly", "status", config=config)                        # read-only is never refused
    assert code == 0, err
    code, _, err = cli("nightly", "begin", "--trigger", "scheduled", config=config)  # the scheduler cannot resume that person's run to get past the host rule
    assert code == 5 and "NO_HOST_AUTHORITY" in err
    code, out, err = cli("nightly", "bind", "--session-id", "s", "--receipt", "r.json", "--runner-pid", str(os.getpid()), config=config)
    assert code == 0, err                                                           # opened by a person, so bound by the same authority: never opens but cannot bind
    key = nightly.execution_key(json.loads(out)["execution"])
    code, _, err = cli("nightly", "checkpoint", "--stage", "discover", "--status", "started", "--entry", "日常监督任务/创建时间", config=config)
    assert code == 5 and "WRITER_IDENTITY_UNKNOWN" in err                           # still the generation fence: the executing session presents its key
    code, _, err = cli("nightly", "checkpoint", "--run-key", key, "--stage", "discover", "--status", "started", "--entry", "日常监督任务/创建时间", config=config)
    assert code == 0, err
    # a run that was opened by the scheduler (host proof at the time) is another matter: the CLI process of production has no host proof
    (tmp_path / "second").mkdir()
    other_root, other_config = synthetic_workspace(tmp_path / "second")
    day = nightly.now_shanghai().date().isoformat()
    wg.install_host_authority(__import__("scripts.testlib_manual", fromlist=["x"]).inert_host())
    nightly.begin(other_root / "运行记录", trigger="scheduled")
    wg.install_host_authority(None)
    code, _, err = cli("nightly", "bind", "--session-id", "s", "--receipt", "r.json", "--runner-pid", "9", config=other_config)
    assert code == 5 and "NO_HOST_AUTHORITY" in err
    assert nightly._load(nightly._run_dir(other_root / "运行记录", day) / "run.json", {}).get("executions") is None


def _finished_regular_night(runtime: Path, day: str) -> None:
    _night(runtime, day)


def test_manual_lane_generations_old_and_anonymous_writers_through_the_real_cli(tmp_path):
    root, config = synthetic_workspace(tmp_path)
    runtime, day, lane = root / "运行记录", "2026-11-19", "2026-11-19@m1"
    _finished_regular_night(runtime, day)
    code, _, err = cli("nightly", "begin", "--manual-run", "m1", "--date", day, config=config)                 # a numbered manual run needs its own authorisation too
    assert code == 5 and "NO_MANUAL_AUTHORIZATION" in err
    permit = grant(runtime, lane)["id"]
    assert cli("nightly", "begin", "--manual-run", "m1", "--date", day, "--authorization", permit, config=config)[0] == 0
    code, out, err = cli("nightly", "bind", "--manual-run", "m1", "--date", day, "--session-id", "s-one", "--receipt", "r-one.json", "--runner-pid", "4000007", config=config)
    assert code == 0, err
    first = nightly.execution_key(json.loads(out)["execution"])
    # anonymous write on a lane that has a live execution: refused, nothing written
    before = (nightly._run_dir(runtime, lane) / "run.json").read_bytes()
    code, _, err = cli("nightly", "checkpoint", "--manual-run", "m1", "--date", day, "--stage", "discover", "--status", "started", config=config)
    assert code == 5 and "WRITER_IDENTITY_UNKNOWN" in err
    assert (nightly._run_dir(runtime, lane) / "run.json").read_bytes() == before
    # the executing session writes as itself
    code, _, err = cli("nightly", "checkpoint", "--manual-run", "m1", "--date", day, "--run-key", first, "--stage", "discover", "--status", "started", "--entry", "日常监督任务/创建时间", config=config)
    assert code == 0, err
    # a second binding while the first is still running (its runner pid is this live process) cannot take over
    code, _, err = cli("nightly", "bind", "--manual-run", "m1", "--date", day, "--session-id", "s-two", "--receipt", "r-two.json", "--runner-pid", "9", config=config)
    assert code != 0
    code, _, err = cli("nightly", "bind-end", "--date", lane, "--receipt", "r-one.json", "--state", "LOST", config=config)       # r5: ending an execution anonymously is refused
    assert code == 5 and "WRITER_IDENTITY_UNKNOWN" in err
    code, _, err = cli("nightly", "bind-end", "--date", lane, "--receipt", "r-one.json", "--state", "LOST", "--run-key", first + "x", config=config)   # another key is no identity
    assert code == 5 and "WRITER_IDENTITY_UNKNOWN" in err
    assert not nightly._load(nightly._run_dir(runtime, lane) / "run.json", {})["executions"][0].get("endedAt")
    assert cli("nightly", "bind-end", "--date", lane, "--receipt", "r-one.json", "--state", "ENDED", "--run-key", first, config=config)[0] in (0, 5)
    code, _, err = cli("nightly", "bind-end", "--date", lane, "--receipt", "r-one.json", "--state", "LOST", "--run-key", first, config=config)
    assert code == 0, err
    code, _, err = cli("nightly", "bind", "--manual-run", "m1", "--date", day, "--session-id", "s-two", "--receipt", "r-two.json", "--runner-pid", "9", config=config)
    assert code == 5 and "MANUAL_AUTHORIZATION_ENDED" in err                    # r8: the bind-end closed this round: its authorisation does not carry on
    again = grant(runtime, lane)["id"]                                          # the next round is a new authorisation, signed after the end
    assert cli("nightly", "begin", "--manual-run", "m1", "--date", day, "--authorization", again, config=config)[0] == 0
    code, out, err = cli("nightly", "bind", "--manual-run", "m1", "--date", day, "--session-id", "s-two", "--receipt", "r-two.json", "--runner-pid", "9", config=config)
    assert code == 0, err
    second = nightly.execution_key(json.loads(out)["execution"])
    assert second != first
    # the old process still presents the first key: refused at the write point, the record keeps the new generation
    after = (nightly._run_dir(runtime, lane) / "checkpoints.jsonl").read_bytes()
    code, _, err = cli("nightly", "checkpoint", "--manual-run", "m1", "--date", day, "--run-key", first, "--stage", "discover", "--status", "done", "--entry", "日常监督任务/创建时间", config=config)
    assert code == 5 and "STALE_GENERATION" in err
    assert (nightly._run_dir(runtime, lane) / "checkpoints.jsonl").read_bytes() == after
    code, _, err = cli("nightly", "checkpoint", "--manual-run", "m1", "--date", day, "--run-key", second, "--stage", "discover", "--status", "started", "--entry", "社会单位产品抽查任务/检查日期", config=config)
    assert code == 0, err
    # the regular (finished) night is another target: manual maintenance on it is not blocked
    assert cli("nightly", "status", "--date", day, config=config)[0] == 0


# ------------------------------------------------------------------------------------------------------------------ waterline, direct calls

def _waterline_holder(root: str, stages, advance) -> None:
    layout = ws.BusinessLayout.from_root(Path(root))
    original = ws._atomic_bytes

    def slow(path, content, **kwargs):
        stages.put(("before_replace", os.getpid()))
        advance.wait(15)
        advance.clear()
        original(path, content, **kwargs)
        stages.put(("replaced_before_commit", os.getpid()))
        advance.wait(15)
        advance.clear()

    ws._atomic_bytes = slow
    ws.upsert_case(layout, "32002207C202600001", state="DISCOVERED")
    stages.put(("committed", os.getpid()))


def _waterline_contender(root: str, answers) -> None:
    layout = ws.BusinessLayout.from_root(Path(root))
    ws.WATERLINE_LOCK_TIMEOUT_SECONDS = 0.3
    try:
        ws.upsert_case(layout, "32002207C202600002", state="DISCOVERED")
        answers.put(("WROTE", os.getpid()))
    except wg.GuardRefused as error:
        answers.put((error.code, os.getpid()))
    except ws.WorkspaceStateError as error:
        answers.put((f"WorkspaceStateError:{error}", os.getpid()))


@pytest.mark.real_host_authority
def test_waterline_direct_calls_in_two_processes_overlap_nowhere_and_a_crash_leaves_a_readable_original(tmp_path):
    root = tmp_path / "业务根"
    root.mkdir()
    layout = ws.BusinessLayout.from_root(root)
    ws.upsert_case(layout, "32002207C202600000", state="DISCOVERED")                # a first, plain direct call works as maintenance
    stages, answers, advance = CTX.Queue(), CTX.Queue(), CTX.Event()
    holder = CTX.Process(target=_waterline_holder, args=(str(root), stages, advance))
    holder.start()
    try:
        assert stages.get(timeout=20)[0] == "before_replace"
        for _ in range(2):
            peer = CTX.Process(target=_waterline_contender, args=(str(root), answers))
            peer.start()
            peer.join(20)
            assert answers.get(timeout=5)[0] == "TARGET_BUSY"                         # intent journaled, effect not yet / just done: still held
            if _ == 0:
                advance.set()
                assert stages.get(timeout=20)[0] == "replaced_before_commit"
        advance.set()
        assert stages.get(timeout=20)[0] == "committed"
    finally:
        advance.set()
        holder.join(20)
        if holder.is_alive():
            holder.terminate()
    assert holder.exitcode == 0
    peer = CTX.Process(target=_waterline_contender, args=(str(root), answers))
    peer.start()
    peer.join(20)
    assert answers.get(timeout=5)[0] == "WROTE"                                         # after commit and unlock the other writer proceeds
    cases = ws.load_waterline(layout)["cases"]
    assert {"32002207C202600000", "32002207C202600001", "32002207C202600002"} <= set(cases)


def _waterline_crasher(root: str) -> None:
    layout = ws.BusinessLayout.from_root(Path(root))
    original = ws._atomic_bytes

    def die_after_replace(path, content, **kwargs):
        original(path, content, **kwargs)
        os._exit(84)

    ws._atomic_bytes = die_after_replace
    ws.upsert_case(layout, "32002207C202600009", state="DISCOVERED")


@pytest.mark.real_host_authority
def test_a_waterline_writer_that_dies_after_the_replacement_blocks_until_the_effect_is_read_back(tmp_path):
    root = tmp_path / "业务根"
    root.mkdir()
    layout = ws.BusinessLayout.from_root(root)
    crasher = CTX.Process(target=_waterline_crasher, args=(str(root),))
    crasher.start()
    crasher.join(30)
    assert crasher.exitcode == 84
    target = wg.target_key("waterline", "case-waterline")
    runtime = root / "运行记录"
    assert len(wg.pending_intents(runtime, target)) == 1
    with pytest.raises(wg.GuardRefused, match="ORIGINAL_EFFECT_UNKNOWN"):            # nobody overwrites an unknown original (also tomorrow)
        ws.upsert_case(layout, "32002207C202600010", state="DISCOVERED")
    code, out, err = cli("write-guard", "status", "--business-root", str(root), "--target", target)
    assert code == 0 and "A" not in err and json.loads(out)[target]["pending"][0]["action"].startswith("waterline:")
    action = wg.pending_intents(runtime, target)[0]["action"]
    assert wg.reconcile(runtime, target, action, stop=None) == "APPLIED"            # dead process on this host, digest read back from the file
    ws.upsert_case(layout, "32002207C202600010", state="DISCOVERED")
    assert {"32002207C202600009", "32002207C202600010"} <= set(ws.load_waterline(layout)["cases"])


# ------------------------------------------------------------------------------------------------------------------ Feishu, real transport

def _period_names():
    from scripts.test_feishu_period import IDS
    return IDS


class SharedCloud:
    """A simulated external lark-cli service whose state is one JSON file shared by every process (a real second writer sees real rows).
    ``pause`` is called at each real write (before it is stored); the stored effect and the call are logged so the effect can be counted."""

    def __init__(self, state: Path, pause=None, crash_after_store: bool = False):
        self.state, self.pause, self.crash_after_store, self.calls = Path(state), pause, crash_after_store, []

    def _load(self):
        return json.loads(self.state.read_text(encoding="utf-8")) if self.state.is_file() else {"rows": {}, "writes": []}

    def _save(self, data):
        self.state.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    @staticmethod
    def _ok(data):
        from types import SimpleNamespace
        return SimpleNamespace(returncode=0, stdout=json.dumps({"ok": True, "data": data}, ensure_ascii=False), stderr="")

    def __call__(self, argv, **_):
        verb = argv[2]
        self.calls.append(verb)
        args = argv[3:]
        option = lambda name: args[args.index(name) + 1] if name in args else None  # noqa: E731
        data = self._load()
        if verb in ("+record-list", "+record-get"):
            ids = [option("--record-id")] if verb == "+record-get" else sorted(data["rows"])
            ids = [i for i in ids if i in data["rows"]]
            fields = sorted({f for i in ids for f in data["rows"][i]})
            return self._ok({"record_id_list": ids, "field_id_list": fields, "data": [[data["rows"][i].get(f) for f in fields] for i in ids], "has_more": False})
        assert verb == "+record-upsert", verb
        if self.pause:
            self.pause("actual_write")
        fields = json.loads(option("--json"))
        record = option("--record-id")
        if record is None:
            record = f"rec{len(data['rows']) + 1:012d}"
            data["rows"][record] = {}
        for fid, value in fields.items():
            data["rows"][record][fid] = value if "T" in str(value) or fid not in () else value
        data["writes"].append([os.getpid(), record, sorted(fields)])
        self._save(data)
        if self.crash_after_store:
            os._exit(85)
        return self._ok({"record": {"record_id": record}})


def _month_rows_run(tmp: str, cloud: SharedCloud, *, day: str = "2026-11-17", execute: bool = True):
    from datetime import date

    from scripts.test_feishu_period import BASE as PERIOD_BASE, Clock, T as PT, _contract
    import scripts.feishu_period as period

    transport = sync.LarkCliTransport("/x/lark-cli", "p", "user", runner=cloud)
    from scripts.testlib_manual import bound_manual_writer

    with wg.session(wg.current_identity() or bound_manual_writer(Path(tmp) / "运行记录", day)):                          # r5: the cloud writer names its execution (idempotent bind: one generation for every process)
        return period.run(contract=_contract(), base=PERIOD_BASE, transport=transport, business_root=Path(tmp), today=date.fromisoformat(day),
                          now=PT(f"{day}T02:00:00"), clock=Clock(f"{day}T02:00:00"), execute=execute)


def _period_holder(tmp: str, stages, advance) -> None:
    def pause(label):
        stages.put((label, os.getpid()))
        advance.wait(30)
        advance.clear()

    cloud = SharedCloud(Path(tmp) / "cloud.json", pause=pause)
    original = sync.LarkCliTransport.get_records

    def read_back(self, *args, **kwargs):
        if cloud.calls.count("+record-upsert") and not getattr(cloud, "read_back_paused", False):
            cloud.read_back_paused = True
            pause("actual_readback")
        return original(self, *args, **kwargs)

    sync.LarkCliTransport.get_records = read_back
    report = _month_rows_run(tmp, cloud)
    stages.put((f"done:{report['status']}", os.getpid()))


def _period_contender(tmp: str, commands, answers) -> None:
    from scripts.test_feishu_period import BASE as PERIOD_BASE, TABLE

    ledger_dir = Path(tmp) / "运行记录" / "月度统计账"
    for command in iter(commands.get, None):
        cloud = SharedCloud(Path(tmp) / "cloud.json")
        try:
            if command == "run_same":
                report = _month_rows_run(tmp, cloud)
                answers.put((command, "RAN", sum(1 for call in cloud.calls if call == "+record-upsert"), report.get("status")))
            elif command == "lock_other":
                with sync.guarded_cloud_write(ledger_dir, sync.guard_targets(PERIOD_BASE, TABLE, stable="某个别的键"), action="probe-other"):
                    answers.put((command, "ACQUIRED", 0, None))
        except wg.GuardRefused as error:
            answers.put((command, error.code, sum(1 for call in cloud.calls if call == "+record-upsert"), None))


@pytest.mark.real_host_authority
def test_cloud_writes_keep_their_rows_from_intent_to_ledger_result_in_every_process(tmp_path):
    from scripts.testlib_manual import bound_manual_writer

    bound_manual_writer(tmp_path / "运行记录", "2026-11-17")                          # the one execution every process below writes as (r5: no anonymous cloud write)
    stages, commands, answers, advance = CTX.Queue(), CTX.Queue(), CTX.Queue(), CTX.Event()
    holder = CTX.Process(target=_period_holder, args=(str(tmp_path), stages, advance))
    peer = CTX.Process(target=_period_contender, args=(str(tmp_path), commands, answers))
    holder.start()
    peer.start()
    keys = []
    try:
        for _ in range(2):                                                          # two different points of the holder's window (writes of two rows)
            label, pid = stages.get(timeout=60)
            assert (label, pid) == ("actual_write", holder.pid), label
            commands.put("run_same")
            _, verdict, writes, _status = answers.get(timeout=60)
            assert verdict == "TARGET_BUSY" and writes == 0                          # the whole real entry writes nothing while the holder owns the rows
            commands.put("lock_other")
            assert answers.get(timeout=30)[1] == "ACQUIRED"                          # an unrelated row is free
            advance.set()
            keys.append(label)
        label, _ = stages.get(timeout=60)
        while label == "actual_write":                                              # the holder goes on creating the remaining rows
            advance.set()
            label, _ = stages.get(timeout=60)
        assert label.startswith("done:")
    finally:
        commands.put(None)
        advance.set()
        for child in (holder, peer):
            child.join(20)
            if child.is_alive():
                child.terminate()
                child.join()
    state = json.loads((tmp_path / "cloud.json").read_text(encoding="utf-8"))
    pids = {w[0] for w in state["writes"]}
    assert pids == {holder.pid} and len({w[1] for w in state["writes"]}) == len(state["writes"])      # only the holder wrote; no row twice
    after = CTX.Process(target=_period_contender, args=(str(tmp_path), commands2 := CTX.Queue(), answers2 := CTX.Queue()))
    after.start()
    commands2.put("run_same")
    _, verdict, writes, status = answers2.get(timeout=60)
    commands2.put(None)
    after.join(20)
    assert verdict == "RAN" and writes == 0                                          # after commit and unlock: a repeat run is simply a no-op


def _period_crasher(tmp: str) -> None:
    _month_rows_run(tmp, SharedCloud(Path(tmp) / "cloud.json", crash_after_store=True))


@pytest.mark.real_host_authority
def test_a_cloud_writer_that_dies_after_the_effect_leaves_no_stale_lock_and_its_key_stays_blocked_by_the_ledger(tmp_path):
    from scripts.testlib_manual import bound_manual_writer

    bound_manual_writer(tmp_path / "运行记录", "2026-11-17")
    crasher = CTX.Process(target=_period_crasher, args=(str(tmp_path),))
    crasher.start()
    crasher.join(60)
    assert crasher.exitcode == 85                                                    # real process death after the cloud stored the row
    state = json.loads((tmp_path / "cloud.json").read_text(encoding="utf-8"))
    assert len(state["writes"]) == 1
    cloud = SharedCloud(tmp_path / "cloud.json")
    report = _month_rows_run(str(tmp_path), cloud)                                   # the kernel lock died with the process: not "busy"
    assert report["plan"]["blocked"], report["plan"]                                 # the ledger blocks the unknown key, nobody replays it
    assert len(json.loads((tmp_path / "cloud.json").read_text(encoding="utf-8"))["writes"]) >= 1
    first_key_writes = [w for w in json.loads((tmp_path / "cloud.json").read_text(encoding="utf-8"))["writes"] if w[1] == state["writes"][0][1]]
    assert len(first_key_writes) == 1                                                # the unknown original was never sent twice


def test_a_direct_transport_write_without_the_guard_never_reaches_the_cli(tmp_path):
    cloud = SharedCloud(tmp_path / "cloud.json")
    transport = sync.LarkCliTransport("/x/lark-cli", "p", "user", runner=cloud)
    with pytest.raises(wg.GuardRefused, match="TRANSPORT_ROOT_UNBOUND"):
        transport.upsert("BaseX", "tblX", "recX", {"fldX": "绕过"})
    with pytest.raises(wg.GuardRefused, match="TRANSPORT_ROOT_UNBOUND"):
        transport.create_record("BaseX", "tblX", {"fldX": "绕过"})
    with pytest.raises(wg.GuardRefused, match="TRANSPORT_ROOT_UNBOUND"):
        transport.delete_records("BaseX", "tblX", ["recX"])
    assert cloud.calls == [] and not (tmp_path / "cloud.json").exists()


@pytest.mark.real_host_authority
def test_a_stale_writer_identity_is_refused_before_any_cloud_write(tmp_path):
    cloud = SharedCloud(tmp_path / "cloud.json")
    identity = wg.WriterIdentity(lane="2026-11-17", run_key="e20261117020100-deadbeef")
    with wg.session(identity), pytest.raises(wg.GuardRefused) as refused:
        _month_rows_run(str(tmp_path), cloud)
    assert refused.value.code == "STALE_GENERATION"                                  # no run record binds that key: an old or foreign process
    assert "+record-upsert" not in cloud.calls and not (tmp_path / "cloud.json").exists()


@pytest.mark.real_host_authority
def test_a_regular_lane_execution_needs_the_host_even_when_its_generation_is_current(tmp_path):
    runtime = tmp_path / "运行记录"
    day = "2026-11-19"
    wg.install_host_authority(__import__("scripts.testlib_manual", fromlist=["x"]).inert_host())
    nightly.begin(runtime, trigger="scheduled", now=T(day + "T02:00:00"))
    bound = nightly.bind(runtime, day, session_id="s-one", receipt="r.json", runner_pid=4_000_000)
    key = nightly.execution_key(bound["execution"])
    with wg.session(wg.WriterIdentity(lane=day, run_key=key)):
        nightly.checkpoint(runtime, day, stage="discover", status="started", entry="日常监督任务/创建时间")
    wg.install_host_authority(None)                                                  # the production view: no trusted host
    with wg.session(wg.WriterIdentity(lane=day, run_key=key)), pytest.raises(wg.GuardRefused, match="NO_HOST_AUTHORITY"):
        nightly.checkpoint(runtime, day, stage="discover", status="done", entry="日常监督任务/创建时间")
    assert len(nightly.checkpoints(runtime, day)) == 1
    with pytest.raises(wg.GuardRefused, match="NO_HOST_AUTHORITY"):                  # a takeover binding is a new regular-lane writer: also host-proven
        nightly.bind(runtime, day, session_id="s-two", receipt="r2.json", runner_pid=4_000_001)
    nightly.status(runtime, day)                                                     # read-only commands are never refused
    wg.install_host_authority(None)


def test_history_statistics_refresh_through_the_real_cli_needs_the_independent_manual_authorisation(tmp_path):
    root, config = synthetic_workspace(tmp_path)
    runtime, day = root / "运行记录", "2026-11-19"
    _finished_regular_night(runtime, day)
    before = (nightly._run_dir(runtime, day) / "run.json").read_bytes()
    code, _, err = cli("nightly", "finish", "--date", day, "--refresh-stats", config=config)                    # r5: the bare CLI of the joint test
    assert code == 5 and "NO_MANUAL_AUTHORIZATION" in err
    other_action = grant(runtime, day, actions=("nightly.bind-end",))["id"]
    code, _, err = cli("nightly", "finish", "--date", day, "--refresh-stats", "--authorization", other_action, config=config)
    assert code == 5 and "MANUAL_AUTHORIZATION_SCOPE" in err
    assert (nightly._run_dir(runtime, day) / "run.json").read_bytes() == before                                    # zero effect
    permit = grant(runtime, day, actions=("nightly.finish",))["id"]
    code, out, err = cli("nightly", "finish", "--date", day, "--refresh-stats", "--authorization", permit, config=config)
    assert code == 0, err
    assert json.loads(out)["status"] == "STATS_REFRESHED"
    code, out, err = cli("nightly", "finish", "--date", day, config=config)                                       # r8: even a finish that has nothing left to write is a write point
    assert code == 5 and "WRITER_IDENTITY_UNKNOWN" in err                                                         # of the lane: no execution, no maintenance authorisation, no entry
    maint = maintenance_grant(runtime, actions=("nightly.finish",), targets=("nightly-lane:*",))
    code, out, err = cli("nightly", "finish", "--date", day, "--maintenance-authorization", maint, config=config)
    assert code == 0, err


# r8: a spawned child process has no conftest fixture: it runs the real manual verifier with the ambient maintenance lane, like its parent test
from scripts.testlib_manual import ambient_maintenance  # noqa: E402

ambient_maintenance()

"""Independent manual authorisation (v2 independent-verification point 2): a ``manual`` label, the default trigger or a self-declared name grants
nothing; a person at an interactive terminal signs a record bound to the data root, the lane, the action and the targets, with a short life,
and every write re-reads it (revoked / expired / out of scope / altered all stop the next write). Real project entries, synthetic roots."""

from __future__ import annotations

import json
import os
import re
import select
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import scripts.nightly as nightly
import scripts.write_guard as wg

from scripts.test_nightly import T, _night
from scripts.test_write_guard import CLI, cli, synthetic_workspace
from scripts.testlib_manual import Tty, grant

pytestmark = pytest.mark.real_manual_authority

DAY = "2026-12-22"
LANE = f"{DAY}@m1"


def _code(work):
    try:
        work()
    except wg.GuardRefused as error:
        return error.code
    return "OK"


def _lane(tmp_path, **kwargs):
    runtime = tmp_path / "运行记录"
    _night(runtime, DAY)
    permit = grant(runtime, LANE, **kwargs)
    nightly.begin(runtime, now=T(DAY + "T09:00:00"), manual="m1", day=DAY, authorization=permit["id"])
    return runtime, permit


def _bind(runtime, name="one"):
    return nightly.execution_key(nightly.bind(runtime, LANE, session_id=f"{name}-s", receipt=f"{name}.json", runner_pid=os.getpid(), now=T(DAY + "T09:01:00"))["execution"])


def _checkpoint(runtime, key, status="started"):
    with wg.session(wg.WriterIdentity(lane=LANE, run_key=key)):
        nightly.checkpoint(runtime, LANE, stage="discover", status=status, entry="日常监督任务/创建时间")


def test_a_manual_label_the_default_trigger_or_a_self_declared_name_open_nothing(tmp_path):
    runtime = tmp_path / "运行记录"
    _night(runtime, DAY)
    for kwargs in ({"trigger": "manual"}, {"trigger": "manual", "actor": "dmdmwshr"}, {"trigger": "scheduled", "manual": "m1", "day": DAY}):
        assert _code(lambda: nightly.begin(runtime, now=T("2026-12-23T09:00:00" if "manual" not in kwargs else DAY + "T09:00:00"), **kwargs)) == "NO_MANUAL_AUTHORIZATION"
    assert not nightly._run_dir(runtime, LANE).exists() and not nightly._run_dir(runtime, "2026-12-23").exists()
    # a legacy run whose first trigger says manual (hand-made record): classified as manual, so its writes need the authorisation it does not have
    legacy = nightly._run_dir(runtime, "2026-12-23")
    legacy.mkdir(parents=True)
    (legacy / "run.json").write_text(json.dumps({"schemaVersion": "NightlyRunV1", "date": "2026-12-23", "status": "RUNNING", "triggers": [{"at": "x", "kind": "manual", "actor": ""}],
                                                 "executions": [{"sessionId": "s", "receipt": "r", "runnerPid": os.getpid(), "boundAt": "2026-12-23T09:00:00+08:00"}]}), encoding="utf-8")
    key = nightly.execution_key(nightly._load(legacy / "run.json", {})["executions"][0])
    assert _code(lambda: _write_as(runtime, "2026-12-23", key)) == "NO_MANUAL_AUTHORIZATION"


def _write_as(runtime, lane, key):
    with wg.session(wg.WriterIdentity(lane=lane, run_key=key)):
        nightly.checkpoint(runtime, lane, stage="discover", status="started", entry="日常监督任务/创建时间")


def test_an_authorised_lane_runs_and_each_write_rereads_the_authorisation(tmp_path):
    runtime, permit = _lane(tmp_path)
    key = _bind(runtime)
    run = nightly._load(nightly._run_dir(runtime, LANE) / "run.json", {})
    assert run["manualAuthorization"]["id"] == permit["id"] and run["manualAuthorization"]["operator"] == "测试操作者"
    _checkpoint(runtime, key)
    wg.revoke_manual_authorization(runtime, permit["id"], by="somebody")                      # revoked: the very next write is refused, nothing is written
    before = (nightly._run_dir(runtime, LANE) / "checkpoints.jsonl").read_bytes()
    assert _code(lambda: _checkpoint(runtime, key, "done")) == "MANUAL_AUTHORIZATION_REVOKED"
    assert (nightly._run_dir(runtime, LANE) / "checkpoints.jsonl").read_bytes() == before
    assert _code(lambda: nightly.bind(runtime, LANE, session_id="x", receipt="x.json", runner_pid=9)) in ("MANUAL_AUTHORIZATION_REVOKED",)


def test_expired_foreign_altered_and_out_of_scope_authorisations_refuse(tmp_path, monkeypatch):
    runtime = tmp_path / "运行记录"
    _night(runtime, DAY)
    verify = wg.manual_authority().verify
    good = grant(runtime, LANE, ttl=60)
    assert verify(root=runtime, lane=LANE, grant_id=good["id"], action="nightly.checkpoint:ab", targets=[wg.lane_target(LANE)]) is None

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(seconds=61)

    monkeypatch.setattr(wg, "datetime", Later)                                                  # one minute and a second later
    assert _code(lambda: verify(root=runtime, lane=LANE, grant_id=good["id"], action="a", targets=[])) == "MANUAL_AUTHORIZATION_EXPIRED"
    monkeypatch.undo()
    other_lane = grant(runtime, "2026-12-22@m2")
    assert _code(lambda: verify(root=runtime, lane=LANE, grant_id=other_lane["id"], action="a", targets=[])) == "MANUAL_AUTHORIZATION_SCOPE"
    (tmp_path / "second" / "运行记录").mkdir(parents=True)
    assert _code(lambda: verify(root=tmp_path / "second" / "运行记录", lane=LANE, grant_id=good["id"], action="a", targets=[])) == "MANUAL_AUTHORIZATION_INVALID"   # not a record of that root
    narrow = grant(runtime, LANE, actions=("nightly.checkpoint",), targets=(wg.lane_target(LANE),))
    assert verify(root=runtime, lane=LANE, grant_id=narrow["id"], action="nightly.checkpoint:ab", targets=[wg.lane_target(LANE)]) is None
    assert _code(lambda: verify(root=runtime, lane=LANE, grant_id=narrow["id"], action="nightly.finish:ab", targets=[wg.lane_target(LANE)])) == "MANUAL_AUTHORIZATION_SCOPE"
    assert _code(lambda: verify(root=runtime, lane=LANE, grant_id=narrow["id"], action="nightly.checkpoint:ab", targets=[wg.target_key("case", "X")])) == "MANUAL_AUTHORIZATION_SCOPE"
    path = runtime / wg.GUARD_DIR / wg.MANUAL_DIR / f"{good['id']}.json"                       # altered after signing: the digest no longer matches
    record = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**record, "lane": "2026-12-22@m9", "actions": ["*"], "expiresAt": "2999-01-01T00:00:00+08:00"}), encoding="utf-8")
    assert _code(lambda: verify(root=runtime, lane="2026-12-22@m9", grant_id=good["id"], action="a", targets=[])) == "MANUAL_AUTHORIZATION_INVALID"
    for bad in ("", None, "../x", "ma-doesnotexist", "a/b"):
        assert _code(lambda: verify(root=runtime, lane=LANE, grant_id=bad, action="a", targets=[])) in ("NO_MANUAL_AUTHORIZATION", "MANUAL_AUTHORIZATION_INVALID")


def test_only_a_person_at_an_interactive_terminal_can_sign(tmp_path):
    runtime = tmp_path / "运行记录"
    runtime.mkdir()
    assert _code(lambda: wg.confirm_on_terminal(LANE, stdin=Tty(tty=False), stdout=Tty())) == "MANUAL_NOT_INTERACTIVE"      # a pipe / a scheduler / an agent subprocess
    assert _code(lambda: wg.confirm_on_terminal(LANE, stdin=Tty(), stdout=Tty(tty=False))) == "MANUAL_NOT_INTERACTIVE"
    assert _code(lambda: wg.confirm_on_terminal(LANE, stdin=Tty(answer="AUTHORIZE x y\n"), stdout=Tty())) == "MANUAL_CONFIRMATION_FAILED"
    assert _code(lambda: wg.confirm_on_terminal(LANE, stdin=Tty(answer=""), stdout=Tty())) == "MANUAL_CONFIRMATION_FAILED"
    forged = lambda: wg.TerminalConfirmation(lane=LANE, code="x", at="now")  # noqa: E731
    assert _code(forged) == "MANUAL_CONFIRMATION_FORGED"
    shown = Tty()
    ok = wg.confirm_on_terminal(LANE, stdin=shown, stdout=shown)
    for bad in (None, "yes", True, {"lane": LANE}):
        assert _code(lambda: wg.issue_manual_authorization(runtime, lane=LANE, operator="a", reason="b", confirmation=bad)) == "MANUAL_CONFIRMATION_FAILED"
    assert _code(lambda: wg.issue_manual_authorization(runtime, lane="2026-12-22@m2", operator="a", reason="b", confirmation=ok)) == "MANUAL_CONFIRMATION_FAILED"   # for another lane
    assert _code(lambda: wg.issue_manual_authorization(runtime, lane=LANE, operator="", reason="b", confirmation=ok)) == "MANUAL_AUTHORIZATION_INVALID"
    assert _code(lambda: wg.issue_manual_authorization(runtime, lane=LANE, operator="a", reason="b", confirmation=ok, ttl_seconds=10)) == "MANUAL_AUTHORIZATION_INVALID"
    assert _code(lambda: wg.issue_manual_authorization(runtime, lane=LANE, operator="a", reason="b", confirmation=ok, ttl_seconds=10**6)) == "MANUAL_AUTHORIZATION_INVALID"
    assert not (runtime / wg.GUARD_DIR / wg.MANUAL_DIR).exists()


@pytest.mark.skipif(os.name == "nt", reason="pty")
def test_the_real_cli_signs_only_on_a_pty_and_never_through_a_pipe(tmp_path):
    root, config = synthetic_workspace(tmp_path)
    base = [sys.executable, "-B", "-X", "utf8", str(CLI), "write-guard", "authorize-manual", "--business-root", str(root), "--lane", LANE, "--operator", "测试", "--reason", "合成"]
    piped = subprocess.run(base, input=f"AUTHORIZE {LANE} 000000\n", capture_output=True, text=True, encoding="utf-8", timeout=60, cwd=CLI.parent.parent)
    assert piped.returncode == 5 and "MANUAL_NOT_INTERACTIVE" in piped.stderr
    assert not (root / "运行记录" / wg.GUARD_DIR / wg.MANUAL_DIR).exists()
    import pty

    master, slave = pty.openpty()
    process = subprocess.Popen(base, stdin=slave, stdout=slave, stderr=subprocess.PIPE, cwd=CLI.parent.parent)
    os.close(slave)
    seen = b""
    deadline = time.time() + 30
    while time.time() < deadline and b"> " not in seen:
        if select.select([master], [], [], 0.5)[0]:
            seen += os.read(master, 4096)
    code = re.search(rb"AUTHORIZE \S+ ([0-9a-f]{6})", seen)
    assert code, seen
    os.write(master, f"AUTHORIZE {LANE} {code.group(1).decode()}\n".encode())
    while time.time() < deadline and process.poll() is None:
        if select.select([master], [], [], 0.5)[0]:
            try:
                seen += os.read(master, 4096)
            except OSError:
                break
    process.wait(30)
    os.close(master)
    assert process.returncode == 0, process.stderr.read().decode("utf-8", "replace")
    files = list((root / "运行记录" / wg.GUARD_DIR / wg.MANUAL_DIR).glob("ma-*.json"))
    assert len(files) == 1 and json.loads(files[0].read_text(encoding="utf-8"))["lane"] == LANE
    shown = cli("write-guard", "show-manual", "--business-root", str(root), "--authorization", files[0].stem)
    assert shown[0] == 0 and files[0].stem in shown[1]
    revoked = cli("write-guard", "revoke-manual", "--business-root", str(root), "--authorization", files[0].stem)
    assert revoked[0] == 0 and json.loads(revoked[1])["revokedAt"]


def test_an_authorisation_never_turns_a_scheduled_run_into_a_manual_one(tmp_path):
    runtime = tmp_path / "运行记录"
    wg.install_host_authority(type("Host", (), {"verify": lambda self, identity, targets: None})())
    nightly.begin(runtime, trigger="scheduled", now=T(DAY + "T02:00:00"))
    wg.install_host_authority(None)                                                              # production view: no host here
    permit = grant(runtime, DAY)
    nightly.begin(runtime, trigger="manual", now=T(DAY + "T03:00:00"), authorization=permit["id"])   # a person resumes the scheduler's night
    run = nightly._load(nightly._run_dir(runtime, DAY) / "run.json", {})
    assert run["triggers"][0]["kind"] == "scheduled" and "manualAuthorization" not in run
    assert _code(lambda: nightly.bind(runtime, DAY, session_id="s", receipt="r.json", runner_pid=9)) == "NO_HOST_AUTHORITY"      # still the host's domain

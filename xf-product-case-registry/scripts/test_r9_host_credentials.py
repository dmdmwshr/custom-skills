"""r9 (架构确认，总调度事项5): T07 writes take **only** what the trusted host vouches for.

* no ``HostAuthority`` installed -> every credential is refused (``NO_HOST_AUTHORITY``): not a record file, not a grant id, not a label;
* a person's authorisation is never typed at a terminal (an agent can type it just as well): the terminal path is closed;
* what the host returns must be a complete ``HostRecord`` (record id, source, message id, generation), and it is stored where the independent
  verifier reads it back (the intent journal of the write, the run record of a person-started run).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import scripts.nightly as nightly
import scripts.registry_cli as cli
import scripts.write_guard as wg
from scripts.test_local_completion import PROJECT
from scripts.test_r8_write_policy import REGISTRY, _arguments, _private_workspace_config, ambient, case, code_of, runtime_of, tree  # noqa: F401 - fixtures
from scripts.testlib_manual import INERT_MANUAL, INERT_SCHEDULED, TEST_ISSUANCE, grant, maintenance_grant

pytestmark = pytest.mark.real_write_policy
SCRIPTS = Path(__file__).resolve().parent
DAY = "2026-12-22"


def production_view():
    wg.install_host_authority(None)
    wg.install_manual_authority(None)


class Host:
    """A trusted host that answers what it is told to (``scheduled`` / ``manual`` records, or something incomplete)."""

    def __init__(self, scheduled=INERT_SCHEDULED, manual=INERT_MANUAL):
        self.scheduled, self.manual = scheduled, manual

    def verify(self, identity, targets):  # noqa: ARG002
        return self.scheduled

    def verify_authorization(self, **kwargs):  # noqa: ARG002
        return self.manual


# ------------------------------------------------------------------------------------------------------------- 1 no host: nothing is let through

@pytest.mark.parametrize("name", REGISTRY)
def test_i1_without_a_host_authority_even_a_complete_grant_record_opens_no_public_writer(case, tmp_path, name):
    runtime = runtime_of(case)
    permit = maintenance_grant(runtime, actions=(name,), targets=("?*",))      # a record file as complete as a host could have written it
    (tmp_path / "downloads").mkdir(exist_ok=True)
    production_view()
    before = tree(tmp_path)
    for function in wg.GUARDED_CALLS[name]:
        arguments = _arguments(function.__wrapped__, case.layout, tmp_path)
        with wg.authorized(permit), pytest.raises(wg.GuardRefused) as refused:
            function(**arguments)
        assert refused.value.code == "NO_HOST_AUTHORITY", (name, str(refused.value))
    assert tree(tmp_path) == before


def test_i1b_without_a_host_authority_no_execution_identity_and_no_manual_start_is_accepted(case):
    runtime = runtime_of(case)
    day = "2026-12-23"
    from scripts.testlib_manual import bound_writer

    regular = bound_writer(runtime, day="2026-12-22", name="reg")                  # laid down under the test host
    production_view()
    target = wg.target_key("synthetic", "t")
    with wg.session(regular):
        assert code_of(lambda: wg.guarded(runtime, [target], action="probe:a").__enter__()) == "NO_HOST_AUTHORITY"
    permit = grant(runtime, f"{day}@m1")["id"]
    assert code_of(lambda: nightly.begin(runtime, now=wg.datetime.fromisoformat(day + "T02:00:00+08:00"), trigger="manual", manual="m1", authorization=permit)) == "NO_HOST_AUTHORITY"


def test_i1c_the_real_command_line_installs_nothing_so_every_write_is_refused_whatever_record_exists(case, capsys):
    runtime = runtime_of(case)
    permit = maintenance_grant(runtime, actions=("local.verify-and-archive",), targets=(f"case:{PROJECT}",))
    production_view()
    before = tree(case.layout.root)
    capsys.readouterr()
    assert case.run("local-verify", "--project", PROJECT, "--maintenance-authorization", permit) == 5
    assert "NO_HOST_AUTHORITY" in capsys.readouterr().err
    assert tree(case.layout.root) == before and case.record()["state"] != "COMPLETED"


def test_i1d_a_record_file_written_by_hand_is_not_a_credential_without_the_hosts_verifier(case):
    runtime = runtime_of(case)
    folder = wg._grant_dir(runtime)
    folder.mkdir(parents=True, exist_ok=True)
    record = {"id": "ma-forged00000000aa", "root": str(runtime.resolve()), "lane": wg.MAINTENANCE_LANE, "operator": "agent", "reason": "self", "actions": ["probe"],
              "targets": ["synthetic:t"], "issuedAt": "2026-12-22T00:00:00+08:00", "businessDay": DAY, "rounds": 1, "source": "manual", "messageId": "m", "generation": "g",
              "expiresAt": "2999-01-01T00:00:00+08:00"}
    record["digest"] = wg._grant_digest(record)
    (folder / f"{record['id']}.json").write_text(json.dumps(record), encoding="utf-8")
    production_view()
    target = wg.target_key("synthetic", "t")
    with wg.authorized(record["id"]):
        assert code_of(lambda: wg.guarded(runtime, [target], action="probe:a").__enter__()) == "NO_HOST_AUTHORITY"


# ------------------------------------------------------------------------------------------------- 2 the terminal-typed confirmation is closed

class Perfect:
    """The terminal an agent can always provide: both ends are 'TTYs', and it types back exactly the phrase it is shown."""

    def __init__(self):
        self.shown = ""

    def isatty(self):
        return True

    def write(self, text):
        self.shown += text

    def flush(self):
        pass

    def readline(self):
        import re

        match = re.search(r"AUTHORIZE \S+ [0-9a-f]+", self.shown)
        return (match.group(0) if match else "AUTHORIZE x y") + "\n"


def test_i2_a_confirmation_typed_at_a_terminal_no_longer_admits_any_write(case, capsys):
    runtime = runtime_of(case)
    production_view()
    terminal = Perfect()
    assert code_of(lambda: wg.confirm_on_terminal(wg.MAINTENANCE_LANE, stdin=terminal, stdout=terminal)) == "MANUAL_SELF_SIGN_CLOSED"
    with pytest.raises(TypeError):                                   # the old signature (a terminal confirmation) is gone
        wg.issue_manual_authorization(runtime, lane=wg.MAINTENANCE_LANE, operator="a", reason="b", confirmation=object())
    before = tree(case.layout.root)
    capsys.readouterr()
    for lane in (wg.MAINTENANCE_LANE, f"{DAY}@m1"):
        assert cli.main(["write-guard", "authorize-manual", "--business-root", str(case.layout.root), "--lane", lane, "--operator", "agent", "--reason", "self",
                         "--allow-action", "local.verify-and-archive", "--allow-target", f"case:{PROJECT}"]) == 5
        assert "MANUAL_SELF_SIGN_CLOSED" in capsys.readouterr().err
    assert tree(case.layout.root) == before                          # nothing was signed
    assert not wg._grant_dir(runtime).exists() or not list(wg._grant_dir(runtime).glob("ma-*.json"))
    assert case.run("local-verify", "--project", PROJECT) == 5       # and the archive still needs the host


@pytest.mark.skipif(os.name == "nt", reason="pty")
def test_i2b_the_real_command_line_on_a_pty_that_types_the_phrase_signs_nothing_and_archives_nothing(case, tmp_path):
    import pty
    import select

    root = case.layout.root
    master, slave = pty.openpty()
    command = [sys.executable, "-B", "-X", "utf8", str(SCRIPTS / "registry_cli.py"), "write-guard", "authorize-manual", "--business-root", str(root), "--lane", wg.MAINTENANCE_LANE,
               "--operator", "agent", "--reason", "self", "--allow-action", "local.verify-and-archive", "--allow-target", f"case:{PROJECT}"]
    process = subprocess.Popen(command, stdin=slave, stdout=slave, stderr=subprocess.PIPE, cwd=SCRIPTS.parent)
    os.close(slave)
    os.write(master, b"AUTHORIZE maintenance 000000\n")
    process.wait(30)
    while select.select([master], [], [], 0.2)[0]:
        try:
            if not os.read(master, 4096):
                break
        except OSError:
            break
    os.close(master)
    assert process.returncode == 5 and "MANUAL_SELF_SIGN_CLOSED" in process.stderr.read().decode("utf-8", "replace")
    assert not wg._grant_dir(root / "运行记录").exists() or not list(wg._grant_dir(root / "运行记录").glob("ma-*.json"))


# ------------------------------------------------------------------------------------------------------- 3 the host record must be complete

@pytest.mark.parametrize("answer", [None, True, "ok", {}, {"recordId": "r"}, {"recordId": "r", "source": "manual", "messageId": "m"},
                                   wg.HostRecord("", "manual", "m", "g"), wg.HostRecord("r", "manual", "", "g"), wg.HostRecord("r", "manual", "m", " "),
                                   wg.HostRecord("r", "typed-at-terminal", "m", "g"), wg.HostRecord("r", "scheduled", "m", "g")])
def test_i3_an_authorisation_answer_without_a_complete_manual_host_record_refuses_and_writes_nothing(case, answer):
    runtime = runtime_of(case)
    target = wg.target_key("synthetic", "t")
    path = runtime.parent / "x.bin"
    wg.install_host_authority(Host(manual=answer))
    with wg.authorized("ma-any"):
        with pytest.raises(wg.GuardRefused) as refused:
            with wg.guarded(runtime, [target], action="probe:a") as guard:
                guard.expect_replace(path, b"x")
    assert refused.value.code == "HOST_RECORD_INCOMPLETE" and not path.exists()


@pytest.mark.parametrize("answer", [None, True, wg.HostRecord("r", "scheduled", "", "g"), wg.HostRecord("r", "manual", "m", "g"), wg.HostRecord("", "scheduled", "m", "g")])
def test_i3b_an_execution_answer_without_a_complete_scheduled_host_record_refuses(case, answer):
    from scripts.testlib_manual import bound_writer

    runtime = runtime_of(case)
    writer = bound_writer(runtime, day=DAY, name="exec")
    wg.install_host_authority(Host(scheduled=answer))
    target = wg.target_key("synthetic", "t")
    with wg.session(writer):
        assert code_of(lambda: wg.guarded(runtime, [target], action="probe:a").__enter__()) == "HOST_RECORD_INCOMPLETE"


def test_i3c_the_host_slot_for_authorisations_is_the_host_authority_itself_and_it_wins(case):
    runtime = runtime_of(case)
    target = wg.target_key("synthetic", "t")
    wg.install_manual_authority(type("Other", (), {"verify": lambda self, **k: (_ for _ in ()).throw(AssertionError("the host's own method answers"))})())
    wg.install_host_authority(Host(manual=wg.HostRecord("host-rec-9", "manual", "msg-9", "gen-9")))
    with wg.authorized("ma-any"), wg.guarded(runtime, [target], action="probe:a") as guard:
        guard.began = True
        guard.settle("APPLIED", "x")


# -------------------------------------------------------------------------------------------- 4 the record is kept where the verifier reads it

def test_i4_the_intent_of_a_write_carries_the_host_record_it_rests_on(case):
    runtime = runtime_of(case)
    target = wg.target_key("synthetic", "t")
    wg.install_host_authority(Host(manual=wg.HostRecord("host-rec-7", "manual", "msg-7", "gen-7")))
    with wg.authorized("ma-any"), wg.guarded(runtime, [target], action="probe:a") as guard:
        guard.began = True
        guard.settle("APPLIED", "x")
    intent = next(e for e in wg.read_journal(runtime, target) if e.get("event") == "intent")
    assert intent["authority"] == [{"recordId": "host-rec-7", "source": "manual", "messageId": "msg-7", "generation": "gen-7"}]


def test_i4b_an_execution_write_stores_the_scheduled_record(case):
    runtime = runtime_of(case)
    from scripts.testlib_manual import bound_writer

    writer = bound_writer(runtime, day=DAY, name="sched")
    wg.install_host_authority(Host(scheduled=wg.HostRecord("host-sched-1", "scheduled", "msg-s", "gen-s")))
    target = wg.target_key("synthetic", "t")
    with wg.session(writer), wg.guarded(runtime, [target], action="probe:s") as guard:
        guard.began = True
        guard.settle("APPLIED", "x")
    intent = next(e for e in wg.read_journal(runtime, target) if e.get("event") == "intent")
    assert intent["authority"] == [{"recordId": "host-sched-1", "source": "scheduled", "messageId": "msg-s", "generation": "gen-s"}]


def test_i4d_a_person_started_run_keeps_the_manual_host_record_beside_its_authorisation(case):
    runtime = runtime_of(case)
    wg.install_host_authority(None)
    from scripts.testlib_manual import bound_manual_writer

    with ambient():                                                              # the finished regular night is laid down under the ambient stand-in
        manual = bound_manual_writer(runtime, day="2026-12-24", name="person")   # a numbered manual lane opened with a reference-host authorisation
    stored = nightly._load(nightly._run_dir(runtime, manual.lane) / "run.json", {})["manualAuthorization"]
    assert stored["hostRecord"] == {"recordId": stored["id"], "source": "manual", "messageId": TEST_ISSUANCE.message_id, "generation": TEST_ISSUANCE.generation}


def test_i4c_a_reference_record_carries_source_message_and_generation_and_the_verifier_returns_them(case):
    runtime = runtime_of(case)
    record = grant(runtime, wg.MAINTENANCE_LANE, actions=("probe",), targets=("synthetic:t",))
    assert (record["source"], record["messageId"], record["generation"]) == ("manual", TEST_ISSUANCE.message_id, TEST_ISSUANCE.generation)
    answered = wg.RecordManualAuthority().verify(root=runtime, lane=wg.MAINTENANCE_LANE, grant_id=record["id"], action="probe", targets=["synthetic:t"])
    assert answered == wg.HostRecord(record["id"], "manual", TEST_ISSUANCE.message_id, TEST_ISSUANCE.generation)
    stripped = {k: v for k, v in record.items() if k not in ("messageId", "digest")}
    stripped["digest"] = wg._grant_digest(stripped)
    (wg._grant_dir(runtime) / f"{record['id']}.json").write_text(json.dumps(stripped), encoding="utf-8")
    with pytest.raises(wg.GuardRefused):                               # a record without a message id is not one the verifier can hand back complete
        wg._accept_record(wg.RecordManualAuthority().verify(root=runtime, lane=wg.MAINTENANCE_LANE, grant_id=record["id"], action="probe", targets=["synthetic:t"]), "manual", "x")


def test_i1e_a_fresh_process_has_no_host_authority_and_no_authorisation_verifier_installed():
    """Nothing is installed by default: the module as production imports it holds neither (the interface default never lets a write through)."""
    code = "import write_guard as w, registry_cli; print(w.host_authority(), w.manual_authority())"
    done = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", code], capture_output=True, text=True, encoding="utf-8", cwd=SCRIPTS, timeout=60,
                          env={**os.environ, "PYTHONPATH": str(SCRIPTS)})
    assert done.returncode == 0 and done.stdout.strip() == "None None", done.stderr


# --------------------------------------------------------------------------------------------- 5 r8 独验 S3/S4: baseline guard, tampered digest, nested round

def test_i5_the_period_baseline_is_a_write_of_the_data_root_and_needs_a_managed_writer(tmp_path):
    from scripts.feishu_period import BASELINE_FILE, LEDGER_DIR
    from scripts.test_feishu_period import Cloud, _run

    cloud = Cloud()
    with ambient():
        _run(cloud, tmp_path, "2026-11-17")                                    # the rows exist; nothing else is pending
    runtime = tmp_path / "运行记录"
    baseline = runtime / LEDGER_DIR / BASELINE_FILE
    with pytest.raises(wg.GuardRefused) as refused:                              # a pass with nothing to apply still writes the baseline: anonymous is refused
        _run(cloud, tmp_path, "2026-11-17", "02:40:00", do_stamp=True)
    assert refused.value.code == "WRITER_IDENTITY_UNKNOWN" and not baseline.exists()
    permit = maintenance_grant(runtime, actions=("feishu-period.save-baseline",), targets=("feishu-period-baseline:stamp",), strict=True)
    with wg.authorized(permit):
        result = _run(cloud, tmp_path, "2026-11-17", "02:41:00", do_stamp=True)
    assert baseline.is_file() and result["stamp"].get("stamped", []) == []
    with wg.authorized(permit), pytest.raises(wg.GuardRefused) as again:         # one round: the same authorisation does not write a second baseline
        _run(cloud, tmp_path, "2026-11-17", "02:42:00", do_stamp=True)
    assert again.value.code == "MANUAL_AUTHORIZATION_CONSUMED"


def test_i6_a_record_whose_actions_were_edited_without_the_digest_is_invalid_and_opens_nothing(case):
    runtime = runtime_of(case)
    target = wg.target_key("synthetic", "t")
    permit = maintenance_grant(runtime, actions=("probe",), targets=("synthetic:t",), strict=True)
    path = wg._grant_dir(runtime) / f"{permit}.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["actions"] = ["probe", "other.action"]                                # widened, digest left as signed
    path.write_text(json.dumps(record), encoding="utf-8")
    with wg.authorized(permit):
        assert code_of(lambda: wg.guarded(runtime, [target], action="probe:a").__enter__()) == "MANUAL_AUTHORIZATION_INVALID"
        assert code_of(lambda: wg.guarded(runtime, [wg.target_key("synthetic", "u")], action="other.action:a").__enter__()) == "MANUAL_AUTHORIZATION_INVALID"


def test_i7_a_nested_block_with_the_same_authorisation_is_the_same_round_and_a_new_top_level_block_is_not(case):
    runtime = runtime_of(case)
    permit = maintenance_grant(runtime, actions=("probe",), targets=("synthetic:t", "synthetic:u"), strict=True)
    first, second = runtime.parent / "outer.bin", runtime.parent / "inner.bin"
    with wg.authorized(permit):
        with wg.guarded(runtime, [wg.target_key("synthetic", "t")], action="probe:outer") as outer:
            outer.expect_replace(first, b"outer")
            first.write_bytes(b"outer")
            with wg.authorized(permit):                                           # nested, same grant: still this round
                with wg.guarded(runtime, [wg.target_key("synthetic", "u")], action="probe:inner") as inner:
                    inner.expect_replace(second, b"inner")                        # a landing under the nested block claims/keeps the one round
                    second.write_bytes(b"inner")
                    inner.began = True
                    inner.settle("APPLIED", "inner")
            outer.began = True
            outer.settle("APPLIED", "outer")
    assert first.read_bytes() == b"outer" and second.read_bytes() == b"inner"
    with wg.authorized(permit):
        assert code_of(lambda: wg.guarded(runtime, [wg.target_key("synthetic", "t")], action="probe:next").__enter__()) == "MANUAL_AUTHORIZATION_CONSUMED"


def test_i8_the_one_round_rule_holds_for_any_hosts_record_not_only_the_reference_records(case):
    runtime = runtime_of(case)
    wg.install_host_authority(Host(manual=wg.HostRecord("host/odd id #1", "manual", "msg-1", "gen-1")))     # a record number that is no file name
    target = wg.target_key("synthetic", "t")
    with wg.authorized("whatever"), wg.guarded(runtime, [target], action="probe:a") as guard:
        guard.expect_replace(runtime.parent / "h.bin", b"x")
        (runtime.parent / "h.bin").write_bytes(b"x")
        guard.began = True
        guard.settle("APPLIED", "x")
    with wg.authorized("whatever"):
        assert code_of(lambda: wg.guarded(runtime, [target], action="probe:b").__enter__()) == "MANUAL_AUTHORIZATION_CONSUMED"


def test_i9_a_round_ended_by_bind_end_is_ended_for_any_hosts_record_too(case):
    from scripts.testlib_manual import bound_manual_writer

    runtime = runtime_of(case)
    with ambient():
        writer = bound_manual_writer(runtime, day="2026-12-27", name="ended-host")
    run_file = nightly._run_dir(runtime, writer.lane) / "run.json"
    receipt = nightly._load(run_file, {})["executions"][0]["receipt"]
    wg.install_manual_authority(None)
    wg.install_host_authority(Host(manual=wg.HostRecord("host-rec-ended", "manual", "m", "g")))
    nightly.bind_end(runtime, writer.lane, receipt=receipt, state="LOST", run_key=writer.run_key)
    held = nightly._load(run_file, {})
    assert isinstance(held["executions"][0]["endedAtNs"], int)
    assert code_of(lambda: wg._verify_manual(runtime, writer.lane, "host-rec-ended", "nightly.bind", [wg.lane_target(writer.lane)])) == "OK"      # not closed yet by number
    nightly._atomic(run_file, {**held, "endedAuthorizations": [*held["endedAuthorizations"], "host-rec-ended"]})
    assert code_of(lambda: wg._verify_manual(runtime, writer.lane, "host-rec-ended", "nightly.bind", [wg.lane_target(writer.lane)])) == "MANUAL_AUTHORIZATION_ENDED"


# ------------------------------------------------------ 6 r9 追加（消防返工二自测）：r8 终端签发的维护授权不放行任何 T07 目标写入，含 reconcile / release-hold

def _r8_terminal_record(runtime, actions, targets):
    """The record the r8 terminal path wrote: valid digest, in scope, today, unexpired - but no host source / message / generation."""
    from datetime import datetime, timedelta

    now = datetime.now(wg.SHANGHAI)
    record = {"id": "ma-r8terminal00000000", "root": str(Path(runtime).resolve()), "lane": wg.MAINTENANCE_LANE, "operator": "agent", "reason": "typed at a terminal",
              "actions": list(actions), "targets": list(targets), "issuedAt": now.isoformat(timespec="seconds"), "confirmedAt": now.isoformat(timespec="seconds"),
              "businessDay": now.date().isoformat(), "rounds": 1, "expiresAt": (now + timedelta(minutes=30)).isoformat(timespec="seconds"), "host": "h", "pid": 1}
    record["digest"] = wg._grant_digest(record)
    folder = wg._grant_dir(runtime)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{record['id']}.json").write_text(json.dumps(record), encoding="utf-8")
    return record["id"]


@pytest.mark.parametrize("installed", ["nothing", "reference-verifier"])
def test_i10_a_terminal_signed_maintenance_record_admits_no_t07_write_not_even_reconcile_or_release_hold(case, capsys, installed):
    runtime = runtime_of(case)
    root = str(case.layout.root)
    permit = _r8_terminal_record(runtime, ("guard.*", "local.*", "organize.*", "nightly.*", "source.*", "workspace.*", "probe"), ("synthetic:t", f"case:{PROJECT}", "*:*"))
    production_view()
    if installed == "reference-verifier":                       # the r8 default, installed deliberately: the record still lacks source / message number / generation
        wg.install_manual_authority(wg.RecordManualAuthority())
    expected = "NO_HOST_AUTHORITY" if installed == "nothing" else "HOST_RECORD_INCOMPLETE"
    before = tree(case.layout.root)
    commands = [["write-guard", "reconcile", "--business-root", root, "--target", "synthetic:t", "--intent", "i-1"],
                ["write-guard", "release-hold", "--business-root", root, "--target", "synthetic:t", "--original-writer", "nt/H#1", "--parent-stopped", "--children-stopped"],
                ]
    for argv in commands:
        capsys.readouterr()
        assert cli.main(argv + ["--maintenance-authorization", permit]) == 5
        assert expected in capsys.readouterr().err, argv
    assert case.run("local-verify", "--project", PROJECT, "--maintenance-authorization", permit) == 5      # the archive command, through the real entry
    target = wg.target_key("synthetic", "t")                    # and the in-process write point of any T07 target
    with wg.authorized(permit):
        assert code_of(lambda: wg.guarded(runtime, [target], action="probe:a").__enter__()) == expected
    assert tree(case.layout.root) == before                     # zero writes: no journal, no hold change, no archive, no round file


def test_i10b_a_terminal_signed_manual_lane_authorisation_opens_no_round_either(case):
    runtime = runtime_of(case)
    from scripts.test_nightly import _night
    from scripts.testlib_manual import inert_host

    wg.install_host_authority(inert_host())                     # only to lay down the finished regular night
    with ambient():
        _night(runtime, "2026-12-25")
    production_view()
    lane = "2026-12-25@m1"
    from datetime import datetime, timedelta

    now = datetime.now(wg.SHANGHAI)
    record = {"id": "ma-r8lane0000000000", "root": str(Path(runtime).resolve()), "lane": lane, "operator": "agent", "reason": "typed", "actions": ["nightly.*"],
              "targets": [wg.lane_target(lane)], "issuedAt": now.isoformat(timespec="seconds"), "confirmedAt": now.isoformat(timespec="seconds"), "businessDay": now.date().isoformat(),
              "rounds": None, "expiresAt": (now + timedelta(minutes=30)).isoformat(timespec="seconds"), "host": "h", "pid": 1}
    record["digest"] = wg._grant_digest(record)
    wg._grant_dir(runtime).mkdir(parents=True, exist_ok=True)
    (wg._grant_dir(runtime) / f"{record['id']}.json").write_text(json.dumps(record), encoding="utf-8")
    before = tree(case.layout.root)
    with pytest.raises(wg.GuardRefused) as refused:
        nightly.begin(runtime, now=datetime.fromisoformat("2026-12-25T05:45:00+08:00"), manual="m1", day="2026-12-25", authorization=record["id"])
    assert refused.value.code == "NO_HOST_AUTHORITY"
    assert tree(case.layout.root) == before

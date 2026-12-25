"""r8 (事项5 乙): every real write of production state is made by a bound execution or under a maintenance authorisation - also when nothing is in flight.

The tests run the **real** verifier for the maintenance lane (marker ``real_write_policy``); a fixture that needs state first builds it under the
ambient stand-in (``ambient()``), then the test body is what production sees. Nothing here touches the formal data root, a login, Feishu or a business
database: the data roots are ``tmp_path``.

Sections: A the archive (the owner's manual path) and its authorisation; B every public writer, table-driven from the registry; C other write points
(waterline, nightly lane, workspace configuration, register plans); D the organisation stages; E what r7's independent acceptance sent back (first
resolution I/O, the root scan's cache, the ledger's unknown events); F the nested archive; G the inventory is complete (AST)."""

from __future__ import annotations

import ast
import contextlib
import hashlib
import inspect
import json
import os
import sys
from pathlib import Path

import pytest

import scripts.amendment  # noqa: F401 - imported so that its writers are in the registry
import scripts.capture_source_case as capture
import scripts.feishu_register as register
import scripts.feishu_source_sync as sync
import scripts.local_completion as completion
import scripts.manual_intake  # noqa: F401
import scripts.nightly as nightly
import scripts.package_source_case as package
import scripts.registry_cli as cli
import scripts.source_intake as source
import scripts.supplements  # noqa: F401
import scripts.workspace_state as ws
import scripts.write_guard as wg
from scripts.test_local_completion import PROJECT, Case
from scripts.test_nightly import _night
from scripts.testlib_manual import AmbientMaintenance, bound_writer, maintenance_grant
from scripts.write_point_inventory import WRITE_POINTS

pytestmark = pytest.mark.real_write_policy

SCRIPTS = Path(__file__).resolve().parent
DAY = "2026-12-22"


# ------------------------------------------------------------------------------------------------------------------------------- helpers

@contextlib.contextmanager
def ambient():
    """Build fixtures under the ambient maintenance stand-in; the real verifier is back when the block ends."""
    previous = wg.manual_authority()
    wg.install_manual_authority(AmbientMaintenance())
    try:
        yield
    finally:
        wg.install_manual_authority(previous)


def tree(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(root).rglob("*")) if p.is_file()}


def code_of(call) -> str:
    try:
        call()
    except wg.GuardRefused as refused:
        return refused.code
    return "OK"


@pytest.fixture()
def case(tmp_path):
    with ambient():
        made = Case(tmp_path)
        made.organize()
    return made


def runtime_of(case: Case) -> Path:
    return case.layout.root / "运行记录"


def forge(runtime: Path, grant_id: str, **changes) -> None:
    """Rewrite one authorisation record as if it had been issued that way (the digest is recomputed: only the *content* is under test)."""
    path = wg._grant_dir(runtime) / f"{grant_id}.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record.update(changes)
    record["digest"] = wg._grant_digest(record)
    path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")


# ------------------------------------------------------------------------------------------------------------------------------ A the archive

def test_a1_the_manual_archive_is_refused_without_any_execution_in_flight_and_writes_nothing(case, capsys):
    before = tree(case.layout.root)
    capsys.readouterr()
    assert case.run("local-verify", "--project", PROJECT) == 5          # no run record, no pending action, nothing in flight: still refused
    err = capsys.readouterr().err
    assert "WRITER_IDENTITY_UNKNOWN" in err and "--maintenance-authorization" in err and "HostAuthority" in err and "自签已关闭" in err
    assert tree(case.layout.root) == before and case.record()["state"] != "COMPLETED"
    assert case.run("local-verify", "--project", PROJECT, "--no-archive") == 5      # the proof file is a write too
    assert tree(case.layout.root) == before


def test_a2_the_owners_manual_path_a_signed_grant_names_the_action_and_the_case(case, capsys):
    runtime = runtime_of(case)
    permit = maintenance_grant(runtime, actions=("local.verify-and-archive",), targets=(f"case:{PROJECT}",))
    capsys.readouterr()
    assert case.run("local-verify", "--project", PROJECT, "--maintenance-authorization", permit) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "COMPLETED"
    assert wg.pending_intents(runtime, wg.target_key("case", PROJECT)) == [] and wg.pending_intents(runtime, wg.target_key("waterline", "case-waterline")) == []
    assert case.record()["state"] == "COMPLETED"


def test_a3_the_read_only_check_needs_no_authorisation(case, capsys):
    before = tree(case.layout.root)
    capsys.readouterr()
    assert case.run("local-verify", "--project", PROJECT, "--check-only") in (0, 2)         # a verdict, never a refusal of identity
    assert "写入保护拒绝" not in capsys.readouterr().err
    assert tree(case.layout.root) == before


def test_a4_a_bound_execution_archives_without_a_grant(case, capsys):
    runtime = runtime_of(case)
    with ambient():
        writer = bound_writer(runtime)
    capsys.readouterr()
    with wg.session(writer):
        result = completion.verify_and_archive(cli, case.layout, PROJECT, archive=True)
    assert result["status"] == "COMPLETED"


@pytest.mark.parametrize("label", ["wrong-action", "wrong-target", "expired", "revoked", "date-lane", "foreign-root", "tampered", "unknown-id", "blank"])
def test_a5_a_grant_that_does_not_fit_refuses_and_writes_nothing(case, tmp_path, label):
    runtime = runtime_of(case)
    good = maintenance_grant(runtime, actions=("local.verify-and-archive",), targets=(f"case:{PROJECT}",))
    presented = good
    if label == "wrong-action":
        presented = maintenance_grant(runtime, actions=("amendment.amend",), targets=(f"case:{PROJECT}",))
    elif label == "wrong-target":
        presented = maintenance_grant(runtime, actions=("local.verify-and-archive",), targets=("case:99999999T209900001",))
    elif label == "expired":
        forge(runtime, good, expiresAt="2020-01-01T00:00:00+08:00")
    elif label == "revoked":
        wg.revoke_manual_authorization(runtime, good, by="测试")
    elif label == "date-lane":
        from scripts.testlib_manual import grant
        presented = grant(runtime, DAY)["id"]                  # the authorisation of another lane (a regular night) is no maintenance authorisation
    elif label == "foreign-root":
        other = tmp_path / "other" / "运行记录"
        presented = maintenance_grant(other, actions=("local.verify-and-archive",), targets=(f"case:{PROJECT}",))
    elif label == "tampered":
        path = wg._grant_dir(runtime) / f"{good}.json"
        path.write_text(path.read_text(encoding="utf-8").replace(PROJECT, "99999999T209900001"), encoding="utf-8")
    elif label == "unknown-id":
        presented = "ma-0000000000000000"
    elif label == "blank":
        presented = ""
    before = tree(case.layout.root)
    with wg.authorized(presented):
        assert code_of(lambda: completion.verify_and_archive(cli, case.layout, PROJECT, archive=True)) != "OK"
    assert tree(case.layout.root) == before and case.record()["state"] != "COMPLETED"


def test_a6_the_grant_is_checked_again_at_every_landing(case):
    runtime = runtime_of(case)
    permit = maintenance_grant(runtime, actions=("probe",), targets=("synthetic:t",))
    target = wg.target_key("synthetic", "t")
    path = runtime.parent / "x.bin"
    with wg.authorized(permit):
        with pytest.raises(wg.GuardRefused) as refused:
            with wg.guarded(runtime, [target], action="probe:1") as guard:
                guard.expect_replace(path, b"first")                    # still valid: journaled
                forge(runtime, permit, expiresAt="2020-01-01T00:00:00+08:00")
                guard.expect_replace(path, b"second")                   # expired meanwhile: this landing is refused
    assert refused.value.code == "MANUAL_AUTHORIZATION_EXPIRED" and not path.exists()


def test_a7_the_authorisation_does_not_outlive_its_block(case):
    runtime = runtime_of(case)
    permit = maintenance_grant(runtime, actions=("probe",), targets=("synthetic:t",))
    target = wg.target_key("synthetic", "t")
    with wg.authorized(permit), wg.guarded(runtime, [target], action="probe:a"):
        pass
    assert code_of(lambda: wg.guarded(runtime, [target], action="probe:b").__enter__()) == "WRITER_IDENTITY_UNKNOWN"


BROAD_ACTIONS = ["*", "", " * ", "?*", "**", "[!z]*", "l*", "lo*", "?", "[a-z]*"]
BROAD_TARGETS = ["*", "", " * ", "?*", "**", "*:*", "case:*", "c*", "case:?*", "case:[!z]*", "no-colon", ":x", "?:x"]


def test_a8_a_maintenance_grant_must_name_its_action_and_target(case):
    runtime = runtime_of(case)
    for actions, targets in ((("*",), ("case:X",)), (("local.verify-and-archive",), ("*",)), ((), ("case:X",)), (("local.verify-and-archive",), ())):
        with pytest.raises(wg.GuardRefused) as refused:
            maintenance_grant(runtime, actions=actions, targets=targets, strict=True)
        assert refused.value.code == "MANUAL_AUTHORIZATION_INVALID"
    for pattern in BROAD_ACTIONS:                                       # r9 (r8 独验 W1): every match-all shape is refused, not only the literal star
        with pytest.raises(wg.GuardRefused) as refused:
            maintenance_grant(runtime, actions=(pattern,), targets=("case:X",), strict=True)
        assert refused.value.code == "MANUAL_AUTHORIZATION_INVALID", pattern
    for pattern in BROAD_TARGETS:
        with pytest.raises(wg.GuardRefused) as refused:
            maintenance_grant(runtime, actions=("local.verify-and-archive",), targets=(pattern,), strict=True)
        assert refused.value.code == "MANUAL_AUTHORIZATION_INVALID", pattern
    for actions, targets in ((("organize.*",), ("case:32002205C202600117",)), (("source.attach-*", "local.verify-and-archive"), ("case:3200*", "source-batch:b-1")),
                             (("nightly.finish",), ("nightly-lane:2026-*",))):
        maintenance_grant(runtime, actions=actions, targets=targets, strict=True)          # families with a literal stem and named targets stay possible
    assert not [p for p in wg._grant_dir(runtime).glob("ma-*.json") if '"?*"' in p.read_text(encoding="utf-8")]
    assert cli.main(["write-guard", "authorize-manual", "--business-root", str(case.layout.root), "--lane", "maintenance", "--operator", "x", "--reason", "y",
                     "--allow-action", "local.verify-and-archive", "--allow-target", "case:X"]) == 5          # r9: closed, whatever the arguments


# --------------------------------------------------------------------------------------------------------- B every public writer (registry)

DUMMIES = {"workspace": "layout", "layout": "layout", "project": PROJECT, "project_no": PROJECT, "batch_id": "b-1", "source_batch_id": "b-0", "rwid": "rw-1",
           "rwids": ["rw-1"], "review": {"projectNo": PROJECT}, "document": {}, "reason": "r", "intake_id": "i-1"}


def _arguments(function, layout, tmp_path) -> dict:
    values = {}
    for name, parameter in inspect.signature(function).parameters.items():
        if parameter.default is not inspect.Parameter.empty:
            continue
        values[name] = layout if DUMMIES.get(name) == "layout" else DUMMIES.get(name)
    if "work_root" in values:
        values.update(work_root=layout.root, download_dir=tmp_path / "downloads")
    return values


@pytest.fixture(autouse=True)
def _private_workspace_config(tmp_path, monkeypatch):
    """The default workspace configuration lives under the user's profile: nothing here may write it (a granted ``workspace.configure`` would)."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "_local_app_data"))


REGISTRY = sorted(wg.GUARDED_CALLS)


def test_b0_the_registry_holds_every_public_writer_that_is_expected():
    assert REGISTRY == EXPECTED_GUARDED_CALLS


EXPECTED_GUARDED_CALLS = sorted([
    "amendment.abandon", "amendment.amend", "local.confirm-documents", "local.verify-and-archive", "manual.accept", "manual.acknowledge-gaps",
    "manual.rebind-evidence", "manual.resolve-pending", "source.add-detail", "source.add-followup-observation", "source.add-page",
    "source.admit-observed-material-case", "source.attach-detail-segments", "source.attach-package", "source.await-download-record", "source.begin-capture",
    "source.capture-known-case", "source.catalog-review", "source.close-refresh", "source.derive-material-batch", "source.extend-material-batch", "source.finalize-capture", "source.note-new-documents", "source.package-known-case",
    "source.record-download-baseline", "source.request-case-material-collection", "source.resolve-refreshed-package-conflicts", "supplements.attach",
    "workspace.configure"])


@pytest.mark.parametrize("name", REGISTRY)
def test_b1_every_public_writer_refuses_an_anonymous_call_with_nothing_in_flight_and_writes_nothing(case, tmp_path, name):
    (tmp_path / "downloads").mkdir(exist_ok=True)
    before = tree(tmp_path)
    for function in wg.GUARDED_CALLS[name]:
        arguments = _arguments(function.__wrapped__, case.layout, tmp_path)
        with pytest.raises(wg.GuardRefused) as refused:
            function(**arguments)
        assert refused.value.code == "WRITER_IDENTITY_UNKNOWN", (name, str(refused.value))
        assert "--maintenance-authorization" in refused.value.message
    assert tree(tmp_path) == before


@pytest.mark.parametrize("name", REGISTRY)
def test_b2_the_same_writer_passes_the_guard_under_a_grant_for_its_action_only_and_not_for_another_action(case, tmp_path, name):
    runtime = runtime_of(case)
    (tmp_path / "downloads").mkdir(exist_ok=True)
    wrong = maintenance_grant(runtime, actions=("probe.other",), targets=("?*",))
    right = maintenance_grant(runtime, actions=(name,), targets=("?*",))
    for function in wg.GUARDED_CALLS[name]:
        arguments = _arguments(function.__wrapped__, case.layout, tmp_path)
        before = tree(tmp_path)
        with wg.authorized(wrong), pytest.raises(wg.GuardRefused) as refused:
            function(**arguments)
        assert refused.value.code == "MANUAL_AUTHORIZATION_SCOPE" and tree(tmp_path) == before
        try:
            with wg.authorized(right):
                function(**arguments)
        except wg.GuardRefused as refused:
            assert refused.code not in {"WRITER_IDENTITY_UNKNOWN", "MANUAL_AUTHORIZATION_SCOPE", "NO_MANUAL_AUTHORIZATION"}, (name, str(refused))
        except Exception:  # noqa: BLE001 - the dummy arguments are not a valid call: the body is reached, which is all this test asks
            pass


# ------------------------------------------------------------------------------------------------------------------- C other write points

def test_c1_the_waterline_is_not_written_anonymously_and_is_written_under_a_grant(case):
    runtime = runtime_of(case)
    before = tree(case.layout.root)
    assert code_of(lambda: ws.upsert_case(case.layout, "99999999T202600001", state="DISCOVERED")) == "WRITER_IDENTITY_UNKNOWN"
    assert tree(case.layout.root) == before
    with wg.authorized(maintenance_grant(runtime, actions=("waterline",), targets=("waterline:*", "case:*"))):
        ws.upsert_case(case.layout, "99999999T202600001", state="DISCOVERED")
    assert "99999999T202600001" in ws.load_waterline(case.layout)["cases"]


def test_c2_a_nightly_write_with_no_execution_in_flight_is_refused_too(tmp_path):
    runtime = tmp_path / "运行记录"
    with ambient():
        _night(runtime, DAY)                                         # a finished regular night: nothing is in flight any more
    before = tree(tmp_path)
    at = nightly.datetime.fromisoformat(DAY + "T03:00:00+08:00")
    for call in (lambda: nightly.checkpoint(runtime, DAY, stage="discover", status="done", entry="x", now=at),
                 lambda: nightly.finish(runtime, DAY, now=at),
                 lambda: nightly.delay_cause(runtime, DAY, cause="x", detail="y")):
        assert code_of(call) == "WRITER_IDENTITY_UNKNOWN"
    assert tree(tmp_path) == before


def test_c3_configuring_a_root_that_already_holds_state_needs_authorisation_and_a_new_root_does_not(case, tmp_path):
    config, downloads = tmp_path / "workspace.toml", tmp_path / "downloads"
    before = tree(case.layout.root)
    assert code_of(lambda: ws.configure_workspace(work_root=case.layout.root, download_dir=downloads, config_path=config)) == "WRITER_IDENTITY_UNKNOWN"
    assert not config.exists() or config.read_bytes() == (tmp_path / "workspace.toml").read_bytes()
    assert tree(case.layout.root) == before
    fresh = tmp_path / "fresh-root"
    ws.configure_workspace(work_root=fresh, download_dir=downloads, config_path=tmp_path / "fresh.toml")         # nothing to protect yet: bootstraps
    assert (fresh / "案卷水位记录.json").is_file()
    assert code_of(lambda: ws.configure_workspace(work_root=fresh, download_dir=downloads, config_path=tmp_path / "fresh.toml")) == "WRITER_IDENTITY_UNKNOWN"


def test_c4_register_plans_and_the_enterprise_batch_are_writes_of_the_data_root(tmp_path):
    business = tmp_path / "root"
    business.mkdir()
    before = tree(tmp_path)
    for name in ("plan_enterprises", "plan_online_sales", "plan_label_list"):
        call = lambda name=name: getattr(register, name)(list_path=tmp_path / "l.json", list_sha="a" * 64, contract_path=tmp_path / "c.json", contract_sha="b" * 64,
                                                        target={}, transport=None, business_root=business, day=DAY)
        assert code_of(call) == "WRITER_IDENTITY_UNKNOWN", name
    assert tree(tmp_path) == before


def test_c5_the_known_case_scripts_take_the_same_options(tmp_path):
    for module in (capture, package):
        text = Path(module.__file__).read_text(encoding="utf-8")
        assert "writer_session" in text and "add_writer_options" in text
    args = type("A", (), {"run_key": "", "date": None, "manual_run": None, "maintenance_authorization": "ma-x"})()
    with wg.writer_session(args):
        assert wg.current_authorization() == "ma-x" and wg.current_identity() is None
    assert wg.current_authorization() is None


# -------------------------------------------------------------------------------------------------------------- D the organisation stages

@pytest.fixture()
def fresh_case(tmp_path):
    with ambient():
        return Case(tmp_path)


def test_d1_an_organisation_stage_in_the_configured_workspace_is_refused_before_its_first_file(fresh_case, capsys, monkeypatch):
    case = fresh_case
    before = tree(case.layout.root)
    timed = []
    monkeypatch.setattr(cli, "record_command_timing", lambda *a, **k: timed.append(a[-1]))
    capsys.readouterr()
    assert case.run("inventory", str(case.zip), "--work-dir", str(case.work)) == 5
    err = capsys.readouterr().err
    assert "WRITER_IDENTITY_UNKNOWN" in err and "--maintenance-authorization" in err
    assert tree(case.layout.root) == before and not (case.work / "inventory.json").exists()
    assert timed == []                                              # a refused command records no timing either


def test_d2_the_same_stage_under_a_grant_for_organize_runs_and_the_waterline_inside_it_is_covered(fresh_case, capsys):
    case = fresh_case
    permit = maintenance_grant(runtime_of(case), actions=("organize.*",), targets=(f"case:{PROJECT}",))
    capsys.readouterr()
    assert case.run("inventory", str(case.zip), "--work-dir", str(case.work), "--maintenance-authorization", permit) == 0
    assert (case.work / "inventory.json").is_file()


# --------------------------------------------------------------------------------------- E what r7's independent acceptance sent back

def test_e1_a_first_resolution_that_fails_on_io_starts_no_write_function_and_leaves_no_landing(tmp_path):
    called = []

    @wg.guarded_call("probe.write", layout_of=lambda a: type("L", (), {"root": tmp_path})(), targets_of=lambda a: (_ for _ in ()).throw(OSError("disk")))
    def write(value):
        called.append(value)
        (tmp_path / "landed").write_text("x")

    (tmp_path / "运行记录").mkdir()
    with pytest.raises(wg.GuardRefused) as refused:
        write(1)
    assert refused.value.code == "TARGET_DRIFT" and called == [] and not (tmp_path / "landed").exists()

    @wg.guarded_call("probe.args", layout_of=lambda a: type("L", (), {"root": tmp_path})(), targets_of=lambda a: [wg.target_key("case", a["missing"])])
    def bad_arguments(value):
        called.append("bad")
        return "its own error"

    assert bad_arguments(1) == "its own error"                       # an argument error is still the function's own to report


def test_e2_a_real_source_entry_with_an_unreadable_batch_state_lands_nothing(case, monkeypatch):
    with ambient():
        source.begin_capture(case.layout, {}, batch_id="e2-batch") if False else None
    batch = case.layout.batch_dir("e2-batch")
    batch.mkdir(parents=True)
    (batch / "browser-capture.json").write_text("{ not json", encoding="utf-8")
    before = tree(case.layout.root)
    for call in (lambda: source.request_case_material_collection(case.layout, "e2-batch", "rw-1", PROJECT),
                 lambda: source.add_detail(case.layout, "e2-batch", "rw-1", {}, source_url="https://x/#/detail?RWID=rw-1")):
        assert code_of(call) == "TARGET_DRIFT"
    assert tree(case.layout.root) == before


def test_e3_the_root_scan_is_never_answered_from_a_cache(case, monkeypatch):
    runtime = runtime_of(case)
    with ambient():
        writer = bound_writer(runtime)
    path = nightly._run_dir(runtime, writer.lane) / "run.json"
    run = json.loads(path.read_text(encoding="utf-8"))
    ended = {**run, "executions": [{**item, "endedAt": "2026-12-22T03:00:00+08:00", "endState": "ENDED"} for item in run["executions"]]}
    path.write_text(json.dumps(ended), encoding="utf-8")
    assert wg._root_live(runtime) == []                              # primed: nothing in flight
    real_read = nightly.read_run_record
    monkeypatch.setattr(wg, "_file_signature", lambda p: (1, 1, 1, 1))     # every record now has "the same file identity" as the one that was read
    monkeypatch.setattr(nightly, "read_run_record", lambda root, lane: (lambda r: (r[0], (1, 1, 1, 1), r[2]))(real_read(root, lane)))
    path.write_text(json.dumps(run), encoding="utf-8")               # a live execution again
    assert wg._root_live(runtime) == [(writer.lane, writer.run_key)]
    with ambient():
        pass
    assert code_of(lambda: ws.upsert_case(case.layout, "99999999T202600002", state="DISCOVERED")) == "WRITER_IDENTITY_UNKNOWN"


def _events(tmp_path, *events):
    ledger = sync.Ledger(tmp_path / "ledger", isolated_test=True)
    key = "k" * 32
    for event in events:
        ledger._write_line(ledger._events_path(key), json.dumps(event) + "\n")
    return ledger, key


@pytest.mark.parametrize("label,events,expected", [
    ("empty", [], "CLEAR"),
    ("intent-final-ok", [{"event": "intent", "intentId": "i1"}, {"event": "final", "intentId": "i1", "status": "OK"}], "CLEAR"),
    ("intent-bound-final", [{"event": "intent", "intentId": "i1"}, {"event": "bound", "intentId": "i1"}, {"event": "final", "intentId": "i1", "status": "OK"}], "CLEAR"),
    ("intent-only", [{"event": "intent", "intentId": "i1"}], "BLOCKED"),
    ("final-failed", [{"event": "intent", "intentId": "i1"}, {"event": "final", "intentId": "i1", "status": "FAILED"}], "BLOCKED"),
    ("unknown-kind", [{"event": "mystery", "intentId": "i1"}], "BLOCKED"),
    ("unknown-kind-after-clear", [{"event": "intent", "intentId": "i1"}, {"event": "final", "intentId": "i1", "status": "OK"}, {"event": "mystery"}], "BLOCKED"),
    ("orphan-final", [{"event": "final", "intentId": "nobody", "status": "OK"}], "BLOCKED"),
    ("orphan-reconciled", [{"event": "reconciled", "intentId": "nobody", "outcome": "APPLIED"}], "BLOCKED"),
    ("orphan-human-release", [{"event": "human_release", "intentId": "nobody", "reason": "old"}], "BLOCKED"),
    ("final-of-another-intent", [{"event": "intent", "intentId": "i1"}, {"event": "final", "intentId": "i2", "status": "OK"}], "BLOCKED"),
    ("not-an-object", [[1, 2]], "BLOCKED"),
    ("no-event-field", [{"intentId": "i1"}], "BLOCKED"),
])
def test_e4_the_ledger_never_reads_an_event_it_does_not_understand_as_clear(tmp_path, label, events, expected):
    ledger, key = _events(tmp_path, *events)
    assert ledger.state(key)["state"] == expected, label


def test_e5_an_unreadable_journal_is_never_read_as_no_pending_project_action(tmp_path):
    runtime = tmp_path / "运行记录"
    folder = wg._guard_dir(runtime)
    folder.mkdir(parents=True)
    journal = folder / "x.jsonl"
    journal.write_bytes(b'{"event": "note", "text": "project_intent"}\n{ broken "project_x\n{"event": "other"}\n')          # a damaged line in the middle
    with pytest.raises(wg.GuardRefused) as refused:
        wg.all_pending_project_actions(runtime)
    assert refused.value.code == "JOURNAL_UNREADABLE"
    journal.write_bytes(b'[1, "project_intent"]\n{}\n')                                                                      # a line that is not an event
    with pytest.raises(wg.GuardRefused):
        wg.all_pending_project_actions(runtime)
    journal.write_bytes(b'{"event": "project_intent", "binding": {}}\n')                                                      # a project record without its key
    with pytest.raises(wg.GuardRefused):
        wg.all_pending_project_actions(runtime)
    journal.write_bytes(b'{"event": "other", "text": "project_intent"}\n{ torn "project_')
    assert wg.all_pending_project_actions(runtime) == []              # only a torn *last* line is the append that never became durable
    journal.unlink()
    journal.mkdir()                                                   # a "journal" that cannot be read as a file
    with pytest.raises(wg.GuardRefused) as unreadable:
        wg.all_pending_project_actions(runtime)
    assert unreadable.value.code == "JOURNAL_UNREADABLE"


def test_e6_create_enterprises_does_not_start_unlocked_when_its_batch_cannot_be_read(tmp_path, monkeypatch):
    batch = tmp_path / "运行记录" / "主动登记" / "b"
    batch.mkdir(parents=True)
    started = []
    monkeypatch.setattr(register, "_create_enterprises", lambda **kwargs: started.append(1))
    monkeypatch.setattr(register, "_load", lambda path: (_ for _ in ()).throw(OSError("denied")))
    with pytest.raises(wg.GuardRefused) as refused:
        register.create_enterprises(batch_dir=batch, contract_path=tmp_path / "c", contract_sha="x", target={}, transport=None)
    assert refused.value.code == "TARGET_DRIFT" and started == []


def test_e7_a_payload_file_that_cannot_be_read_names_no_case_and_starts_nothing(case, tmp_path):
    folder = tmp_path / "payload-is-a-folder"
    folder.mkdir()
    arguments = {"workspace": case.layout, "batch_id": "b-1", "rwid": "rw-1", "detail": folder}
    assert code_of(lambda: source._batch_targets(arguments)) == "TARGET_DRIFT"             # exists, cannot be read: the scope is unknown
    arguments["detail"] = tmp_path / "does-not-exist.json"
    assert source._batch_targets(arguments)                                                # a missing file is the function's own error
    (tmp_path / "bad.json").write_text("{ not json", encoding="utf-8")
    arguments["detail"] = tmp_path / "bad.json"
    assert source._batch_targets(arguments)                                                # content that is not a payload is the function's own error too


def test_d3_every_leaf_command_accepts_the_maintenance_option():
    parser = cli.build_parser()

    def leaves(node, prefix=""):
        children = [a for a in node._actions if isinstance(a, cli.argparse._SubParsersAction)]
        if not children:
            yield prefix, node
            return
        for action in children:
            for name, child in action.choices.items():
                yield from leaves(child, f"{prefix} {name}".strip())

    missing = [name for name, node in leaves(parser) if not any("--maintenance-authorization" in a.option_strings for a in node._actions)]
    assert missing == []


# --------------------------------------------------------------------------------------------------------------------- F the nested archive

def test_f1_an_archive_inside_the_callers_case_and_waterline_guard_settles_in_one_call(case):
    runtime = runtime_of(case)
    targets = [wg.target_key("case", PROJECT), wg.target_key("waterline", "case-waterline")]
    permit = maintenance_grant(runtime, actions=("local.*",), targets=("case:*", "waterline:*"))
    with wg.authorized(permit):
        with wg.guarded(runtime, targets, action="local.verify-and-archive:outer", journal=True):
            assert completion.verify_and_archive(cli, case.layout, PROJECT, archive=True)["status"] == "COMPLETED"
    assert all(wg.pending_intents(runtime, t) == [] for t in targets)


def test_f2_a_rolled_back_archive_inside_the_same_outer_guard_is_partly_applied_and_stays_for_reconcile(case, monkeypatch):
    runtime = runtime_of(case)
    targets = [wg.target_key("case", PROJECT), wg.target_key("waterline", "case-waterline")]
    permit = maintenance_grant(runtime, actions=("local.*",), targets=("case:*", "waterline:*"))
    real = ws._save_waterline_unlocked
    monkeypatch.setattr(ws, "_save_waterline_unlocked", lambda layout, value: (_ for _ in ()).throw(OSError("disk full")))
    with wg.authorized(permit), pytest.raises(OSError):
        with wg.guarded(runtime, targets, action="local.verify-and-archive:outer", journal=True):
            completion.verify_and_archive(cli, case.layout, PROJECT, archive=True)
    monkeypatch.setattr(ws, "_save_waterline_unlocked", real)
    assert case.work.is_dir() and case.pending.is_dir()                                     # rolled back
    pending = wg.pending_intents(runtime, targets[0])                                       # a proof was written durably and the archive rolled back: partly applied
    assert [p["action"] for p in pending] == ["local.verify-and-archive:outer"]            # stays for a read-only reconcile - never a false APPLIED or NOT_APPLIED
    assert any(e["mode"] == "moved" for e in pending[0]["effects"])


def test_f3_effects_of_a_moved_folder_are_read_back_where_it_went():
    import tempfile

    with tempfile.TemporaryDirectory() as raw:
        base = Path(raw)
        (base / "work").mkdir()
        proof = base / "work" / "proof.json"
        proof.write_bytes(b"proof")
        digest = hashlib.sha256(b"proof").hexdigest()
        effects = [{"mode": "replace", "path": str(proof), "before": None, "after": digest}, {"mode": "moved", "from": str(base / "work"), "to": str(base / "history")}]
        assert wg.check_effects(effects)[0] == "APPLIED"                                   # moved back / not moved yet: the file is where it was written
        (base / "work").rename(base / "history")
        assert wg.check_effects(effects)[0] == "APPLIED"                                   # moved: read back in the history folder
        (base / "history" / "proof.json").write_bytes(b"changed")
        assert wg.check_effects(effects)[0] == "UNKNOWN"                                   # the content is not what was written
        (base / "history" / "proof.json").unlink()
        assert wg.check_effects(effects)[0] == "NOT_APPLIED"


def test_f4_a_file_created_and_replaced_by_the_next_step_reads_back_as_the_last_write():
    import tempfile

    with tempfile.TemporaryDirectory() as raw:
        path = Path(raw) / "f.json"
        first, last = hashlib.sha256(b"one").hexdigest(), hashlib.sha256(b"two").hexdigest()
        effects = [{"mode": "file", "path": str(path), "sha": first}, {"mode": "replace", "path": str(path), "before": first, "after": last}]
        path.write_bytes(b"two")
        assert wg.check_effects(effects)[0] == "APPLIED"
        path.unlink()
        assert wg.check_effects(effects)[0] == "NOT_APPLIED"


# --------------------------------------------------------------------------------------------------------------- G the inventory is complete

PRIMITIVES = {"_atomic", "_atomic_bytes", "_write_json", "_write_json_exclusive", "_append_line", "_write_line", "_save_waterline_unlocked", "write_json"}
SHUTIL = {"copy", "copy2", "copyfile", "copytree", "move", "rmtree"}
PATH_METHODS = {"write_text", "write_bytes", "unlink", "rename", "touch", "symlink_to", "truncate"}
OS_METHODS = {"replace", "rename", "remove", "unlink", "rmdir", "makedirs", "write"}


def _opens_for_writing(call: ast.Call) -> bool:
    mode = call.args[0].value if call.args and isinstance(call.args[0], ast.Constant) else None
    mode = next((k.value.value for k in call.keywords if k.arg == "mode" and isinstance(k.value, ast.Constant)), mode)
    return isinstance(mode, str) and any(c in mode for c in "wax+")


def _writers() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for path in sorted(SCRIPTS.glob("*.py")):
        if path.name.startswith(("test_", "testlib")) or path.name in {"conftest.py", "write_point_inventory.py"}:
            continue
        for function in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            hits: set[str] = set()
            for call in (n for n in ast.walk(function) if isinstance(n, ast.Call)):
                target = call.func
                if isinstance(target, ast.Name):
                    if target.id in PRIMITIVES:
                        hits.add(target.id)
                    elif target.id == "open":
                        mode = call.args[1].value if len(call.args) > 1 and isinstance(call.args[1], ast.Constant) else None
                        mode = next((k.value.value for k in call.keywords if k.arg == "mode" and isinstance(k.value, ast.Constant)), mode)
                        if mode and any(c in str(mode) for c in "wax+"):
                            hits.add("open")
                elif isinstance(target, ast.Attribute):
                    owner = target.value.id if isinstance(target.value, ast.Name) else ""
                    if target.attr in PRIMITIVES:
                        hits.add(target.attr)
                    elif owner == "shutil" and target.attr in SHUTIL:
                        hits.add("shutil." + target.attr)
                    elif owner == "os" and target.attr in OS_METHODS:
                        hits.add("os." + target.attr)
                    elif target.attr in PATH_METHODS:
                        hits.add("." + target.attr)
                    elif target.attr == "open" and owner not in {"os", "webbrowser", "Image", "zipfile", "tarfile", "io", "codecs", "sqlite3", "shelve"} and _opens_for_writing(call):
                        hits.add(".open(w)")                                          # r9: Path.open("w"/"a"/"x"/"+") and friends
                    elif owner == "os" and target.attr == "open" and "ast.unparse" and any(flag in ast.unparse(call) for flag in ("O_WRONLY", "O_CREAT", "O_RDWR", "O_APPEND")):
                        hits.add("os.open(w)")
                    elif target.attr == "save" and call.args:
                        hits.add(".save")                                             # r9: image / workbook save
                    elif target.attr == "replace" and len(call.args) == 1 and not call.keywords and not isinstance(call.args[0], ast.Constant):
                        hits.add(".replace")
            if hits:
                found[f"{path.name}:{function.name}"] = sorted(hits)
    return found


def test_g1_every_function_that_writes_a_file_is_classified_in_the_inventory():
    found = set(_writers())
    assert found - set(WRITE_POINTS) == set(), "新的写文件函数没有登记到 write_point_inventory.py：先判定它受不受写入保护"
    assert set(WRITE_POINTS) - found == set(), "登记表里有已不存在的写点：同步删除"
    assert all(label.split(":", 1)[0] in {"G", "H", "D", "I", "OPEN"} for label in WRITE_POINTS.values())

# -------------------------------------------------------------------------------------------- H the architecture ruling: two credentials only

def test_h1_a_maintenance_grant_covers_one_round_and_a_second_round_is_refused_with_nothing_written(case, capsys):
    runtime = runtime_of(case)
    permit = maintenance_grant(runtime, actions=("probe",), targets=("synthetic:t",))
    target = wg.target_key("synthetic", "t")
    first, second, third = runtime.parent / "one.bin", runtime.parent / "two.bin", runtime.parent / "three.bin"
    with wg.authorized(permit):
        for number, path in enumerate((first, second)):                 # several guarded writes inside one block are one round
            with wg.guarded(runtime, [target], action=f"probe:a{number}") as guard:
                guard.expect_replace(path, b"x")
                guard.began = True
                path.write_bytes(b"x")
                guard.settle("APPLIED", "x")
    assert first.exists() and second.exists() and wg._round_file(runtime, permit).is_file()
    with wg.authorized(permit):                                         # another block (another command) with the same grant: a second round
        assert code_of(lambda: wg.guarded(runtime, [target], action="probe:b").__enter__()) == "MANUAL_AUTHORIZATION_CONSUMED"
    assert not third.exists()
    permit2 = maintenance_grant(runtime, actions=("local.verify-and-archive",), targets=(f"case:{PROJECT}",))
    capsys.readouterr()
    assert case.run("local-verify", "--project", PROJECT, "--maintenance-authorization", permit2) == 0
    capsys.readouterr()
    assert case.run("local-verify", "--project", PROJECT, "--maintenance-authorization", permit2) == 5
    assert "MANUAL_AUTHORIZATION_CONSUMED" in capsys.readouterr().err


def test_h1b_a_second_block_is_also_refused_at_its_first_landing_when_the_first_claimed_after_its_entry_check(case):
    runtime = runtime_of(case)
    permit = maintenance_grant(runtime, actions=("probe",), targets=("synthetic:t",))
    target = wg.target_key("synthetic", "t")
    path = runtime.parent / "late.bin"
    with wg.authorized(permit):
        with wg.guarded(runtime, [target], action="probe:late") as guard:        # entry check passes: nobody has claimed yet
            other = runtime.parent / "other.bin"
            with wg.authorized(permit):                                           # a nested block with the same grant is the same round
                pass
            wg._spend_round(runtime, permit, "another-block-token", claim=True)   # another process claims the round in between
            with pytest.raises(wg.GuardRefused) as refused:
                guard.expect_replace(path, b"x")
            assert refused.value.code == "MANUAL_AUTHORIZATION_CONSUMED"
    assert not path.exists() and not other.exists()


def test_h2_a_grant_is_valid_on_the_business_day_it_was_signed_and_not_after(case):
    runtime = runtime_of(case)
    target = wg.target_key("synthetic", "t")
    record = wg.load_manual_grant(runtime, maintenance_grant(runtime, actions=("probe",), targets=("synthetic:t",), ttl=24 * 3600))
    issued = wg.datetime.fromisoformat(record["issuedAt"])
    midnight = issued.replace(hour=0, minute=0, second=0, microsecond=0) + wg.timedelta(days=1)
    assert record["businessDay"] == issued.date().isoformat() and wg.datetime.fromisoformat(record["expiresAt"]) <= midnight and record["rounds"] == 1
    for label, changes in (("yesterday", {"businessDay": "2020-01-01"}), ("missing", {"businessDay": None})):
        permit = maintenance_grant(runtime, actions=("probe",), targets=("synthetic:t",))
        forge(runtime, permit, **changes)
        with wg.authorized(permit):
            assert code_of(lambda: wg.guarded(runtime, [target], action="probe:a").__enter__()) == "MANUAL_AUTHORIZATION_EXPIRED", label


REAL_DATETIME = wg.datetime


class _Clock:
    """A ``datetime`` whose ``now`` is a chosen moment: only the grant's own day arithmetic is under test."""

    def __init__(self, moment):
        self.moment = moment

    def __getattr__(self, name):
        return getattr(REAL_DATETIME, name)

    def now(self, tz=None):
        return self.moment.astimezone(tz) if tz else self.moment


def test_h2b_a_grant_signed_late_in_the_day_stops_at_midnight_whatever_its_ttl(case, monkeypatch):
    runtime = runtime_of(case)
    evening = REAL_DATETIME(2026, 12, 22, 23, 50, tzinfo=wg.SHANGHAI)
    monkeypatch.setattr(wg, "datetime", _Clock(evening))
    record = wg.load_manual_grant(runtime, maintenance_grant(runtime, actions=("probe",), targets=("synthetic:t",), ttl=8 * 3600))
    assert record["expiresAt"] == "2026-12-23T00:00:00+08:00" and record["businessDay"] == "2026-12-22"
    target = wg.target_key("synthetic", "t")
    monkeypatch.setattr(wg, "datetime", _Clock(REAL_DATETIME(2026, 12, 23, 0, 0, 30, tzinfo=wg.SHANGHAI)))
    with wg.authorized(record["id"]):
        assert code_of(lambda: wg.guarded(runtime, [target], action="probe:a").__enter__()) == "MANUAL_AUTHORIZATION_EXPIRED"


def test_h3_the_authorisation_of_a_manual_round_ends_with_its_bind_end(case, monkeypatch):
    """r9 (r8 独验 M1): no wall clock and no whole seconds - the end of a round is its authorisation number, or an end strictly later than the signing
    instant in nanoseconds. A grant signed after the bind-end in the very same second is the next round's."""
    from scripts.testlib_manual import widen

    runtime = runtime_of(case)
    lane = "2026-12-22@m1"
    permit = grant_for(runtime, lane)
    base = 1_800_000_000_000_000_000
    widen(runtime, permit, issuedAtNs=base, issuedAt="2026-12-22T10:00:00+08:00")
    verifier = wg.RecordManualAuthority()

    def verify():
        verifier.verify(root=runtime, lane=lane, grant_id=permit, action="nightly.bind", targets=[wg.lane_target(lane)])

    def run_with(*ends, closed=()):
        executions = [{"sessionId": "s", "receipt": "r", "boundAt": "2026-12-22T09:00:00+08:00", **({"endedAt": "2026-12-22T10:00:00+08:00", "endState": "ENDED", "endedAtNs": e} if e is not None else {})}
                      for e in ends]
        return {"executions": executions, "endedAuthorizations": list(closed)}

    for label, run, expected in (("no run", None, None), ("still running", run_with(None), None),
                                 ("ended before it was signed (same second, earlier microsecond)", run_with(base - 1), None),
                                 ("ended at the very same instant", run_with(base), None),
                                 ("ended after it was signed (same second, later microsecond)", run_with(base + 1), "MANUAL_AUTHORIZATION_ENDED"),
                                 ("one of two ended later", run_with(None, base + 5_000), "MANUAL_AUTHORIZATION_ENDED"),
                                 ("closed by number although its end instant is earlier", run_with(base - 10**9, closed=[permit]), "MANUAL_AUTHORIZATION_ENDED"),
                                 ("another authorisation was closed", run_with(base - 1, closed=["ma-someone-else"]), None)):
        monkeypatch.setattr(wg, "_lane_run", lambda root, name, run=run: run)
        if expected is None:
            verify()
        else:
            with pytest.raises(wg.GuardRefused) as refused:
                verify()
            assert refused.value.code == expected, label


def test_h3b_a_bind_end_closes_the_authorisations_of_its_round_by_number_and_the_next_one_in_the_same_second_stays_valid(case):
    """The real flow of the flaky test: grant A, begin, bind, bind-end, grant B in the same second - A is over, B is the next round's."""
    from scripts.testlib_manual import bound_manual_writer

    runtime = runtime_of(case)
    with ambient():
        writer = bound_manual_writer(runtime, day="2026-12-26", name="same-second")
    lane = writer.lane
    old = nightly._load(nightly._run_dir(runtime, lane) / "run.json", {})["manualAuthorization"]["id"]
    item = nightly._load(nightly._run_dir(runtime, lane) / "run.json", {})["executions"][0]
    nightly.bind_end(runtime, lane, receipt=item["receipt"], state="LOST", run_key=writer.run_key)
    fresh = grant_for(runtime, lane)                                       # signed right after the end: the same second, a later instant
    run = nightly._load(nightly._run_dir(runtime, lane) / "run.json", {})
    assert old in run["endedAuthorizations"] and fresh not in run["endedAuthorizations"] and isinstance(run["executions"][0]["endedAtNs"], int)
    verifier = wg.RecordManualAuthority()
    with pytest.raises(wg.GuardRefused) as refused:
        verifier.verify(root=runtime, lane=lane, grant_id=old, action="nightly.bind", targets=[wg.lane_target(lane)])
    assert refused.value.code == "MANUAL_AUTHORIZATION_ENDED"
    assert verifier.verify(root=runtime, lane=lane, grant_id=fresh, action="nightly.bind", targets=[wg.lane_target(lane)]).record_id == fresh


def grant_for(runtime, lane):
    from scripts.testlib_manual import grant
    return grant(runtime, lane)["id"]


def test_h4_the_commands_that_change_the_guards_own_state_take_the_same_credential(case, capsys):
    root = str(case.layout.root)
    for argv, action in ((["write-guard", "reconcile", "--business-root", root, "--target", "synthetic:t", "--intent", "i-1"], "guard.reconcile"),
                         (["write-guard", "release-hold", "--business-root", root, "--target", "synthetic:t", "--original-writer", "nt/H#1", "--parent-stopped", "--children-stopped"],
                          "guard.release-hold")):
        capsys.readouterr()
        assert cli.main(argv) == 5
        err = capsys.readouterr().err
        assert "WRITER_IDENTITY_UNKNOWN" in err and action in err and "--maintenance-authorization" in err
        permit = maintenance_grant(runtime_of(case), actions=("probe.other",), targets=("synthetic:t",))
        assert cli.main(argv + ["--maintenance-authorization", permit]) == 5
        assert "MANUAL_AUTHORIZATION_SCOPE" in capsys.readouterr().err


def test_h5_no_production_code_installs_a_host_manual_or_project_authority():
    """The only ways to a credential are the gateway's host authority and a person's signed record: production code never installs a stand-in."""
    found = []
    for path in sorted(SCRIPTS.glob("*.py")):
        if path.name.startswith(("test_", "testlib")) or path.name in {"conftest.py", "write_guard.py"}:
            continue
        for call in (n for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if isinstance(n, ast.Call)):
            if ast.unparse(call.func).rsplit(".", 1)[-1] in {"install_host_authority", "install_manual_authority", "install_project_ledger"}:
                found.append(f"{path.name}:{call.lineno}")
    assert found == []



GUARD_SITES = {
    "amendment.py": {"abandon", "amend"}, "capture_source_case.py": {"capture_known_case"}, "feishu_exceptions.py": {"apply"}, "feishu_mirror.py": {"mirror", "mirror_table"},
    "feishu_period.py": {"apply", "run"}, "feishu_register.py": {"_guarded_plan", "create_enterprises", "decorate", "wrapper"}, "feishu_source_sync.py": {"guarded_cloud_write", "locks"},
    "local_completion.py": {"verify_and_archive", "write_confirmed_documents"}, "manual_intake.py": {"accept", "acknowledge_gaps", "rebind_classification_evidence", "resolve_pending"},
    "nightly.py": {"_lane_guard"}, "package_source_case.py": {"package_known_case"}, "registry_cli.py": {"_organization_guard"}, "source_intake.py": {"_guarded_intake"},
    "supplements.py": {"attach"}, "workspace_state.py": {"_waterline_lock", "configure_workspace"},
}


def test_g2_the_places_that_open_a_write_guard_are_the_known_ones():
    found: dict[str, set[str]] = {}
    for path in sorted(SCRIPTS.glob("*.py")):
        if path.name.startswith(("test_", "testlib")) or path.name in {"conftest.py", "write_guard.py", "write_point_inventory.py"}:
            continue
        for function in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for call in (n for n in ast.walk(function) if isinstance(n, ast.Call)):
                name = ast.unparse(call.func)
                if name in {"write_guard.guarded", "guarded", "write_guard.guarded_call", "write_guard.guarded_cloud_write", "sync.guarded_cloud_write", "source.write_guard.guarded_call"}:
                    found.setdefault(path.name, set()).add(function.name)
    assert found == GUARD_SITES, "开写入保护的位置变了：核对新位置是否按 r8 策略要求受管身份或维护授权，再更新本表"

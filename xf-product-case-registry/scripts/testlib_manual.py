"""Test helper: a person at a terminal, played by a stream pair whose ``isatty`` is true and that types back the phrase it is shown."""

from __future__ import annotations

import re
from pathlib import Path

import scripts.write_guard as wg


class Tty:
    def __init__(self, tty: bool = True, answer=None):
        self.tty, self.shown, self.answer = tty, "", answer

    def isatty(self):
        return self.tty

    def write(self, text):
        self.shown += text

    def flush(self):
        pass

    def readline(self):
        if self.answer is not None:
            return self.answer
        match = re.search(r"AUTHORIZE \S+ [0-9a-f]+", self.shown)
        return (match.group(0) if match else "") + "\n"


INERT_SCHEDULED = wg.HostRecord("inert-host-record", "scheduled", "inert-message", "inert-generation")
INERT_MANUAL = wg.HostRecord("inert-manual-record", "manual", "inert-message", "inert-generation")
TEST_ISSUANCE = wg.HostIssuance(source="manual", message_id="msg-test-0001", generation="gen-test-0001")


def inert_host():
    """A trusted-host stand-in that vouches for any scheduled execution and returns a complete host record."""
    return type("Host", (), {"verify": lambda self, identity, targets: INERT_SCHEDULED})()


def grant(runtime: Path, lane: str, *, operator: str = "测试操作者", reason: str = "测试人工授权", ttl: int = 3600, actions=("*",), targets=("*",),
          issuance: "wg.HostIssuance" = TEST_ISSUANCE) -> dict:
    """A record the reference host writes (r9: the test host; no terminal, no command can do this)."""
    return wg.issue_manual_authorization(runtime, lane=lane, operator=operator, reason=reason, issuance=issuance, ttl_seconds=ttl, actions=actions, targets=targets)


def bound_writer(runtime: Path, day: str = "2026-12-22", name: str = "writer") -> "wg.WriterIdentity":
    """Test helper (r5): open the regular lane of ``day`` under ``runtime`` and bind one execution; the identity it returns is what a cloud
    write must now present (an anonymous cloud write is refused)."""
    from datetime import datetime

    import scripts.nightly as nightly

    at = datetime.fromisoformat(day + "T02:00:00+08:00")
    if not (nightly._run_dir(runtime, day) / "run.json").is_file():
        nightly.begin(runtime, now=at)
    item = nightly.bind(runtime, day, session_id=f"{name}-session", receipt=f"{name}.json", runner_pid=4_000_007, now=at)["execution"]
    return wg.WriterIdentity(lane=day, run_key=nightly.execution_key(item))


def bound_manual_writer(runtime: Path, day: str = "2026-11-17", name: str = "writer", number: str = "m1") -> "wg.WriterIdentity":
    """Test helper (r5) for tests that run the writer in another process with the **real** guard (no host authority there): a numbered manual
    lane after a finished regular night, opened with a real manual authorisation (re-read from its record on every call, in any process).
    Idempotent: every process that calls it gets the one execution (one generation)."""
    from datetime import datetime

    import scripts.nightly as nightly
    from scripts.test_nightly import _night

    lane = f"{day}@{number}"
    at = datetime.fromisoformat(day + "T05:45:00+08:00")
    if not (nightly._run_dir(runtime, lane) / "run.json").is_file():
        previous = wg.host_authority()
        wg.install_host_authority(inert_host())     # only to lay down the finished regular night
        try:
            if not (nightly._run_dir(runtime, day) / "run.json").is_file():
                _night(runtime, day)
        finally:
            wg.install_host_authority(previous)
        permit = grant(runtime, lane)["id"]
        nightly.begin(runtime, now=at, manual=number, day=day, authorization=permit)
    item = nightly.bind(runtime, lane, session_id=f"{name}-session", receipt=f"{name}.json", runner_pid=4_000_007, now=at)["execution"]
    return wg.WriterIdentity(lane=lane, run_key=nightly.execution_key(item))


class AmbientMaintenance:
    """The real record verifier for every manual lane except the r8 maintenance lane (see ``conftest``): used by the ordinary tests of manual lanes
    and by the child processes they spawn, whose incidental anonymous writes are not what those tests are about."""

    def __init__(self, real=None):
        self.real = real or wg.RecordManualAuthority()

    def verify(self, **kwargs):
        if kwargs.get("lane") == wg.MAINTENANCE_LANE:
            return wg.HostRecord(kwargs.get("grant_id") or INERT_MANUAL.record_id, "manual", INERT_MANUAL.message_id, INERT_MANUAL.generation)
        return self.real.verify(**kwargs)


def ambient_maintenance() -> None:
    """Call at import time of a test module whose spawned child processes write anonymously and incidentally: the child then runs the real manual
    verifier with an ambient maintenance lane, like its parent test does (a spawned process has no ``conftest`` fixture)."""
    wg.install_manual_authority(AmbientMaintenance())


def widen(runtime: Path, grant_id: str, **changes) -> None:
    """Test-only: rewrite one record the way a host with broader needs (or a forger who recomputes the digest) would have it. The issuer itself no longer
    signs match-all patterns (r9, ``test_a8``); tests that need a broad grant for convenience widen a concretely issued one."""
    import json

    path = wg._grant_dir(runtime) / f"{grant_id}.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record.update(changes)
    record["digest"] = wg._grant_digest(record)
    path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")


def maintenance_grant(runtime: Path, *, actions=("?*",), targets=("?*",), ttl: int = 3600, operator: str = "测试操作者", strict: bool = False) -> str:
    """A maintenance grant. ``strict`` goes through the issuer as it is (match-all patterns refused); the default issues a concrete one and widens
    the record to the patterns asked for, so tests of unrelated behaviour keep their convenient broad grants."""
    if strict:
        return grant(runtime, wg.MAINTENANCE_LANE, operator=operator, reason="测试维护授权", ttl=ttl, actions=actions, targets=targets)["id"]
    made = grant(runtime, wg.MAINTENANCE_LANE, operator=operator, reason="测试维护授权", ttl=ttl, actions=("placeholder.action",), targets=("placeholder:target",))["id"]
    widen(runtime, made, actions=[str(a) for a in actions], targets=[str(t) for t in targets])
    return made

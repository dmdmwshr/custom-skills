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


def grant(runtime: Path, lane: str, *, operator: str = "测试操作者", reason: str = "测试人工授权", ttl: int = 3600, actions=("*",), targets=("*",)) -> dict:
    terminal = Tty()
    confirmation = wg.confirm_on_terminal(lane, stdin=terminal, stdout=terminal)
    return wg.issue_manual_authorization(runtime, lane=lane, operator=operator, reason=reason, confirmation=confirmation, ttl_seconds=ttl, actions=actions, targets=targets)

"""Test host launcher (r9): runs the real project entry in a fresh process the way a trusted host would - with the host's authorisation verifier
installed (here the reference record verifier). No host *execution* authority is installed, so regular scheduled lanes stay refused exactly as
in production. Production's own command line installs nothing: that is what the tests that call ``registry_cli.py`` directly see."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import registry_cli  # noqa: E402
import write_guard  # noqa: E402

if __name__ == "__main__":
    write_guard.install_manual_authority(write_guard.RecordManualAuthority())
    sys.exit(registry_cli.main())

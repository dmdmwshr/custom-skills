"""Test-only setup. Production has no host authority and no switch for one (see ``write_guard``); the ordinary unit tests that exercise
other behaviour run with inert stand-ins (trusted host, manual authorisation) so they can open a regular lane or a manual lane. Tests of the
guard itself opt out with the markers ``real_host_authority`` / ``real_manual_authority`` and then see exactly what production sees: no host
authority installed, and the record verifier for manual authorisations."""

import pytest


class _InertHost:
    def verify(self, identity, targets):  # noqa: ARG002 - stand-in for the trusted host in unrelated tests
        from scripts.testlib_manual import INERT_SCHEDULED
        return INERT_SCHEDULED


class _InertManual:
    def verify(self, **kwargs):  # noqa: ARG002 - stand-in for an independent manual authorisation in unrelated tests
        from scripts.testlib_manual import INERT_MANUAL
        return INERT_MANUAL


def pytest_configure(config):
    config.addinivalue_line("markers", "real_write_policy: also run the r8 maintenance-authorisation policy for real (implies real_manual_authority)")
    config.addinivalue_line("markers", "real_host_authority: run without the inert host stand-in (production view)")
    config.addinivalue_line("markers", "real_manual_authority: run with the real manual-authorisation record verifier (production view)")


@pytest.fixture(autouse=True)
def _inert_host_authority(request):
    import scripts.write_guard as guard

    real_manual = guard.RecordManualAuthority()
    if request.node.get_closest_marker("real_host_authority"):
        guard.install_host_authority(None)
    else:
        guard.install_host_authority(_InertHost())
    if request.node.get_closest_marker("real_write_policy"):
        guard.install_manual_authority(real_manual)
    elif request.node.get_closest_marker("real_manual_authority"):
        from scripts.testlib_manual import AmbientMaintenance

        guard.install_manual_authority(AmbientMaintenance(real_manual))
    else:
        guard.install_manual_authority(_InertManual())
    yield
    guard.install_host_authority(None)
    guard.install_manual_authority(None)                              # r9: production default - no verifier unless the trusted host installs one

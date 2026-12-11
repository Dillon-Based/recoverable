"""Sample live tests for tests/test_live_results.py: one per recorded status.

Not collected by the suite (no `test_` prefix); the test passes this file to a
child pytest with `RECOVERABLE_LIVE=1 -m live --live-results`.
"""

import pytest

pytestmark = [pytest.mark.live, pytest.mark.p3]


@pytest.fixture
def estate():
    raise RuntimeError("no deployed estate")


@pytest.mark.covers("9.1:AC-1")
def test_passes():
    assert True


@pytest.mark.covers("9.1:AC-2", "9.2:verify")
def test_fails():
    assert 1 == 2, "observed 1"


@pytest.mark.covers("9.1:AC-3")
def test_blocked_without_estate(estate):
    pass


@pytest.mark.covers("9.1:AC-4")
def test_skipped():
    pytest.skip("switch not deployed")


def test_without_covers():
    assert True

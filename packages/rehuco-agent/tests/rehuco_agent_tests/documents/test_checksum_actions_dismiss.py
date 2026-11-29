"""Tests for dismissing a checksum run's finding from the document's banner (#709).

Kept apart from `test_checksum_actions.py`, whose fixtures it imports, since that module is past its size cap.
"""

from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.checksum_actions import ChecksumActions
from rehuco_core import ChecksumReport

from .test_checksum_actions import (  # noqa: F401  # pylint: disable=unused-import
    TIMEOUT,
    VIDEO,
    fixture_actions,
    fixture_model,
    fixture_queue,
    fixture_recorded,
)


def test_dismissing_the_finding_clears_it(qtbot: QtBot, mocker: MockerFixture, actions: ChecksumActions) -> None:
    """The banner's ``[x]`` on a run's finding forgets it, and says so; the next run's finding shows as usual.

    **Test steps:**

    * run a verify to its finding
    * dismiss it, waiting for ``finding_changed``
    * verify the finding is empty and reads as clean
    """
    mocker.patch("rehuco_core.checksum_jobs.verify_checksums", return_value=ChecksumReport(statuses={VIDEO: "matched"}))
    with qtbot.waitSignal(actions.finding_changed, timeout=TIMEOUT):
        actions.verify_action.trigger()

    with qtbot.waitSignal(actions.finding_changed, timeout=TIMEOUT):
        actions.dismiss_finding()

    assert actions.finding == ""
    assert actions.finding_clean


def test_dismissing_with_no_finding_changes_nothing(qtbot: QtBot, actions: ChecksumActions) -> None:
    """Before any run there is nothing to dismiss, and nothing is said to have changed.

    **Test steps:**

    * dismiss, watching ``finding_changed``
    * verify it did not fire
    """
    with qtbot.assertNotEmitted(actions.finding_changed):
        actions.dismiss_finding()

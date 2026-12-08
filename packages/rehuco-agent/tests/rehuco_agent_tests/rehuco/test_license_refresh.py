"""Tests for the controller of *Refresh License* (#688, #724, [[assets#licenses]]): that a refresh is a job on the
queue, and that one ending with records holding a text the store changed leaves one banner notice, whose *Update…*
asks for the License Update and whose ``[x]`` sends it away; and that every license job it enqueues says the rows it
wrote once it ends.

A real task queue and the Tasks dock's real model over it, real records under ``tmp_path``, and a stand-in for the
store; the job itself is tested with the scraping tests.
"""

from collections.abc import Generator
from pathlib import Path
from typing import Final
from unittest.mock import Mock

from borco_pyside.widgets import MessageBannerSeverity
from pytest import fixture, mark
from pytestqt.qtbot import QtBot
from rehuco_agent.rehuco.license_refresh import UPDATE_ACTION_TEXT, LicenseRefresh
from rehuco_agent.scraping.license_refresh_job import RefreshLicenseJob
from rehuco_agent.scraping.license_update_job import LicenseInstance, UpdateLicenseJob
from rehuco_agent.tasks import TaskQueueModel
from rehuco_core import DEFAULT_RENAME_COORDINATOR, FINISHED_JOB_STATES, Catalog, JobState, TaskQueue

from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown
from rehuco_agent_tests.scraping.test_license_refresh_job import OLD, OLD_HASH, STORE_READ, URL, asset, saved_text

pytestmark = mark.usefixtures("real_path_stat")

TIMEOUT: Final = 10_000


class Rig:  # pylint: disable=too-few-public-methods  # a rig: its parts are what a test reads
    """A queue, its model and the controller over them, as the main window builds them.

    :param delete_at_teardown: what deletes the Qt objects this makes.
    :param read_text: what stands for the store.
    """

    def __init__(self, delete_at_teardown: DeleteAtTeardown, read_text: Mock) -> None:
        self.queue: Final = TaskQueue()
        self.rows: Final = delete_at_teardown(TaskQueueModel(self.queue))
        self.rows.attach_to()
        self.read_text: Final = read_text
        self.catalog: Final = Mock(spec=Catalog)
        self.catalog.reread.return_value = {7}
        self.refresh: Final = delete_at_teardown(
            LicenseRefresh(self.queue, self.rows, read_text, DEFAULT_RENAME_COORDINATOR, self.catalog)
        )

    def settle(self, qtbot: QtBot) -> None:
        """Wait for every refresh to have ended, and the controller to have heard it.

        :param qtbot: pytest-qt fixture.
        """
        qtbot.waitUntil(
            lambda: (
                any(isinstance(self.queue.job(status.serial), RefreshLicenseJob) for status in self.queue.jobs())
                and all(status.state in FINISHED_JOB_STATES for status in self.queue.jobs())
            ),
            timeout=TIMEOUT,
        )
        qtbot.wait(100)


@fixture(name="rig")
def fixture_rig(delete_at_teardown: DeleteAtTeardown) -> Generator[Rig]:
    """The rig over a store that answers :data:`STORE_READ` for :data:`URL`.

    :param delete_at_teardown: what deletes the Qt objects the rig makes.
    :yields: the rig.
    """
    rig = Rig(delete_at_teardown, Mock(return_value=STORE_READ))
    yield rig
    rig.queue.shutdown()


def test_a_refresh_that_wrote_records_says_their_rows_once_it_ends(qtbot: QtBot, rig: Rig, tmp_path: Path) -> None:
    """**Test steps:**

    * refresh a record with no text
    * verify the record written was read into the catalog, and its row was said when the job ended
    """
    record = asset(tmp_path, "a")

    with qtbot.waitSignal(rig.refresh.rows_touched, timeout=TIMEOUT) as said:
        rig.refresh.refresh((record,))

    rig.catalog.reread.assert_called_once_with([record])
    assert said.args == [{7}]


def test_an_update_enqueued_here_says_its_rows_and_leaves_the_banner_alone(
    qtbot: QtBot, rig: Rig, tmp_path: Path
) -> None:
    """**Test steps:**

    * enqueue an update of a flagged record through the controller
    * verify its row was said when it ended, and the banner has nothing to say
    """
    record = asset(tmp_path, "a", terms=OLD, original_hash=OLD_HASH, changed=True)
    job = UpdateLicenseJob(
        [LicenseInstance("fab-standard", URL, OLD_HASH, (record,))],
        rig.read_text,
        username="admin",
        catalog=rig.catalog,
    )

    with qtbot.waitSignal(rig.refresh.rows_touched, timeout=TIMEOUT) as said:
        rig.refresh.enqueue(job)

    assert said.args == [{7}]
    assert rig.refresh.notices == []


def test_a_job_that_wrote_nothing_says_no_rows(qtbot: QtBot, rig: Rig, tmp_path: Path) -> None:
    """**Test steps:**

    * refresh a record whose text is current
    * verify no row was said
    """
    record = asset(tmp_path, "a", terms=OLD, original_hash=STORE_READ.source_hash)

    with qtbot.assertNotEmitted(rig.refresh.rows_touched):
        rig.refresh.refresh((record,))
        rig.settle(qtbot)


def test_a_refresh_is_a_job_on_the_queue_and_one_that_changed_nothing_says_nothing(
    qtbot: QtBot, rig: Rig, tmp_path: Path
) -> None:
    """**Test steps:**

    * refresh a record with no text
    * verify the job ran on the queue, the store was asked for its address, the text was written, and the banner has
      nothing to say
    """
    record = asset(tmp_path, "a")

    rig.refresh.refresh((record,))
    rig.settle(qtbot)

    rig.read_text.assert_called_once_with(URL)
    assert saved_text(record) == STORE_READ.terms
    assert rig.refresh.notices == []


def test_a_refresh_that_found_changed_texts_leaves_one_notice_counting_its_records(
    qtbot: QtBot, rig: Rig, tmp_path: Path
) -> None:
    """**Test steps:**

    * refresh two records holding a text the store changed, and one with none
    * verify the notices changed, and one warning counts the two records and offers *Update…*
    """
    changed = [asset(tmp_path, name, terms=OLD, original_hash=OLD_HASH) for name in ("a", "b")]

    with qtbot.waitSignal(rig.refresh.notices_changed, timeout=TIMEOUT):
        rig.refresh.refresh((*changed, asset(tmp_path, "c")))

    [notice] = rig.refresh.notices
    assert notice.severity is MessageBannerSeverity.WARNING
    assert notice.text == "Refresh License: 2 records hold licenses whose text differs from the store's."
    assert notice.action is not None and notice.action.text() == UPDATE_ACTION_TEXT


def test_one_record_is_said_in_the_singular(qtbot: QtBot, rig: Rig, tmp_path: Path) -> None:
    """**Test steps:**

    * refresh one record holding a text the store changed
    * verify the notice speaks of one record
    """
    with qtbot.waitSignal(rig.refresh.notices_changed, timeout=TIMEOUT):
        rig.refresh.refresh((asset(tmp_path, "a", terms=OLD, original_hash=OLD_HASH),))

    assert [notice.text for notice in rig.refresh.notices] == [
        "Refresh License: 1 record holds licenses whose text differs from the store's."
    ]


def test_the_notices_update_asks_for_the_license_update_and_its_dismissal_sends_it_away(
    qtbot: QtBot, rig: Rig, tmp_path: Path
) -> None:
    """**Test steps:**

    * refresh a record holding a text the store changed
    * trigger the notice's *Update…* and verify the License Update was asked for
    * dismiss the notice and verify the notices changed to none
    """
    with qtbot.waitSignal(rig.refresh.notices_changed, timeout=TIMEOUT):
        rig.refresh.refresh((asset(tmp_path, "a", terms=OLD, original_hash=OLD_HASH),))
    [notice] = rig.refresh.notices
    assert notice.action is not None and notice.dismiss is not None

    with qtbot.waitSignal(rig.refresh.update_requested, timeout=TIMEOUT):
        notice.action.trigger()
    with qtbot.waitSignal(rig.refresh.notices_changed, timeout=TIMEOUT):
        notice.dismiss()

    assert rig.refresh.notices == []


def test_the_next_refresh_says_anew(qtbot: QtBot, rig: Rig, tmp_path: Path) -> None:
    """**Test steps:**

    * refresh a record holding a text the store changed, then one whose text is current
    * verify the second refresh's ending took the notice away
    """
    with qtbot.waitSignal(rig.refresh.notices_changed, timeout=TIMEOUT):
        rig.refresh.refresh((asset(tmp_path, "a", terms=OLD, original_hash=OLD_HASH),))

    with qtbot.waitSignal(rig.refresh.notices_changed, timeout=TIMEOUT):
        rig.refresh.refresh((asset(tmp_path, "b"),))

    assert rig.refresh.notices == []


def test_a_refresh_that_failed_says_nothing(qtbot: QtBot, rig: Rig, tmp_path: Path) -> None:
    """**Test steps:**

    * refresh with a store that fails unexpectedly
    * verify the job failed and the banner has nothing to say
    """
    rig.read_text.side_effect = RuntimeError("boom")

    rig.refresh.refresh((asset(tmp_path, "a", terms=OLD, original_hash=OLD_HASH),))
    qtbot.waitUntil(lambda: any(status.state is JobState.FAILED for status in rig.queue.jobs()), timeout=TIMEOUT)
    qtbot.wait(100)

    assert rig.refresh.notices == []


def test_a_refresh_retried_from_the_tasks_dock_is_heard_when_it_ends(qtbot: QtBot, rig: Rig, tmp_path: Path) -> None:
    """A row that failed and is retried runs again under its serial, and its findings are said then.

    **Test steps:**

    * refresh a record holding a text the store changed with a store that fails, and wait for the failure
    * let the store answer and retry the row
    * verify the notice is shown
    """
    rig.read_text.side_effect = RuntimeError("boom")
    rig.refresh.refresh((asset(tmp_path, "a", terms=OLD, original_hash=OLD_HASH),))
    qtbot.waitUntil(lambda: any(status.state is JobState.FAILED for status in rig.queue.jobs()), timeout=TIMEOUT)
    qtbot.wait(100)

    rig.read_text.side_effect = None
    with qtbot.waitSignal(rig.refresh.notices_changed, timeout=TIMEOUT):
        rig.queue.retry(rig.queue.jobs()[0].serial)

    assert len(rig.refresh.notices) == 1


def test_a_refresh_removed_from_the_queue_is_forgotten(qtbot: QtBot, rig: Rig, tmp_path: Path) -> None:
    """**Test steps:**

    * refresh a record, let it end, and remove the row from the queue
    * verify the controller follows no refresh any more
    """
    rig.refresh.refresh((asset(tmp_path, "a"),))
    rig.settle(qtbot)

    rig.queue.remove(rig.queue.jobs()[0].serial)
    qtbot.waitUntil(lambda: not rig.refresh._LicenseRefresh__jobs, timeout=TIMEOUT)  # type: ignore[attr-defined]  # pylint: disable=protected-access

    assert rig.queue.jobs() == ()

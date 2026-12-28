"""Tests for one document's *Scan Images* (#323): when it is offered, what it queues, and word of a scan that stops.

The queue is a real :class:`~rehuco_core.TaskQueue`, held by a gate where a row must stay unfinished; the scan's own run
is replaced, since what it does is core's to test.
"""

from pathlib import Path
from typing import Final

from pytest import fixture, mark, param
from pytest_mock import MockerFixture
from pytestqt.qtbot import QtBot
from rehuco_agent.documents.image_scans import ImageScans
from rehuco_agent.documents.rehu_document_model import RehuDocumentModel
from rehuco_agent.settings.excluded_files_settings import shared_excluded_files_settings
from rehuco_agent.settings.reference_images_settings import shared_reference_images_settings
from rehuco_core import JobPaused, JobState, RehuDocument, ScanImagesJob, TaskQueue

from rehuco_agent_tests.delete_at_teardown import DeleteAtTeardown
from rehuco_agent_tests.documents.test_checksum_actions import (  # noqa: F401  # pylint: disable=unused-import
    GateJob,
    fixture_held,
    fixture_queue,
    queued_rows,
)

RECORD: Final = Path.cwd() / "fake" / "refimages" / "info.rehu"
OTHER: Final = Path.cwd() / "fake" / "other" / "info.rehu"
ID: Final = "0f8fad5b-d9cb-469f-a165-70867728950e"

TIMEOUT: Final = 5000
"""How long a test waits for the worker thread, in milliseconds."""


def model_at(path: Path | None) -> RehuDocumentModel:
    """A reference pack's document.

    :param path: where its record is.
    :returns: its model.
    """
    return RehuDocumentModel(RehuDocument({"type": "ReferenceImages", "id": ID, "sources": [{"title": "Hands"}]}, path))


@fixture(name="scans")
def fixture_scans(queue: TaskQueue, delete_at_teardown: DeleteAtTeardown) -> ImageScans:
    """The action of a document whose record is on disk.

    :param queue: the queue.
    :param delete_at_teardown: deletes it when the test ends.
    :returns: it.
    """
    return delete_at_teardown(ImageScans(model_at(RECORD), queue))


# region when it is offered


@mark.parametrize(
    ("path", "offered"),
    [
        param(RECORD, True, id="a record"),
        param(RECORD.with_suffix(".tc"), False, id="a legacy record"),
        param(None, False, id="no path"),
    ],
)
def test_only_a_rehu_record_on_disk_can_be_scanned(
    path: Path | None, offered: bool, queue: TaskQueue, delete_at_teardown: DeleteAtTeardown
) -> None:
    """The sidecar is a record's, so there must be one; asking anyway queues nothing.

    **Test steps:**

    * build the action over each document
    * verify whether it is offered, and that one not offered queues nothing when called
    """
    scans = delete_at_teardown(ImageScans(model_at(path), queue))

    assert scans.scan_action.isEnabled() is offered
    if not offered:
        scans.scan()
        assert queue.jobs() == ()


@mark.usefixtures("held")
def test_an_unsaved_record_is_offered_once_it_is_saved(queue: TaskQueue, delete_at_teardown: DeleteAtTeardown) -> None:
    """A new document has a path and nothing there yet.

    **Test steps:**

    * build the action over a document not on disk, then mark it saved
    * verify it is offered only afterward
    """
    model = model_at(RECORD)
    model.saved_on_disk = False
    scans = delete_at_teardown(ImageScans(model, queue))
    assert not scans.scan_action.isEnabled()

    model.saved_on_disk = True

    assert scans.scan_action.isEnabled()


def test_a_moves_staged_copy_is_not_scanned(
    queue: TaskQueue, mocker: MockerFixture, delete_at_teardown: DeleteAtTeardown
) -> None:
    """The move checks the copy against the original: a file written beside it is not one it knows.

    **Test steps:**

    * build the action over a record, then make it a move's staged copy and say its locks changed
    * verify it is not offered any more
    """
    model = model_at(RECORD)
    scans = delete_at_teardown(ImageScans(model, queue))
    mocker.patch.object(RehuDocumentModel, "in_transit", new_callable=mocker.PropertyMock, return_value=True)

    model.lock_reasons_changed.emit(())  # type: ignore[attr-defined]

    assert not scans.scan_action.isEnabled()


def test_a_load_in_progress_is_waited_for(
    queue: TaskQueue, mocker: MockerFixture, delete_at_teardown: DeleteAtTeardown
) -> None:
    """A load moves the path before the rest of the record is there; its ``reloaded`` asks again.

    **Test steps:**

    * build the action over a record, and move it to no path while it says it is loading
    * end the load and say it reloaded
    * verify the action changed only then
    """
    model = model_at(RECORD)
    scans = delete_at_teardown(ImageScans(model, queue))
    loading = mocker.patch.object(RehuDocumentModel, "loading", new_callable=mocker.PropertyMock, return_value=True)

    model.path = None
    assert scans.scan_action.isEnabled()

    loading.return_value = False
    model.reloaded.emit()
    assert not scans.scan_action.isEnabled()


# endregion

# region what it queues


@mark.usefixtures("held")
def test_a_scan_is_queued_with_the_settings_of_the_moment(scans: ImageScans, queue: TaskQueue) -> None:
    """The job is handed everything it needs, so it runs the same after a restart.

    **Test steps:**

    * change the extensions, the excluded files and the working image size
    * trigger the action
    * verify one job over the record, carrying them and the record's id
    """
    shared_reference_images_settings().extensions = (".bmp",)
    shared_reference_images_settings().working_image_size = 256
    excluded = shared_excluded_files_settings().excluded_file_patterns

    scans.scan_action.trigger()

    [row] = queued_rows(queue)
    job = queue.job(row.serial)
    assert isinstance(job, ScanImagesJob)
    assert (job.source, job.resource_id, job.working_size) == (RECORD, ID, 256)
    assert (job.extensions, job.excluded_patterns) == ((".bmp",), excluded)


@mark.usefixtures("held")
def test_asking_twice_queues_one_scan(scans: ImageScans, queue: TaskQueue) -> None:
    """The second request joins the row that is there.

    **Test steps:**

    * trigger the action twice behind a held queue
    * verify one row
    """
    scans.scan_action.trigger()
    scans.scan_action.trigger()

    assert len(queued_rows(queue)) == 1


# endregion

# region a scan that stops


def test_a_scan_of_this_record_that_ends_is_told_whoever_queued_it(
    scans: ImageScans, queue: TaskQueue, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A scan restored from the last session, or asked for elsewhere, fills this record's sidecar all the same.

    **Test steps:**

    * run a scan of the record queued by nobody here
    * verify it is told
    """
    mocker.patch.object(ScanImagesJob, "run")

    with qtbot.waitSignal(scans.scan_stopped, timeout=TIMEOUT):
        queue.enqueue(ScanImagesJob(RECORD))


def test_a_scan_that_pauses_is_told_too(
    scans: ImageScans, queue: TaskQueue, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """What it wrote so far is there to show.

    **Test steps:**

    * run a scan that pauses itself
    * verify it is told, and the row is paused
    """
    mocker.patch.object(ScanImagesJob, "run", side_effect=JobPaused("later"))

    with qtbot.waitSignal(scans.scan_stopped, timeout=TIMEOUT):
        serial = queue.enqueue(ScanImagesJob(RECORD))

    assert next(row for row in queue.jobs() if row.serial == serial).state is JobState.PAUSED


def test_other_jobs_and_other_records_scans_are_not_told(
    scans: ImageScans, queue: TaskQueue, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """A dock reads its sidecar again only for a scan that may have changed it.

    **Test steps:**

    * run another record's scan and a job that is no scan, then a scan of this record
    * verify only the last was told
    """
    mocker.patch.object(ScanImagesJob, "run")
    told: list[bool] = []
    scans.scan_stopped.connect(lambda: told.append(True))
    gate = GateJob()
    gate.let_finish()
    queue.enqueue(ScanImagesJob(OTHER))
    queue.enqueue(gate)

    with qtbot.waitSignal(scans.scan_stopped, timeout=TIMEOUT):
        queue.enqueue(ScanImagesJob(RECORD))

    assert len(told) == 1


@mark.usefixtures("held")
def test_a_scan_taken_out_of_the_queue_unrun_is_not_told(scans: ImageScans, queue: TaskQueue, qtbot: QtBot) -> None:
    """It wrote nothing.

    **Test steps:**

    * queue a scan behind the gate, cancel it and clear what is over
    * verify nothing is told, and that pausing the queue and moving its rows is taken in silence
    """
    with qtbot.assertNotEmitted(scans.scan_stopped, wait=50):
        scans.scan()
        [row] = queued_rows(queue)
        queue.cancel(row.serial)
        scans.jobs_removed([row.serial])
        scans.jobs_reordered([row.serial])
        scans.queue_paused_changed(True)


def test_a_document_that_closed_hears_nothing_more(
    scans: ImageScans, queue: TaskQueue, mocker: MockerFixture, qtbot: QtBot
) -> None:
    """Its scan goes on in the queue.

    **Test steps:**

    * detach the action and run a scan of the record
    * verify the scan finished and nothing was told
    """
    mocker.patch.object(ScanImagesJob, "run")
    scans.detach()

    with qtbot.assertNotEmitted(scans.scan_stopped, wait=50):
        queue.enqueue(ScanImagesJob(RECORD))
        qtbot.waitUntil(lambda: all(row.state is JobState.DONE for row in queue.jobs()), timeout=TIMEOUT)


# endregion
